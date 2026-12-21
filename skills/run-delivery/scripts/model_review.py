"""Private dispatch state. Only the originating dispatcher deals with live host evidence."""
import contextlib
import fcntl
import functools
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
import time
import uuid

# Load only the helper paired with these installed commands.
_spec = importlib.util.spec_from_file_location(
    "model_policy", Path(__file__).resolve().parents[2] / "compound-delivery-kernel/scripts/model_policy.py")
policy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(policy)


class Refusal(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


@contextlib.contextmanager
def lock():
    # The lock belongs to the clone, including worktrees and a lead acting for a lane.
    directory = policy.store()
    try:
        directory.lstat()
    except FileNotFoundError:
        yield
        return
    fd = os.open(directory / ".review.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def serialized(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with lock():
            return fn(*args, **kwargs)
    return run


def state_path(stage, subject):
    return policy.store() / ("review-" + policy.digest([stage, subject]) + ".json")


def atomic_json(path, state):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write((json.dumps(state, indent=2) + "\n").encode())
    os.replace(stream.name, path)


def write(state):
    atomic_json(state_path(state["stage"], state["subject"]), state)


def publish(path, meta, state, *, on_publish=None):
    """Keep the exact meta recoverable while exposing its corresponding trusted state."""
    if state is not None:
        if state.get("approval"):
            state["briefs"] = {lens: sha(read_bytes(path.parent / f"brief-r{meta['round']}-{short}.md"))
                               for lens, short in state["shorts"].items()}
        state["pending"] = meta
        write(state)
    finish_publication(path, meta, state, on_publish)


def finish_publication(path, meta, state, on_publish):
    atomic_json(path, meta)
    if on_publish:
        on_publish(meta)  # idempotent, even if interrupted before clearing pending
    if state is not None:
        del state["pending"]
        write(state)


def recover(path, stage, subject, n, *, on_publish=None):
    try:
        state = policy.read_json(state_path(stage, subject), "review state")
    except FileNotFoundError:
        return None
    meta = state.get("pending")
    if meta is None:
        return None
    require(meta["round"] == n and path.parent.resolve() == Path(state["folder"])
            and state["identity"] == identity(meta), "restore the interrupted preparation in its original checkout")
    policy.resume(state["work"], state["policyDigest"])
    finish_publication(path, meta, state, on_publish)
    return meta


def identity(meta):
    return {k: meta[k] for k in ("round", "candidate", "tree", "lenses", "selection")}


def current(meta, stage, subject, n=None):
    path = state_path(stage, subject)
    marker = meta.get("selection")
    try:
        state = policy.read_json(path, "review state")
    except FileNotFoundError:
        require("selection" not in meta, "missing selection state: restore the original preparation")
        return None
    require("pending" not in state, "interrupted preparation: repeat prepare before dispatch")
    require(marker and state["stage"] == stage and state["subject"] == subject
            and state["identity"] == identity(meta), "stale or missing selection preparation")
    require(n is None or n == meta["round"], "selection preparation belongs to a different round")
    policy.resume(state["work"], state["policyDigest"])
    return state


def prepare(folder, stage, subject, meta, previous, lenses, *, delivery=None, target=None):
    """Keep a pre-adoption review inherited. Never repin an active review."""
    n = meta["round"]
    prior = previous or (policy.read_json(folder / f"round-{n-1}.meta.json", "prior preparation")
                         if n > 1 else None)
    if prior:
        state = current(prior, stage, subject, n if previous else n - 1)
        if not state:
            return
        require(not previous or state["consumed"] is None,
                "round consumed: finish its reduction before another preparation")
        state.pop("verdict", None)
        require(all(a["status"] not in ("pending", "interrupted") for a in state["active"].values()),
                "reconcile pending launches before restarting")
        if state.get("approval"):
            for active in state["active"].values():
                compatible(active)
        state["history"].append(dict(identity=state["identity"], active=state["active"],
                                     consumed=state["consumed"]))
        if state.get("approval"):
            import admission
            current_scope, spec = admission.review_policy(delivery, stage, subject)
            previous_scope = state["approval"]
            require(current_scope and policy.digest(spec) == state["policyDigest"]
                    and dict(current_scope, source=previous_scope["source"]) == previous_scope,
                    "The delivery or assignment changed. Check the original preparation.")
            state["approval"] = current_scope
    else:
        path = state_path(stage, subject)
        require(not os.path.lexists(path), "existing selected review: restore its preparation before continuing")
        approval, spec = None, None
        if delivery:
            import admission
            approval, spec = admission.review_policy(delivery, stage, subject)
        if not approval and policy.trusted()["mode"] != "select":
            return
        work = uuid.uuid4().hex
        pinned = policy.pin(work, approved=spec, scope=approval and approval["revision"])
        require(pinned["mode"] == "select", "registration changed during preparation")
        state = dict(stage=stage, subject=subject, work=work, policyDigest=pinned["policyDigest"],
                     floors={}, reviewers={}, history=[])
        if approval:
            state["approval"] = approval
    if stage == "integration" and state.get("approval"):
        source = state["approval"]["source"]
        require(source["head"] == meta["candidate"] and source["target"] == target,
                "Integration candidate or target changed. Verify the current scope before preparing.")
    meta["selection"] = dict(stage=stage, subject=subject, preparation=uuid.uuid4().hex,
                             policyDigest=(policy.digest([state["work"], state["policyDigest"]])
                                           if state.get("approval") else state["policyDigest"]))
    state["shorts"] = {lens: lenses[lens][0] for lens in meta["lenses"]}
    state.update(identity=identity(meta), active={}, consumed=None, folder=str(folder.resolve()),
                 continuations=dict(state["reviewers"]))
    return state


def attempt(state, lens, identifier):
    active = state["active"].get(lens)
    require(active and active["attempt"] == identifier, "stale or missing attempt")
    return active


def review_file(state, active):
    return Path(state["folder"]) / f"result-{active['attempt']}.json"


def brief_file(state, active):
    return Path(state["folder"]) / f"brief-{active['attempt']}.md"


def compatible(active):
    import admission
    admission.require(active["status"] not in ("conflict", "unconfirmed"),
                      "Please reconcile the final model and effort with the lead before continuing this reviewer.")


def stage_path(folder, meta, stage, subject, lens, identifier, legacy):
    state = current(meta, stage, subject)
    if state is None:
        require(identifier is None, "this review is inherited")
        return legacy
    active = attempt(state, lens, identifier)
    require(active["status"] in ("pending", "interrupted"), "attempt already closed")
    require(folder.resolve() == Path(state["folder"]), "wrong preparation folder")
    return review_file(state, active)


def read_bytes(path):
    require(stat.S_ISREG(path.lstat().st_mode), "use a regular result file")
    return path.read_bytes()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def dispatch(state, lens, short, live, replace, resume):
    require(not state.get("approval"), "Use admission.dispatch_review in the trusted host driver.")
    return prepare_attempt(state, lens, short, live, replace, resume)


def prepare_attempt(state, lens, short, live, replace, resume, *, authorized=None, recover=False):
    previous = state["active"].get(lens)
    if recover:
        # Only the admission writer can prove this pending attempt never reached reservation.
        staged = previous
        require(authorized and staged and staged["status"] == "pending" and staged["previous"] == replace
                and not os.path.lexists(review_file(state, staged)), "reconcile the staged attempt first")
        previous = next((row["active"][lens] for row in reversed(state["history"])
                         if row["identity"] == state["identity"]
                         and row["active"].get(lens, {}).get("attempt") == replace), None) if replace else None
    if previous:
        require(previous["attempt"] == replace, "stale or missing attempt")
        require(previous["status"] not in ("pending", "interrupted"), "reconcile the pending attempt first")
        if state.get("approval"):
            compatible(previous)
    else:
        require(not replace, "stale replacement")
    spec = policy.resume(state["work"], state["policyDigest"])
    policy.fields(live, "launch", "host surface fresh modelControl effortControl capabilities available",
                  "floor ceiling effort exact required pin inherited")
    live = dict(live, role="adversarial" if lens == "lens.adversarial-testing" else "reviewer")
    if lens in state["floors"]:
        live["floor"] = max(state["floors"][lens], live.get("floor", "fast"), key=policy.CLASSES.index)
    if resume:
        require(lens in state["reviewers"], "no previous reviewer to resume")
        live["resume"] = state["reviewers"][lens]
    elif lens in state["continuations"]:
        raise Refusal("resume the same reviewer or hand off")
    if previous and previous["status"] == "refused":
        require(not previous.get("retry"), "refusal retry exhausted: hand off")
        live["exclude"] = previous["decision"]["selected"]["bindingDigest"]
    if state.get("approval"):
        require(authorized, "use the private delivery driver")
        live, binding = authorized(live)
    decision = policy.resolve(spec, live)
    if state.get("approval"):
        require(decision["status"] == "selected" and decision["selected"]["bindingDigest"] == binding,
                "The approved reviewer is unavailable. Hold this review for a fresh preview.")
    if decision["status"] != "selected":
        return decision
    active = dict(attempt=staged["attempt"] if recover else uuid.uuid4().hex, decision=decision, status="pending",
                  retry=bool(previous and previous["status"] == "refused"),
                  previous=previous["attempt"] if previous else None)
    folder, n = Path(state["folder"]), state["identity"]["round"]
    result = review_file(state, active)
    brief = folder / f"brief-r{n}-{short}.md"
    selected = brief_file(state, active)
    raw = read_bytes(brief)
    if state.get("approval"):
        require(sha(raw) == state["briefs"][lens], "Restore the original prepared review brief.")
    text = raw.decode()
    # Only the result destination in the generated instructions changes. Preserve the charter.
    legacy = str(folder / f"result-r{n}-{short}.json")
    rendered = str(result).join(text.rsplit(legacy, 1)).encode()
    if state.get("approval"):
        active["briefDigest"] = sha(rendered)
    if recover:
        require(active == staged, "restore the original review decision before retrying")
    else:
        with selected.open("xb") as output:
            output.write(rendered)
        if previous:
            state["history"].append(dict(identity=state["identity"], active={lens: previous}))
        state["active"][lens] = active
    prompt = f"Read {selected} and follow it exactly. "
    if state["stage"] == "plan":
        prompt += "Your final message is only the JSON it asks for."
    else:
        prompt += f"As your last step, write your final JSON to {result}, then reply with only that same JSON."
    if not state.get("approval"):
        write(state)
    return dict(decision, attempt=active["attempt"], previous=active["previous"], result=str(result), prompt=prompt)


def binding(state, lens, active, raw):
    return policy.digest([state["identity"], lens, active["attempt"], active["decision"], sha(raw)])


def qualify(state, lens, identifier, response, invalid=False):
    active = attempt(state, lens, identifier)
    if state.get("approval"):
        import admission
        admission.confirmed(state["approval"], identifier)
    require(active["status"] in ("pending", "interrupted"), "attempt already closed")
    decision = active["decision"]
    require(isinstance(response, dict), "supply a final response object")
    facts = response.copy()
    expected = facts.pop("resultDigest", None)
    status = policy.disposition(decision, facts)
    if response["status"] == "completed" and not invalid:
        require(expected, "supply resultDigest from the dispatcher's checked result bytes")
        raw = read_bytes(review_file(state, active))
        require(expected == sha(raw), "resultDigest differs from the final response: reconcile the attempt")
        active["digest"] = expected
    if invalid:
        require(response["status"] == "completed", "only a completed response can lack a valid result")
        # A matching host disposition preserves continuity even if no result qualified.
        # A conflicting disposition cannot fall back to an earlier session confirmation.
        if state.get("approval") and status == "qualified":
            state["reviewers"][lens] = decision["selected"]["bindingDigest"]
        if not state.get("approval") or status == "qualified":
            status = "invalid"
    if status == "refused":
        require(not os.path.lexists(review_file(state, active)), "result exists: reconcile the launch")
    if status == "qualified":
        active["qualification"] = binding(state, lens, active, raw)
    if status not in ("refused", "interrupted"):
        state["floors"].setdefault(lens, decision["assessment"])
        if status == "qualified":
            state["reviewers"][lens] = decision["selected"]["bindingDigest"]
    active["status"] = status
    write(state)
    return dict(status=status, attempt=identifier, resultDigest=active.get("digest"))


def qualified(state, lens):
    active = state["active"].get(lens)
    require(active and active["status"] == "qualified", f"{lens}: awaiting qualified final host response")
    raw = read_bytes(review_file(state, active))
    require(active["qualification"] == binding(state, lens, active, raw)
            and active["digest"] == sha(raw), f"{lens}: result changed after qualification")
    return raw


def invalidate(state, lenses):
    """Keep all bytes, but a failed result may no longer make wait report ready."""
    for lens in lenses:
        state["active"][lens]["status"] = "invalid"
    write(state)


def consume(state, outcome):
    """Seal the exact attempts before publishing a verdict. Replacement shares the caller's lock."""
    if state is None:
        return
    used = {}
    for lens, digest in outcome["resultDigests"].items():
        active = state["active"][lens]
        require(active["digest"] == digest, "consumption digest mismatch")
        used[lens] = dict(attempt=active["attempt"], digest=digest)
    require(state["consumed"] in (None, used), "attempt already superseded")
    state["verdict"] = outcome
    state["consumed"] = used
    write(state)


def consultation_pair(spec, owner, live):
    """Derive the owner's actual class from a confirmed pairing, never a reported tier."""
    policy.fields(owner, "owner", "host surface fresh modelControl effortControl capabilities available",
                  "floor ceiling required pin inherited resume effort exact")
    require(not owner["modelControl"], "confirm the current owner with modelControl false")
    current = policy.resolve(spec, dict(owner, role="executor"))
    if current["status"] != "selected":
        return None
    classes = policy.CLASSES
    higher = max(classes.index("advanced"), classes.index(current["assessment"]) + 1)
    if higher == len(classes):
        return None
    policy.fields(live, "consultant", "host surface fresh modelControl effortControl capabilities available",
                  "floor ceiling required pin inherited effort exact")
    launch = dict(live, role="specialist")
    policy.validate_launch(launch)
    if owner["host"] != live["host"] or "write" in live["capabilities"]:
        return None
    launch["floor"] = max(classes[higher], live.get("floor", "fast"), key=classes.index)
    decision = policy.resolve(spec, launch)
    return decision if decision["status"] == "selected" else None


def consultation_result(decision, data):
    """Read only a qualified answer. Extra authority fields invalidate the answer."""
    try:
        policy.fields(data, "return", "caller event attempt response advice")
        if policy.disposition(decision, data["response"]) != "qualified":
            return None
        answer = data["advice"]
        policy.fields(answer, "advice", "decision evidence checks")
        for key in ("evidence", "checks"):
            if not isinstance(answer[key], list) or not answer[key]:
                return None
        if all(isinstance(item, str) and item.strip()
               for item in [answer["decision"], *answer["evidence"], *answer["checks"]]):
            return answer
    except (ValueError, TypeError, KeyError):
        pass
    return None


def consult(spec, work, delivery, story, obligation, candidate, tree, data):
    import admission
    with admission.locked(delivery) as approved:
        admission.require(not approved, "Use admission.dispatch_advice in the original private host driver.")
    return consultation(spec, work, delivery, story, obligation, candidate, tree, data)


def consultation(spec, work, delivery, story, obligation, candidate, tree, data, *, assignment=None, authorize=None, operations=None):
    """One locked transition per request. Only the first launch returns dispatch arguments."""
    policy.token(obligation, "obligation")
    policy.fields(data, "consult", "caller event", "question owner live repair attempt response advice")
    require(data["caller"] == "owner", "owner only: no recursive consultation or reviewer access")
    if spec["mode"] != "select":
        return dict(status="inherited", arguments={}, authority="owner")
    identity = dict(delivery=delivery, story=story, obligation=obligation)
    path = policy.store() / ("consult-" + policy.digest(identity) + ".json")
    binding = dict(work=work, policyDigest=policy.digest(spec), **identity)
    if assignment:
        binding["assignment"] = assignment
    try:
        state = policy.read_json(path, "consultation")
        require(state["binding"] == binding, "restore the original consultation work and policy")
    except FileNotFoundError:
        state = dict(binding=binding, repairs={}, phase="open")
    event = data["event"]
    endings = ("return", "timeout", "failed", "disagreement", "interrupted")
    excluded = ("credential", "infrastructure", "permission", "incomplete", "passed")
    policy.enum(event, (*endings, *excluded, "repair-failed", "design", "conflict", "status"), "event")

    def result(status, *, replay=False, **fields):
        # Later exhausted requests must not rewrite the first terminal disposition.
        if not replay:
            if state["phase"] == "closed" and status in ("advice", "handoff") and fields.get("reason") != "exhausted":
                state.update(outcome=fields.get("reason", status), endedAt=time.time_ns() // 1000000)
            atomic_json(path, state)
        return dict(dict(status=status, arguments={}, authority="owner", failures=len(state["repairs"]),
                         attempt=state.get("attempt"), candidate=state.get("candidate"), **identity), **fields)

    def stop(reason):
        state["phase"] = "closed"
        return result("handoff", reason=reason, to="lead")

    if state["phase"] == "closed":
        if operations is not None and event == "return" and state.get("outcome") == "advice":
            # Closure can outlive a crash before the session release. Bind
            # recovery to the qualified response without retaining advice text.
            require(state.get("completion") == policy.digest([candidate, tree, data]),
                    "restore the original consultation response")
            return result("advice", replay=True, advice=data["advice"])
        return stop("exhausted")
    if event in endings:
        require(state["phase"] == "pending" and state["attempt"] == data.get("attempt"),
                "wrong or missing consultation attempt")
    # A denied reservation can leave an approved consultation staged.
    # Under both locks, only the identical owner request may complete that
    # transition, and only before any operation has been reserved.
    recover = replace = False
    if operations is not None and authorize and event in ("design", "conflict", "repair-failed"):
        request = policy.digest([candidate, tree, {k: v for k, v in data.items() if k != "attempt"}])
        if state["phase"] == "pending" and state.get("request") == request:
            attempt = state["attempt"]
            prior = operations.get(attempt)
            recover = attempt not in operations
            replace = bool(prior and prior["status"] == "absent" and prior["ended"]["evidence"]
                           and data.get("attempt") == attempt)
    if state["phase"] == "pending" and not (recover or replace):
        if candidate != state["candidate"]:
            return stop("stale")
        if event not in endings:
            return result("pending")
        if event != "return":
            return stop(event)
        advice = consultation_result(state["decision"], data)
        if advice is None:
            return stop("unqualified")
        if operations is not None:
            state["completion"] = policy.digest([candidate, tree, data])
        state["phase"] = "closed"
        return result("advice", advice=advice)
    if event in excluded or event == "status":
        return result("continue")
    require(candidate, "commit the repair or design candidate before requesting advice")
    if event == "repair-failed" and not (recover or replace):
        policy.token(data["repair"], "repair")
        repairs = state["repairs"]
        if data["repair"] in repairs or tree in repairs.values():
            return result("continue")
        repairs[data["repair"]] = tree
        if len(repairs) < 2:
            return result("continue")

    question = data["question"]
    require(isinstance(question, str) and question.strip(), "provide a focused question")
    decision = consultation_pair(spec, data["owner"], data["live"])
    if authorize:
        authorize(decision)
    if decision is None:
        return stop("no-stronger-pair")
    if recover or replace:
        require(decision == state["decision"], "restore the original consultation decision")
    if not recover:
        state.update(phase="pending", attempt=uuid.uuid4().hex, candidate=candidate, decision=decision)
        if operations is not None:
            state["request"] = request
    prompt = (f"Read only. Advise the owner of {story} on {obligation} at {candidate}. "
              "Never edit, accept, close findings, review this work or request another consultation. "
              "Return only JSON with decision (text), evidence and checks (nonempty lists of text). "
              f"Question: {question}")
    return result("launch", dispatch=decision, arguments=decision["arguments"], prompt=prompt)
