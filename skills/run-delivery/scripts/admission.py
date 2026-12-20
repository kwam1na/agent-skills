"""The originating lead's private writer for explicitly approved delivery work."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import shlex
import sqlite3
import sys
import time
from types import SimpleNamespace
import uuid

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rehearsal

model = rehearsal.model
strategy = rehearsal.strategy
STALE = "The approved inputs changed. Hold affected work and request a fresh preview in the original terminal."
UNAVAILABLE = "The private writer is unavailable. Restore the original lead checkout and approval."
CONSENT = "Request this assignment with lead-assign before confirming it."
PAUSED = "Admission is paused. Resolve the standing hold with the lead before continuing."
CAPACITY = "All approved slots are in use. Wait for confirmation that a session ended."
UNCERTAIN = "The original host request is unconfirmed. Reconcile it before issuing work."
DRIVER = "A trusted host driver is unavailable. Keep the assignment on hold in the original session."


class Held(ValueError):
    """Only these messages may leave the private admission path."""


def require(condition, message=STALE):
    if not condition:
        raise Held(message)


def revision(view):
    # Ordinary rehearsal revisions intentionally exclude estimates. Confirmation covers them too.
    return model.digest([view["revision"], view["sourceRevision"], view["cost"]])


def paths(delivery):
    name = model.digest(delivery)
    common = model.store().parent
    return (common / "delivery-strategy" / "approved" / (name + ".json"),
            common / "model-selection" / ("approval-" + name + ".pin"))


@contextlib.contextmanager
def locked(delivery, *, creating=False):
    """Serialize admission in the common repository across every worktree and lead restart."""
    try:
        path, marker = paths(delivery)
    except (OSError, ValueError) as error:
        raise Held(UNAVAILABLE) from error
    if not creating and not os.path.lexists(path) and not os.path.lexists(marker):
        yield None
        return
    try:
        import decisions
        decisions.private_path(path.parent.parent, directory=True)
        if creating:
            path.parent.mkdir(mode=0o700, exist_ok=True)
        decisions.private_path(path.parent, directory=True)
        with os.fdopen(os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if creating and not os.path.lexists(marker) and not os.path.lexists(path):
                yield None
                return
            data = decisions.saved(path)
            decisions.private_path(marker)
            pin = data["pin"]
            require(pin["delivery"] == delivery and pin["repository"] == str(model.store().parent.resolve())
                    and model.read_json(marker, "approval") == {"digest": model.digest(pin)}, UNAVAILABLE)
            yield data
    except Held:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, RecursionError) as error:
        raise Held(UNAVAILABLE) from error


def save(data):
    import decisions
    decisions.persist(paths(data["pin"]["delivery"])[0], data)


def confirm(summary):
    import decisions
    terminal = decisions.terminal_identity()
    require(terminal, "Use the original private interactive terminal. A relayed response cannot approve this action.")
    print(summary)
    try:
        answer = input("Type approve to confirm this exact action, or press Return to leave it pending. ")
    except EOFError:
        answer = ""
    require(answer == "approve" and decisions.terminal_identity() == terminal, "Approval withheld.")


def material(observed):
    return model.digest({k: observed.get(k) for k in ("actor", "signIn", "installation", "meter", "estimate")})


def label(value):
    # Escape each untrusted value separately so no control or extra line can impersonate the question.
    return json.dumps(str(value), ensure_ascii=True)


def describe_cost(cost):
    estimate, meter = cost["estimate"], cost["meter"]
    measured = (f"Measured {meter['value']} {meter['unit']} ({meter['coverage']})."
                if meter["status"] == "measured" else "Measured cost " + meter["status"] + ".")
    if not estimate:
        return measured + " Estimated cost unknown."
    low, high = estimate["range"]
    return (f"{measured} Estimated {low} to {high} {estimate['unit']} from {label(estimate['source'])} "
            f"for {label(estimate['coverage'])}.")


def work(key, story, lane):
    executor = story["roles"]["executor"]
    return (f"{label(key)} {label(story['title'])} on {label(lane)} using {label(executor['model'])} "
            f"at {label(executor['effort'])} effort")


def describe_strategy(args, root, view, rows):
    choices = next(iter(rows.values()))["choices"]
    lines = [f"Approve the strategy for {label(args.delivery)} in {label(root)}?",
             " / ".join(choices[k]["value"].capitalize() for k in ("intelligence", "autonomy", "assurance")),
             f"Destination {label(args.host)}. Up to {view['concurrencyLimit']} simultaneous sessions."]
    for story in view["stories"]:
        key = story["subject"]
        row = rows[key]
        lines.append("  " + work(key, row, row["lane"]) + ".")
        if story["readiness"]["status"] != "eligible":
            lines.append("    " + label(story["readiness"]["reason"]))
        lines.append("    Current permissions include " + ", ".join(story["proposal"]["permissions"]) + ".")
        for role, choice in row["roles"].items():
            if role != "executor":
                lines.append(f"    {role.capitalize()} using {label(choice['model'])} at {label(choice['effort'])} effort.")
    lines.extend([describe_cost(view["cost"]), "Revision " + args.accept,
                  "This fixes choices for new work. Nothing launches now. Keep separate assignment, review "
                  "and integration approvals."])
    return "\n".join(lines)


def describe_consent(data, row):
    pin, identity = data["pin"], row["identity"]
    lane, key = identity["lane"], identity["key"]
    story = pin["rows"][key]
    if identity["waiting"]:
        action = "Start an empty waiting lane. Its first assignment needs separate approval."
    elif lane in data["sessions"]:
        action = "Continue the existing session by message."
    else:
        action = "Start a new session when the lead dispatches this assignment."
    lines = [f"Confirm for delivery {label(pin['delivery'])} on {label(pin['source']['host'])}?", action,
             work(key, story, lane) + "."]
    if identity["note"]:
        lines.append("Assignment note " + label(identity["note"]))
    if identity["base"]:
        lines.append("After the blocker landed at " + label(identity["base"]))
    if lane != story["lane"]:
        lines.append("Moved from " + label(story["lane"]) + " to " + label(lane) + ".")
    lines.append("New file grants include " + ", ".join(map(label, identity["grants"])) + "."
                 if identity["grants"] else "No new file grants.")
    lines.extend([describe_cost(pin["cost"]), "Revision " + row["revision"],
                  "Separate checks, independent review and integration approvals still apply."])
    return "\n".join(lines)


def accept(args, edit, context, view):
    """Re-read trusted inputs after confirmation. Never persist a prompt or a dashboard draft."""
    import decisions
    import rehearse
    require(decisions.terminal_identity(), "Approve the proposal in the original private terminal.")
    require(args.accept == revision(view) and view["source"].get("starting") and args.delivery)
    require(not edit.get("ambiguous") and context["policy"]["mode"] == "select"
            and context["installation"] == "available" and context["signIn"] == "verified"
            and not context["setupProblem"] and not context["unknown"] and view["stories"])
    if context["observed"].get("estimate") is not None:
        require(view["cost"]["estimate"] is not None)
    rows, choices = {}, set()
    for row in view["stories"]:
        proposal = row["proposal"]
        require(not row.get("reviewProblem") and proposal and proposal["status"] == "eligible"
                and "assign" in proposal["permissions"] and row["lane"] and row["lane"] != "unassigned")
        require(proposal["choices"]["assurance"]["value"] == "standard",
                "Higher assurance requires an integration control. Keep this comparison advisory.")
        facts, _ = rehearsal.subject_facts(context, row)
        require(facts and not facts.get("retry"))
        roles = {r["role"]: r for r in proposal["roles"] if r["status"] == "recommended"}
        require("executor" in roles, "Verify an eligible executor before approving this delivery.")
        choices.add(proposal["choices"]["intelligence"]["value"])
        rows[row["subject"]] = dict(lane=row["lane"], after=row["after"], title=row["title"],
                                    addedRisks=row["addedRisks"], revision=proposal["revision"],
                                    scope=proposal["scope"], choices=proposal["choices"], roles=roles)
    require(len(choices) == 1 and view["concurrencyLimit"])
    source = view["source"]
    root = Path.cwd()
    main = model.store().parent.resolve().parent
    setup = model.registered_document(source["head"], f".agents/deliveries/{args.delivery}.json", "setup", {})
    own, binding, _ = rehearse.settings(source["head"])
    directory = rehearse.record_directory(setup, own, binding)
    branch = model.git("branch", "--show-current").decode().strip()
    require(branch and branch == (setup.get("baseBranch") or binding.get("base", {}).get("ref"))
            and (root == main or root == main / rehearse.flow.expand(
                own.get("laneCheckout", ".orchestration/lanes/{key}"), key=args.delivery)), UNAVAILABLE)
    install = rehearse.dashboard_installation(root)
    if root != main:
        require(install == rehearse.dashboard_installation(main))
    confirm(describe_strategy(args, root, view, rows))
    with locked(args.delivery, creating=True) as current:
        fresh = rehearse.read_context(None, args.host, delivery=args.delivery, risks=args.risk, starting=True)
        require(revision(rehearsal.compare(fresh, edit)) == args.accept and install == rehearse.dashboard_installation(root))
        if current:
            require(current["pin"]["revision"] == args.accept, "This delivery already has an approved strategy.")
            return
        effective = dict(context["policy"], posture=choices.pop())
        work = uuid.uuid4().hex
        pinned = model.pin(work, approved=effective, scope=args.accept)
        pin = dict(version=1, delivery=args.delivery, repository=str(main / ".git"), root=str(root),
                   branch=branch, directory=str(directory), source=source, setup=model.digest(setup),
                   inputs=material(context["observed"]), edit=edit, rows=rows, revision=args.accept,
                   cost=view["cost"], limit=view["concurrencyLimit"], work=work, policyDigest=pinned["policyDigest"],
                   installation=model.digest(install), approvedAt=int(time.time()))
        data = dict(pin=pin, requests={}, sessions={}, operations={})
        save(data)
        # The second copy of the binding prevents a missing or replaced private ledger falling back to inheritance.
        path = paths(args.delivery)[1]
        with path.open("x") as output:
            os.fchmod(output.fileno(), 0o600)
            json.dump({"digest": model.digest(pin)}, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())


def verified(data, *, before_init=False, lead=True):
    """One current reading per admission. Registration supplies policy, never the lane's checkout."""
    import rehearse
    pin = data["pin"]
    source = pin["source"]
    root, directory = Path(pin["root"]), Path(pin["directory"])
    if lead:
        require(root == Path.cwd(), UNAVAILABLE)
    branch = model.git("-C", str(root), "branch", "--show-current").decode().strip()
    head = model.git("-C", str(root), "rev-parse", "HEAD").decode().strip()
    require(branch == pin["branch"] and head == source["head"] and model.registered_commit() == source["policyCommit"])
    require(model.digest(rehearse.dashboard_installation(root)) == pin["installation"])
    observed, missing = rehearse.observations(source, int(time.time()))
    require(observed and not missing and material(observed) == pin["inputs"])
    spec = model.resume(pin["work"], pin["policyDigest"])
    policy = model.trusted()
    require(spec == dict(policy, posture=spec["posture"]) and spec["mode"] == "select")
    rules = model.registered_document(source["policyCommit"], ".agents/delivery-strategy.json",
                                      "strategy", {"version": 1})
    state, journal = {}, []
    if not before_init:
        import decisions
        registered = model.read_json(rehearse.flow.registry_path(root, pin["delivery"]), "registered lead")
        require(all(registered[k] == pin[v] for k, v in
                    (("key", "delivery"), ("lead", "root"), ("base", "branch"), ("state", "directory"))), UNAVAILABLE)
        try:
            state = decisions.state.read_state(directory)
            journal = decisions.state.read_journal(directory)
            require(state["meta"].get("trackerParent") == pin["delivery"] and state == decisions.state.read_state(directory)
                    and not state["meta"].get("collab"), UNAVAILABLE)
        except decisions.state.StateError as error:
            raise Held(UNAVAILABLE) from error
        require(not rehearse.flow.latest_close(journal), PAUSED)
    return dict(source=source, observed=observed, unknown=None, policy=policy, strategy=rules,
                state=state, journal=journal, spec=spec)


def assess(data, context, key):
    pin = data["pin"]
    require(key in pin["rows"], "This assignment is outside the approved delivery. Request a fresh preview.")
    row = pin["rows"][key]
    facts, missing = rehearsal.subject_facts(context, dict(row, subject=key))
    require(facts and not missing)
    request = dict(version=1, delivery=context["source"]["delivery"], outcome=row["title"], **pin["edit"])
    result = strategy.resolve(request, facts, context["policy"], context["strategy"], context["source"]["policyCommit"])
    require(result["status"] == "eligible" and result["revision"] == row["revision"] and not facts.get("retry")
            and result["scope"] == row["scope"] and "assign" in result["permissions"])
    require(not context["state"].get("meta", {}).get("hold"), PAUSED)
    if context["journal"]:
        import decisions
        require(key not in decisions.state._holds(context["journal"]), PAUSED)
    require(not (set(result["decisions"]["assignment"]["missing"]) - {"strategy", "assignment"}),
            "A separate required checkpoint or permission is outstanding.")
    return facts


def request(data, key, lane, *, note=None, grants=(), queued=None, base=None, waiting=False):
    """A new revision invalidates the preceding consent, even if later moved back to the first lane."""
    rows = data["pin"]["rows"]
    identity = dict(key=key, lane=lane, note=note, grants=list(grants), queued=queued, base=base, waiting=waiting,
                    strategy=data["pin"]["revision"])
    name = "waiting:" + lane if waiting else key
    old = data["requests"].get(name)
    if not old or old["identity"] != identity:
        require(not old or old["status"] != "pending", UNCERTAIN)
        require(not any(op["status"] == "pending" and key in op["subjects"] for op in data["operations"].values()),
                UNCERTAIN)
        number = old["number"] + 1 if old else 1
        pending = (waiting or grants or rows[key]["choices"]["autonomy"]["value"] == "supervised"
                   or lane != rows[key]["lane"])
        data["requests"][name] = dict(identity=identity, number=number, consent=None if pending else "delegated",
                                      revision=model.digest([identity, number]), status="requested")
        save(data)
    return data["requests"][name]


def available(data, lane):
    running = {row["slot"] for row in data["operations"].values() if row["status"] == "pending"}
    running.update(data["sessions"])
    require(lane in running or len(running) < data["pin"]["limit"], CAPACITY)


def consent_step(data, key, lane):
    command = ["python3", "-I", "-B", ".agent-skills/current/skills/run-delivery/scripts/admission.py",
               "consent", "--delivery", data["pin"]["delivery"], "--lane", lane, "--subject", key]
    return ("Assignment consent is required. In the original terminal run " + shlex.join(command)
            + " then retry lead-assign or let the queued assignment run.")


def allowed(data, context, key, lane, **details):
    require(key in data["pin"]["rows"])
    row = data["pin"]["rows"][key]
    # Even while paused, a proposed change supersedes the old revision. It grants no work by itself.
    condition = request(data, key, lane, **details)
    facts = assess(data, context, key)
    require(condition["consent"] in (condition["revision"], "delegated"), consent_step(data, key, lane))
    require(condition["status"] != "pending", UNCERTAIN)
    available(data, lane)
    merged = {item["subject"] for item in context["state"].get("queue", []) if item["stage"] == "merged"}
    require(set(row["after"]) <= merged, "Wait for the approved prerequisites to land.")
    if lane in data["sessions"]:
        require(data["sessions"][lane]["binding"] == row["roles"]["executor"]["bindingDigest"],
                "The existing session cannot perform the approved work. Stop for a replan.")
    return condition, facts


def seed(c, planned):
    """Before constructing the initial seed, withhold each unapproved assignment individually."""
    with locked(c.delivery) as data:
        if not data:
            return
        pin = data["pin"]
        require(str(c.state.resolve()) == pin["directory"] and model.digest(c.raw) == pin["setup"])
        context = verified(data, before_init=True)
        admitted = set()
        for item in planned:
            key, lane = item["subject"], item["lane"]
            try:
                condition, _ = allowed(data, context, key, lane)
                require(lane in admitted or len(admitted) < pin["limit"], CAPACITY)
                condition.update(status="assigned", seeded=True)
                admitted.add(lane)
            except Held as error:
                item["lane"] = None
                print(f"{key} is held. {error}")
        save(data)
        print("Use the private delivery dispatcher for all launches and messages. A prepared assignment is not a launch.")


@contextlib.contextmanager
def assigning(c, keys, lane, note, grants, answers, base):
    with locked(c.delivery) as data:
        if not data:
            yield
            return
        require(str(c.state.resolve()) == data["pin"]["directory"] and model.digest(c.raw) == data["pin"]["setup"])
        context = verified(data)
        requests = []
        for key in keys:
            request_row, _ = allowed(data, context, key, lane, note=note, grants=grants,
                                     queued=(answers or {}).get(key), base=base)
            require(request_row["status"] != "assigned",
                    "This revision was already assigned. Use the private dispatcher for its original assignment.")
            requests.append(request_row)
        for row in requests:
            row["status"] = "pending"
        save(data)
        yield
        import decisions
        journal = decisions.state.read_journal(c.state)
        for row in requests:
            event = next((item for item in reversed(journal) if item["kind"] == "lane.assigned"
                          and item.get("subject") == row["identity"]["key"]), None)
            require(event and event["lane"] == lane, UNCERTAIN)
            row.update(status="assigned", seeded=False, event=model.digest(event))
        save(data)


def consent(delivery, lane, subject, *, waiting=False):
    with locked(delivery) as data:
        require(data, UNAVAILABLE)
        context = verified(data)
        if waiting:
            require(not subject and lane in context["state"]["laneOwnership"] and lane not in data["sessions"])
            keys = [key for key, row in data["pin"]["rows"].items() if row["lane"] == lane]
            require(keys)
            subject = keys[0]
            row = request(data, subject, lane, waiting=True)
        else:
            row = data["requests"].get(subject)
        require(row and row["identity"]["lane"] == lane and row["status"] == "requested", CONSENT)
        assess(data, context, subject)
        confirm(describe_consent(data, row))
        assess(data, verified(data), subject)
        row["consent"] = row["revision"]
        save(data)
        return row["revision"]


def approved_launch(pin, keys, live, session=None):
    """Live capabilities may tighten a minimum but cannot relax the approved one."""
    model.validate_launch(live)
    live = live.copy()
    bindings = set()
    for key in keys:
        role = pin["rows"][key]["roles"].get(live["role"])
        require(role and (role["host"], role["surface"]) == (live["host"], live["surface"]))
        bindings.add(role["bindingDigest"])
        live["floor"] = max(live.get("floor", "fast"), role["floor"], key=model.CLASSES.index)
        live["required"] = sorted(set(live.get("required", [])) | set(role["required"]))
    require(len(bindings) == 1, "Split the work into separately permitted assignments.")
    binding = bindings.pop()
    if session:
        require(binding == session["binding"] and live.get("resume", binding) == binding
                and live.get("inherited", session["expected"]) == session["expected"])
        live.update(modelControl=False, resume=binding, inherited=session["expected"])
    else:
        require("resume" not in live)
    return live, binding


def reserve(data, slot, subjects, operation, decision, **payload):
    """Persist exactly one pending operation before the driver can start work."""
    require(not any(op["status"] == "pending" and op["slot"] == slot for op in data["operations"].values()),
            UNCERTAIN)
    available(data, slot)
    session = data["sessions"].get(slot)
    selected = decision["selected"]
    require(not session or (session["binding"] == selected["bindingDigest"] and not decision["arguments"]))
    envelope = dict(operation=operation, action="message" if session else "start",
                    arguments=decision["arguments"], host=selected["host"], surface=selected["surface"],
                    delivery=data["pin"]["delivery"], subjects=subjects, **payload)
    if session:
        envelope["session"] = session["session"]
    data["operations"][operation] = dict(status="pending", slot=slot, subjects=subjects,
                                          binding=selected["bindingDigest"], expected=decision["expected"],
                                          envelope=model.digest(envelope))
    save(data)
    return envelope


def deliver(envelope, receiver):
    """A lost reply is uncertain. A receipt acknowledges transport only, never completion or approval."""
    delivery, operation = envelope["delivery"], envelope["operation"]
    try:
        receipt = receiver(envelope)
    except Exception as error:
        raise Held(UNCERTAIN) from error
    with locked(delivery) as data:
        require(data, UNCERTAIN)
        row = data["operations"][operation]
        session = receipt.get("session") if isinstance(receipt, dict) else None
        require(row["status"] == "pending" and row["envelope"] == model.digest(envelope)
                and isinstance(session, str) and session.strip() and envelope.get("session", session) == session
                and receipt.get("status") == "received" and receipt.get("operation") == operation
                and not any(other["session"] == session and slot != row["slot"]
                            for slot, other in data["sessions"].items()), UNCERTAIN)
        data["sessions"][row["slot"]] = dict(session=session, binding=row["binding"], expected=row["expected"])
        row.update(status="received", receipt=dict(status="received", operation=operation, session=session))
        save(data)
        return row["receipt"]


def assigned(data, context, key, *, waiting=False):
    """A plan or a queued instruction alone never authorizes a host call."""
    name = "waiting:" + key if waiting else key
    row = data["requests"].get(name)
    require(row, CONSENT)
    require(row["status"] == ("requested" if waiting else "assigned")
            and row["consent"] in ("delegated", row["revision"]),
            CONSENT if waiting else consent_step(data, key, row["identity"]["lane"]))
    identity = row["identity"]
    lane = identity["lane"]
    state = context["state"]
    require(lane in state["laneOwnership"] and any(item["id"] == lane for item in state["lanes"]))
    if waiting:
        require(not any(item["lane"] == lane and item["stage"] != "settled" for item in state["planned"]),
                "This lane has work. Dispatch its approved assignment.")
    else:
        require(any(item["subject"] == key and item["lane"] == lane and item["stage"] != "settled"
                    for item in state["planned"]))
        latest = next((event for event in reversed(context["journal"])
                       if event.get("subject") == key and event["kind"] == "lane.assigned"), None)
        require(row["seeded"] and (not latest or latest["data"].get("seeded") and latest["lane"] == lane)
                or not row["seeded"] and latest and row["event"] == model.digest(latest) and latest["lane"] == lane)
    return row, assess(data, context, identity["key"])


def dispatch_lane(delivery, lane, subjects, live, receiver, *, waiting=False):
    """Trusted host bridge for a new lane, an idle launch or a message to its existing session."""
    require(callable(receiver), DRIVER)
    with locked(delivery) as data:
        require(data, UNAVAILABLE)
        context, pin = verified(data), data["pin"]
        require(isinstance(subjects, list) and len(subjects) == len(set(subjects))
                and waiting is (not subjects) and live["role"] == "executor")
        work = [assigned(data, context, key, waiting=waiting) for key in subjects or [lane]]
        require(all(row["identity"]["lane"] == lane for row, _ in work))
        operation = model.digest([pin["work"], lane, [row["revision"] for row, _ in work]])
        old = data["operations"].get(operation)
        if old:
            require(old["status"] == "received", UNCERTAIN)
            return old["receipt"]
        session = data["sessions"].get(lane)
        require(not waiting or not session, "A session already exists. Dispatch only its next approved assignment.")
        keys = [row["identity"]["key"] for row, _ in work]
        launch, binding = approved_launch(pin, keys, live, session)
        args = SimpleNamespace(work=pin["work"], digest=pin["policyDigest"], lane_launch=not session,
                               owner_replan=None, reason=None)
        tasks = [dict(facts["task"], subject=key) for key, (_, facts) in zip(subjects, work)]
        decision = model.assignment(args, dict(tasks=tasks, live=launch, waiting=waiting), scope=pin["revision"])
        require(decision["status"] == "selected" and decision["selected"]["bindingDigest"] == binding)
        envelope = reserve(data, lane, subjects, operation, decision, lane=lane, work=pin["work"])
    return deliver(envelope, receiver)


def review_policy(delivery, stage, subject):
    """A new review pins the approved policy. A later round keeps the original work identity."""
    with locked(delivery) as data:
        if not data:
            return None, None
        context = verified(data, lead=False)
        pin = data["pin"]
        keys = [subject] if stage == "story" else list(pin["rows"])
        require(stage == "story" or stage == "integration" and subject == delivery)
        scope = review_scope(data, context, stage, keys)
        return dict(delivery=delivery, revision=pin["revision"], checkout=str(Path.cwd()),
                    assignments=scope), context["spec"]


def review_scope(data, context, stage, keys):
    scope = {}
    for key in keys:
        if stage == "story":
            row, _ = assigned(data, context, key)
            require(any(op["status"] == "received" and key in op["subjects"]
                        and op["slot"] == row["identity"]["lane"] for op in data["operations"].values()),
                    "Confirm delivery of this assignment to the executor before launching a reviewer.")
            scope[key] = row["revision"]
        else:
            assess(data, context, key)
            scope[key] = data["pin"]["rows"][key]["revision"]
    return scope


def confirmed(approval, operation):
    """No pending transport may be promoted to a host result."""
    with locked(approval["delivery"]) as data:
        require(data and data["pin"]["revision"] == approval["revision"]
                and data["operations"].get(operation, {}).get("status") == "received", UNCERTAIN)


def check_candidate(checkout, candidate, tree):
    def git(*args):
        return model.git("-C", checkout, *args).decode().strip()
    require(git("rev-parse", "HEAD") == candidate and git("rev-parse", "HEAD^{tree}") == tree
            and not git("status", "--porcelain", "--untracked-files=all"),
            "The candidate changed. Prepare the current clean commit before dispatch.")


def review_request(state, lens, short, live, replace, resume, receiver):
    import model_review
    require(callable(receiver), DRIVER)
    approval = state["approval"]
    with locked(approval["delivery"]) as data:
        require(data and data["pin"]["revision"] == approval["revision"])
        context = verified(data)
        keys = list(approval["assignments"])
        require(review_scope(data, context, state["stage"], keys) == approval["assignments"]
                and model.digest(context["spec"]) == state["policyDigest"])
        check_candidate(approval["checkout"], state["identity"]["candidate"], state["identity"]["tree"])
        slot = "review:" + model.digest([state["work"], lens])
        session = data["sessions"].get(slot)
        require(bool(session) == resume, "Resume the same reviewer or return to the lead for a replan.")
        available(data, slot)
        require(not any(op["status"] == "pending" and op["slot"] == slot for op in data["operations"].values()),
                UNCERTAIN)
        attempt = model_review.prepare_attempt(
            state, lens, short, live, replace, resume,
            authorized=lambda launch: approved_launch(data["pin"], keys, launch, session))
        operation = attempt["attempt"]
        envelope = reserve(data, slot, keys, operation, attempt, work=state["work"], attempt=operation,
                           lens=lens, prompt=attempt["prompt"], result=attempt["result"])
    return dict(deliver(envelope, receiver), attempt=operation, result=attempt["result"])


def dispatch_review(meta, preparation, lens, live, receiver, *, resume=False, replace=None):
    """Use the original prepared lens, candidate and result destination in the trusted driver."""
    import model_review
    try:
        with model_review.lock():
            path = Path(meta)
            value = model.read_json(path, "preparation")
            marker = value["selection"]
            state = model_review.current(value, marker["stage"], marker["subject"])
            require(state and state.get("approval") and state["consumed"] is None
                    and marker["preparation"] == preparation and lens in value["lenses"]
                    and path.resolve() == Path(state["folder"]) / f"round-{value['round']}.meta.json")
            return model_review.dispatch(state, lens, state["shorts"][lens], live, replace, resume, receiver=receiver)
    except Held:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise Held("Check the current review preparation and its pending attempts in the original checkout.") from error


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["consent"])
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--lane", required=True)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--subject")
    which.add_argument("--waiting", action="store_true")
    args = parser.parse_args(argv)
    try:
        number = consent(args.delivery, args.lane, args.subject, waiting=args.waiting)
        print("Consent recorded for revision", number)
        return 0
    except Held as error:
        print(error)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
