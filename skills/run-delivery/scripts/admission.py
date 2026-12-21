"""The originating lead's private writer for explicitly approved delivery work."""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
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
SHARED = "A shared record needs a common admission writer. Keep this strategy advisory until one is available."
RECEIPT = ("Wait for the original host to confirm this exact assignment, then retry lane-start. "
           "Do not dispatch another session.")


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


def present(path):
    # An inaccessible file must not silently select the inherited path.
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def enrolled(delivery):
    try:
        return any(present(path) for path in paths(delivery))
    except (OSError, ValueError) as error:
        raise Held(UNAVAILABLE) from error


def approved_record(delivery):
    """Load both private copies of the approval binding while holding its writer lock."""
    import decisions
    path, marker = paths(delivery)
    data = decisions.saved(path)
    decisions.private_path(marker)
    pin = data["pin"]
    require(pin["delivery"] == delivery and pin["repository"] == str(model.store().parent.resolve())
            and model.read_json(marker, "approval") == {"digest": model.digest(pin)}, UNAVAILABLE)
    return data


@contextlib.contextmanager
def locked(delivery, *, creating=False):
    """Serialize admission in the common repository across every worktree and lead restart."""
    if not creating and not enrolled(delivery):
        yield None
        return
    try:
        import decisions
        path, marker = paths(delivery)
        decisions.private_path(path.parent.parent, directory=True)
        if creating:
            path.parent.mkdir(mode=0o700, exist_ok=True)
        decisions.private_path(path.parent, directory=True)
        with os.fdopen(os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if creating and not present(marker) and not present(path):
                yield None
                return
            yield approved_record(delivery)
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
             f"Destination {label(args.host)}. Up to {view['concurrencyLimit']} simultaneous sessions, "
             f"including {review_slots(view)} reserved for independent review."]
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
                  "The installed admission.py bridge requires a trusted host driver for every launch and message.",
                  "If unavailable, decline now and ask the lead to verify the driver before approving.",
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


def review_slots(view):
    return max(len(story["lenses"]) for story in view["stories"])


def accept(args, edit, context, view):
    """Re-read trusted inputs after confirmation. Never persist a prompt or a dashboard draft."""
    import decisions
    import rehearse
    require(decisions.terminal_identity(), "Approve the proposal in the original private terminal.")
    require(args.accept == revision(view) and view["source"].get("starting") and args.delivery)
    require(context["policy"]["mode"] == "select",
            "Model selection is disabled or observing. Keep inherited execution and the preview advisory.")
    require(not edit.get("ambiguous")
            and context["installation"] == "available" and context["signIn"] == "verified"
            and not context["setupProblem"] and not context["unknown"] and view["stories"],
            "Verify this setup, installation, sign-in and current observations before approving.")
    if context["observed"].get("estimate") is not None:
        require(view["cost"]["estimate"] is not None)
    require(not any(a.get("blocking") and a.get("gates", "start") == "start" and a.get("state") != "done"
                    for a in view["approvals"]),
            "Complete mandatory start approvals through the lead and refresh the preview before accepting.")
    rows, choices, autonomy = {}, set(), set()
    for row in view["stories"]:
        proposal = row["proposal"]
        require(not row.get("reviewProblem") and proposal and proposal["status"] == "eligible"
                and "assign" in proposal["permissions"] and row["lane"] and row["lane"] != "unassigned")
        facts, _ = rehearsal.subject_facts(context, row)
        require(facts and not facts.get("retry"))
        roles = {r["role"]: r for r in proposal["roles"] if r["status"] == "recommended"}
        missing = {"executor", "reviewer", "adversarial"} - roles.keys()
        require(not missing, f"Verify the {', '.join(sorted(missing))} pairing for {label(row['subject'])} "
                "before approving. Keep the preview as a draft.")
        choices.add(proposal["choices"]["intelligence"]["value"])
        autonomy.add(proposal["choices"]["autonomy"]["value"])
        rows[row["subject"]] = dict(lane=row["lane"], after=row["after"], title=row["title"],
                                    addedRisks=row["addedRisks"], revision=proposal["revision"],
                                    scope=proposal["scope"], choices=proposal["choices"], roles=roles)
    require(len(choices) == 1 and view["concurrencyLimit"])
    require(len(autonomy) == 1, "Stories have different autonomy settings. Compare again with one explicit "
            "--autonomy choice for the whole delivery.")
    reviewers, limit = review_slots(view), view["concurrencyLimit"]
    require(limit > reviewers, f"The requested limit is {limit} sessions. One executor and {reviewers} independent "
            f"reviewers need at least {reviewers + 1}. If permitted, compare again with --concurrency {reviewers + 1}.")
    source = view["source"]
    root = Path.cwd()
    main = model.store().parent.resolve().parent
    setup = model.registered_document(source["head"], f".agents/deliveries/{args.delivery}.json", "setup", {})
    own, binding, _ = rehearse.settings(source["head"])
    directory = rehearse.record_directory(setup, own, binding)
    branch = setup.get("baseBranch") or binding.get("base", {}).get("ref")
    current = model.git("branch", "--show-current").decode().strip()
    lead = main / rehearse.flow.expand(own.get("laneCheckout", ".orchestration/lanes/{key}"), key=args.delivery)
    require(branch and root in (main, lead) and (current == branch or root == lead
            and current in ("", "lead/" + args.delivery) and os.environ.get("RUN_DELIVERY_BASE") == branch),
            UNAVAILABLE)
    install = rehearse.dashboard_installation(root)
    if root != main:
        require(install == rehearse.dashboard_installation(main))
    import program_controls
    budget = program_controls.selected_budget(args.delivery, source)
    summary = describe_strategy(args, root, view, rows)
    if budget:
        summary += "\nShared launch limits " + label(budget) + " · " + program_controls.MONITOR
    confirm(summary)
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
                   policy=model.digest(context["policy"]), rules=model.digest(context["strategy"]),
                   integration=setup.get("integrationTarget"), remote=own.get("remote") or binding.get("base", {}).get("remote", "origin"),
                   cost=view["cost"], approvals=view["approvals"], limit=limit, reviewers=reviewers,
                   work=work, policyDigest=pinned["policyDigest"],
                   installation=model.digest(install), approvedAt=int(time.time()))
        if budget:
            pin["budget"] = budget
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


def checkout_git(pin, root):
    """A path, branch and commit can all match in a different clone."""
    def git(*args):
        return model.git("-C", str(root), *args).decode().strip()

    require(git("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir").splitlines()
            == [str(root), pin["repository"]], "Restore the original linked checkout in the approved repository.")
    return git


def remote_heads(pin, integration):
    git = checkout_git(pin, pin["root"])

    def read(branch):
        require(branch)
        ref = "refs/heads/" + branch
        head, _, name = git("ls-remote", "--refs", pin["remote"], ref).partition("\t")
        require(head and name == ref, "Verify the current remote branch with the lead before continuing.")
        return head

    return read(pin["branch"]), read(pin["integration"]) if integration else None


def advanced_source(pin, state, journal, heads, *, integration):
    """Only a verified landing, reconciled move or final integration can change the approved base."""
    import rehearse
    root, source = Path(pin["root"]), pin["source"]
    git = checkout_git(pin, root)
    current, head = git("branch", "--show-current"), git("rev-parse", "HEAD")
    require(current == pin["branch"] or root != Path(pin["repository"]).parent
            and current in ("", "lead/" + pin["delivery"]) and os.environ.get("RUN_DELIVERY_BASE") == pin["branch"])
    files = [source["plan"], f".agents/deliveries/{pin['delivery']}.json", ".agents/run-delivery.json",
             ".agents/flow.json", ".agents/orchestration.json"]
    require(not git("diff", "--name-only", source["head"], "--", *files)
            and not git("diff", "--name-only", source["head"], head, "--", *files))
    # A stale local branch is not a reading of the base from which a lane will actually start.
    remote, target = heads
    base = state.get("meta", {}).get("baseHead") or source["head"]
    require(remote == base and (integration or head == base),
            "The delivery base moved. Reconcile the remote branch and refresh the approved scope before continuing.")
    if head == source["head"] and not integration:
        return source
    meta = state["meta"]
    require(base and git("merge-base", source["head"], base) == source["head"]
            and git("merge-base", base, head) == base)
    if integration:
        step = meta["integration"]
        require(pin["integration"] and step == dict(target=pin["integration"], base=pin["branch"], remote=pin["remote"])
                and all(item["stage"] == "merged" for item in state["queue"])
                and all(item["stage"] == "settled" or any(q["subject"] == item["subject"] for q in state["queue"])
                        for item in state.get("planned", [])))
        require(target)
    else:
        require(head == base)
        move = meta.get("baseMove") or {}
        moved = move.get("to") == head and any(
            e["kind"] == "base.moved" and e["data"].get("to") == head and e["data"].get("from") == move["from"]
            and e["data"].get("merged") == move["defaultHead"] for e in journal)
        reader = rehearse.flow._region_ownership()
        landed = any(e["kind"] == "candidate.merged" and e.get("subject") in pin["rows"]
                     and reader.merge_commit(root, head, e["data"]["head"], rehearse.flow.landed_onto(e)) == head
                     for e in reversed(journal))
        require(moved or landed)
        target = head
    number = source["version"] + int(git("rev-list", "--count", f"{source['head']}..{head}")) + int(integration)
    scope = dict(source, head=head, target=target, version=number, integration=integration)
    scope["identity"] = model.digest([pin["revision"], scope])
    return scope


def scope_step(delivery, integration):
    return (f"Refresh the private observations and grants. Run python3 -I -B "
            f".agent-skills/current/skills/run-delivery/scripts/admission.py scope --delivery {shlex.quote(delivery)}"
            + (" --integration" if integration else "") + " in the original checkout.")


def verified(data, *, before_init=False, lead=True, integration=False, scope_only=False, heads=None):
    """One current reading per admission. Registration supplies policy, never the lane's checkout."""
    import rehearse
    pin = data["pin"]
    root, directory = Path(pin["root"]), Path(pin["directory"])
    if lead:
        require(root == Path.cwd(), UNAVAILABLE)
    require(model.digest(rehearse.dashboard_installation(root)) == pin["installation"])
    spec = model.resume(pin["work"], pin["policyDigest"])
    registered = model.registered_commit()
    policy = model.registered_document(registered, ".agents/model-policy.json", "policy", model.OFF)
    rules = model.registered_document(registered, ".agents/delivery-strategy.json",
                                      "strategy", {"version": 1})
    require(registered and model.digest(policy) == pin["policy"] and model.digest(rules) == pin["rules"]
            and spec == dict(policy, posture=spec["posture"]) and spec["mode"] == "select")
    state, journal = {}, []
    if not before_init:
        import decisions
        require(data.get("initialized"), "Finish the original lead-init before requesting work.")
        registered = model.read_json(rehearse.flow.registry_path(root, pin["delivery"]), "registered lead")
        require(all(registered[k] == pin[v] for k, v in
                    (("key", "delivery"), ("lead", "root"), ("base", "branch"), ("state", "directory"))), UNAVAILABLE)
        try:
            state = decisions.state.read_state(directory)
            journal = decisions.state.read_journal(directory)
            require(not state["meta"].get("collab"), SHARED)
            require(state["meta"].get("trackerParent") == pin["delivery"]
                    and state == decisions.state.read_state(directory, for_write=True),
                    UNAVAILABLE)
        except decisions.state.StateError as error:
            raise Held(UNAVAILABLE) from error
        require(not rehearse.flow.latest_close(journal), PAUSED)
    if heads is None:
        heads = remote_heads(pin, integration)
    source = advanced_source(pin, state, journal, heads, integration=integration)
    if scope_only:
        return source
    observed = fresh_observations(pin, source, integration)
    return dict(source=source, observed=observed, unknown=None, policy=policy, strategy=rules,
                state=state, journal=journal, spec=spec)


def fresh_observations(pin, source, integration):
    import rehearse
    observed, missing = rehearse.observations(source, int(time.time()))
    require(observed and not missing, scope_step(pin["delivery"], integration))
    require(material(observed) == pin["inputs"])
    return observed


@contextlib.contextmanager
def committing(data, context, *, lead=True, integration=False):
    """Lock order: review (if needed), approval, ownership (assignment only), record.

    Resolve the model and read remote facts before taking the workflow writer's lock. Never
    hold that lock over a workflow command, a prompt or the external receiver.
    """
    import decisions
    pin = data["pin"]
    heads = remote_heads(pin, integration)
    directory = Path(pin["directory"])
    try:
        with decisions.state.file_lock(directory / decisions.state.STATE_LOCK, shared=True):
            # Reuse the ordinary verifier with the remote reading above. Local policy, installation,
            # checkout, record and private observations can all change while waiting for the writer.
            require(approved_record(pin["delivery"]) == data, UNAVAILABLE)
            current = verified(data, lead=lead, integration=integration, heads=heads)
            require(model.digest(current) == model.digest(context),
                    "The delivery changed during selection. Check holds, assignments and file ownership again.")
            yield
    except decisions.state.StateError as error:
        raise Held(UNAVAILABLE) from error


def assess(data, context, key):
    pin = data["pin"]
    require(key in pin["rows"], "This assignment is outside the approved delivery. Request a fresh preview.")
    import controls
    controls.admission(data, key)
    row = pin["rows"][key]
    facts, missing = rehearsal.subject_facts(context, dict(row, subject=key))
    require(facts and not missing)
    request = dict(version=1, delivery=context["source"]["delivery"], outcome=row["title"], **pin["edit"])
    result = strategy.resolve(request, facts, context["policy"], context["strategy"], context["source"]["policyCommit"])
    require(result["status"] == "eligible" and not facts.get("retry") and "assign" in result["permissions"])
    # Compare the new grant with the original, excluding only its authorized progression. All permission,
    # role, host, cost and operator checks above and below use the actual current grant.
    normalized = dict(facts, scope=row["scope"], grant=dict(facts["grant"], scope=row["scope"]))
    comparable = strategy.resolve(request, normalized, context["policy"], context["strategy"],
                                  context["source"]["policyCommit"])
    require(comparable["revision"] == row["revision"])
    require(not context["state"].get("meta", {}).get("hold"), PAUSED)
    require(not any(check.get("blocking") and check.get("gates", "start") == "start" and check.get("state") != "done" for check in pin["approvals"]),
            "Complete the plan's mandatory approvals first.")
    if context["journal"]:
        import decisions
        require(key not in decisions.state._holds(context["journal"]), PAUSED)
    require(not (set(result["decisions"]["assignment"]["missing"]) - {"strategy", "assignment"}),
            "A separate required checkpoint or permission is outstanding.")
    return facts


def request(data, key, lane, *, source, note=None, grants=(), queued=None, base=None, waiting=False):
    """A new revision invalidates the preceding consent, even if later moved back to the first lane."""
    rows = data["pin"]["rows"]
    identity = dict(key=key, lane=lane, note=note, grants=list(grants), queued=queued, base=base, waiting=waiting,
                    strategy=data["pin"]["revision"], source=source)
    name = "waiting:" + lane if waiting else key
    old = data["requests"].get(name)
    import controls
    controls.admission(data, key)
    if not old or old["identity"] != identity or old["status"] == "ended":
        require(not old or old["status"] != "pending", UNCERTAIN)
        require(not old or not old.get("retryOf") or old.get("operation"),
                "A failed assignment awaits its one retry. Keep the original revision and confirm it first.")
        # A draft may replace a request, never the existing executor's claim on the subject.
        require(not any(key in op["revisions"] and op["slot"] != lane and "ended" not in op
                        for op in data["operations"].values()),
                "Confirm cancellation and reconcile the original assignment first.")
        require(not any(op["status"] == "pending" and key in op["subjects"] for op in data["operations"].values()),
                UNCERTAIN)
        number = old["number"] + 1 if old else 1
        successor = data.get("controls", {}).get(key, {}).get("successor")
        if successor:
            require((lane == data["controls"][key]["priorLane"]) == (successor == "restart"),
                    "Use the agreed successor lane and confirm its new assignment.")
        pending = (waiting or grants or successor or rows[key]["choices"]["autonomy"]["value"] == "supervised"
                   or lane != rows[key]["lane"])
        data["requests"][name] = dict(identity=identity, number=number, consent=None if pending else "delegated",
                                      revision=model.digest([identity, number]), status="requested")
        save(data)
    return data["requests"][name]


def require_no_recovery(data, lane):
    """Only reconciliation may close a session whose stop still needs evidence."""
    for key, control in data.get("controls", {}).items():
        if control.get("recovery"):
            issued = data.get("issued", {}).get(key) or data["requests"][key]
            require(issued["identity"]["lane"] != lane,
                    "This lane is waiting for a confirmed stop. Reconcile the existing session first.")


def available(data, lane, *, group=()):
    require_no_recovery(data, lane)
    running = {row["slot"] for row in data["operations"].values() if row["status"] == "pending"}
    require(lane not in running, UNCERTAIN)
    running.update(data["sessions"])
    # The first reviewer reserves its entire set. Two stories may not each take half
    # the same pair of slots, even before transport confirms either first attempt.
    for operation, row in data["operations"].items():
        session = data["sessions"].get(row["slot"])
        if row["status"] == "pending" or session and session["operation"] == operation:
            running.update(row.get("reviewSlots", []))
    running.update(row["identity"]["lane"] for row in data["requests"].values()
                   if row["status"] in ("assigned", "pending") and not row.get("operation"))
    limit = data.get("limit", data["pin"]["limit"])
    if lane not in running and not group:
        occupied = sum(not slot.startswith("review:") for slot in running)
        reason = ("The specialist needs a separate slot. Wait for another session to end or ask the lead for help."
                  if lane.startswith("advice:") else "All execution slots are in use. Wait for an ended lane.")
        require(occupied < limit - data["pin"]["reviewers"], reason + " Keep the independent review slots free.")
    require(len(running.union(group, {lane})) <= limit, CAPACITY)


def consent_step(data, key, lane):
    command = ["python3", "-I", "-B", ".agent-skills/current/skills/run-delivery/scripts/admission.py",
               "consent", "--delivery", data["pin"]["delivery"], "--lane", lane, "--subject", key]
    return ("Assignment consent is required. In the original terminal run " + shlex.join(command)
            + " then retry lead-assign or let the queued assignment run.")


def consented(data, row):
    session = data["sessions"].get(row["identity"]["lane"])
    return row["consent"] == "delegated" or (
        row["consent"] == row["revision"] and row["destination"] == (session and session["session"]))


def allowed(data, context, key, lane, **details):
    require(key in data["pin"]["rows"])
    row = data["pin"]["rows"][key]
    # Even while paused, a proposed change supersedes the old revision. It grants no work by itself.
    condition = request(data, key, lane, source=context["source"]["identity"], **details)
    import controls
    controls.admission(data, key, starting=True)
    facts = assess(data, context, key)
    require(consented(data, condition), consent_step(data, key, lane))
    require(condition["status"] != "pending", UNCERTAIN)
    available(data, lane)
    if row["after"]:
        import decisions
        require(context["state"] and set(row["after"]) <= decisions.state._landed_subjects(context["state"]),
                "Wait for the approved prerequisites to land.")
    if lane in data["sessions"]:
        require(data["sessions"][lane]["binding"] == row["roles"]["executor"]["bindingDigest"],
                "The existing session cannot perform the approved work. Stop for a replan.")
    return condition, facts


def recovering_seed(c):
    with locked(c.delivery) as data:
        return bool(data and data.get("seeding") and not data.get("initialized") and not data["operations"]
                    and present(c.state / "state.json"))


def seed(c, planned, *, recovering=False):
    """Before constructing the initial seed, withhold each unapproved assignment individually."""
    with locked(c.delivery) as data:
        if not data:
            return
        pin = data["pin"]
        require(str(c.state.resolve()) == pin["directory"] and model.digest(c.raw) == pin["setup"])
        context = verified(data, before_init=True)
        require(not data.get("initialized") and not data["operations"] and (
                recovering or not any(present(c.state / name) for name in ("state.json", "journal.jsonl"))),
                "This delivery already has authorized work. Restore its original record.")
        intent = model.digest([pin["revision"], planned])
        require(data.get("seeding", intent) == intent)
        # A retry can rebuild only this exact, still-unwritten seed. Never count its own reservations twice.
        if not recovering:
            data.update(seeding=intent, requests={})
            save(data)
        for item in planned:
            key, lane = item["subject"], item["lane"]
            try:
                condition, _ = allowed(data, context, key, lane)
                condition.update(status="assigned", seeded=True)
            except Held as error:
                item["lane"] = None
                print(f"{key} is held. {error}")
        if not recovering:
            save(data)
        return intent


def finish_seed(c, intent, seed, *, recovering=False):
    """Resume only the matching, pristine initial record, with zero or one matching start fact."""
    import decisions
    with locked(c.delivery) as data:
        require(data and data.get("seeding") == intent and not data["operations"], UNAVAILABLE)
        try:
            with decisions.state.file_lock(c.state / decisions.state.STATE_LOCK, shared=True):
                state = decisions.state.read_state(c.state, for_write=True)
                journal = decisions.state.read_journal(c.state)
                expected = decisions.state.initial_state(c.raw.get("headline", c.delivery))
                expected["meta"]["updatedAt"] = state["meta"]["updatedAt"]
                expected["meta"]["writerGeneration"] = decisions.state.writer_generation()
                expected = decisions.state.merge_patch(expected, seed)
                for lane, original in zip(expected["lanes"], state["lanes"]):
                    lane["since"] = original["since"]
                require(expected == state, "The interrupted delivery record changed. Reconcile it before continuing.")
                start = dict(base=dict(ref=c.base_ref, head=data["pin"]["source"]["head"]))
                require((recovering and not journal) or (
                    len(journal) == 1 and journal[0]["kind"] == "record.started" and journal[0]["data"] == start),
                    "Check the interrupted delivery's original start before continuing.")
                if recovering:
                    return bool(journal)
                del data["seeding"]
                data["initialized"] = True
                save(data)
        except decisions.state.StateError as error:
            raise Held(UNAVAILABLE) from error


@contextlib.contextmanager
def assigning(c, keys, lane, note, grants, answers, base, plan_root, flow):
    with locked(c.delivery) as data, contextlib.ExitStack() as guard:
        if not data:
            yield
            return
        require(str(c.state.resolve()) == data["pin"]["directory"] and model.digest(c.raw) == data["pin"]["setup"])
        require(plan_root is None, "Name every new file grant with --grant before confirming this assignment.")
        import decisions
        guard.enter_context(flow.ownership_lock(c))
        context = verified(data)
        pending = decisions.state.pending_assignments(context)
        requests = []
        for key in keys:
            require(pending.get(key, {}).get("id") == (answers or {}).get(key),
                    "The queued assignment changed. Read the current instruction before assigning.")
            request_row, _ = allowed(data, context, key, lane, note=note, grants=grants,
                                     queued=(answers or {}).get(key), base=base)
            require(request_row["status"] != "assigned",
                    "This revision was already assigned. Use the private dispatcher for its original assignment.")
            requests.append(request_row)
        with committing(data, context):
            for row in requests:
                row["status"] = "pending"
            save(data)
        try:
            yield True
        except flow.Stop:
            # A refused grant can precede every write. A partial grant or an interrupted
            # writer, in contrast, keeps its reservation pending until independently reconciled.
            with decisions.state.file_lock(c.state / decisions.state.STATE_LOCK, shared=True):
                if (decisions.state.read_state(c.state, for_write=True) == context["state"]
                        and decisions.state.read_journal(c.state) == context["journal"]):
                    for row in requests:
                        row["status"] = "requested"
                    save(data)
            raise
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
            row = request(data, subject, lane, waiting=True, source=context["source"]["identity"])
        else:
            row = data["requests"].get(subject)
        require(row and row["identity"]["lane"] == lane and row["status"] == "requested", CONSENT)
        require(row["identity"]["source"] == context["source"]["identity"])
        assess(data, context, subject)
        destination = data["sessions"].get(lane, {}).get("session")
        if row.get("destination") != destination:
            row.update(consent=None, destination=destination, number=row["number"] + 1)
            row["revision"] = model.digest([row["identity"], row["number"], destination])
            save(data)
        description = describe_consent(data, row)
        pending = model.digest([data["pin"], row, data["sessions"].get(lane)])
    confirm(description)
    with locked(delivery) as data:
        require(data, UNAVAILABLE)
        row = data["requests"].get("waiting:" + lane if waiting else subject)
        require(row and pending == model.digest([data["pin"], row, data["sessions"].get(lane)]))
        context = verified(data)
        require(row["identity"]["source"] == context["source"]["identity"])
        assess(data, context, subject)
        row["consent"] = row["revision"]
        row["destination"] = data["sessions"].get(lane, {}).get("session")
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
                and live.get("inherited", session.get("confirmed")) == session["expected"],
                "Confirm the inherited model and effort of the original session before continuing.")
        live.update(modelControl=False, resume=binding, inherited=session["expected"])
    else:
        require("resume" not in live)
    return live, binding


def reserve(data, slot, subjects, operation, decision, *, group=(), receiver=None, **payload):
    """Persist exactly one pending operation before the driver can start work."""
    require(operation not in data["operations"], UNCERTAIN)
    available(data, slot, group=group)
    session = data["sessions"].get(slot)
    selected = decision["selected"]
    require(not session or (session["binding"] == selected["bindingDigest"] and not decision["arguments"]))
    envelope = dict(operation=operation, action="message" if session else "start",
                    arguments=decision["arguments"], host=selected["host"], surface=selected["surface"],
                    delivery=data["pin"]["delivery"], subjects=subjects, **payload)
    if session:
        envelope["session"] = session["session"]
    if data["pin"].get("budget"):
        envelope["reservation"] = uuid.uuid4().hex
    data["operations"][operation] = dict(status="pending", slot=slot, subjects=subjects, at=int(time.time()),
                                         reviewSlots=list(group),
                                         revisions={item["subject"]: item["revision"] for item in payload.get("assignments", [])},
                                         binding=selected["bindingDigest"], expected=decision["expected"],
                                         envelope=model.digest(envelope))
    import program_controls
    with program_controls.admitting(data, slot, group, operation, receiver, message=bool(session)):
        if data["pin"].get("budget"):
            data["operations"][operation]["action"] = envelope["action"]
        save(data)
    return envelope


def deliver(envelope, receiver):
    """A lost reply is uncertain. A receipt acknowledges transport only, never completion or approval."""
    delivery, operation = envelope["delivery"], envelope["operation"]
    with locked(delivery) as data:
        require(data, UNAVAILABLE)
        row = data["operations"][operation]
        require(row["status"] == "pending" and not row.get("sending")
                and row["envelope"] == model.digest(envelope), UNCERTAIN)
        if data["pin"].get("budget"):
            import program_controls
            with program_controls.admitting(data, row["slot"], (), operation, receiver, sending=True):
                row["sending"] = True
                save(data)
    try:
        receipt = receiver(envelope)
    except Exception as error:
        raise Held(UNCERTAIN) from error
    return acknowledge(envelope, receipt)


def acknowledge(envelope, receipt):
    delivery, operation = envelope["delivery"], envelope["operation"]
    with locked(delivery) as data:
        require(data, UNCERTAIN)
        row = data["operations"][operation]
        session = receipt.get("session") if isinstance(receipt, dict) else None
        require(row["status"] == "pending" and row["envelope"] == model.digest(envelope)
                and isinstance(session, str) and session.strip() and envelope.get("session", session) == session
                and receipt.get("status") == "received" and receipt.get("operation") == operation
                and not any(other["session"] == session and slot != row["slot"]
                            for slot, other in data["sessions"].items()), UNCERTAIN)
        prior = data["sessions"].get(row["slot"], {})
        pairing = receipt.get("confirmed", prior.get("confirmed"))
        require(pairing is None or pairing == row["expected"], UNCERTAIN)
        data["sessions"][row["slot"]] = dict(session=session, binding=row["binding"], expected=row["expected"],
                                              confirmed=pairing, operation=operation)
        row.update(status="received", receivedAt=int(time.time()),
                   receipt=dict(status="received", operation=operation, session=session))
        save(data)
        return row["receipt"]


def release_idle(delivery, operation, inspect):
    """A trusted status read can release an ended idle session. No cancellation or retry is attempted."""
    import decisions
    require(callable(inspect), DRIVER)

    def idle(data):
        require(data, UNAVAILABLE)
        op = data["operations"].get(operation)
        require(op and op["status"] == "received", UNCERTAIN)
        if "ended" in op:
            return op, None
        slot = op["slot"]
        require_no_recovery(data, slot)
        session = data["sessions"].get(slot)
        require(session and session["operation"] == operation
                and not any(other["status"] == "pending" and other["slot"] == slot
                            for other in data["operations"].values()), UNCERTAIN)
        try:
            state = decisions.state.read_state(Path(data["pin"]["directory"]), for_write=True)
        except decisions.state.StateError as error:
            raise Held(UNAVAILABLE) from error
        merged = {q["subject"] for q in state["queue"] if q["stage"] == "merged"}
        require(not any(item["stage"] not in ("settled", "merged") and item["subject"] not in merged
                        and (item["lane"] == slot or item["subject"] in op["subjects"])
                        for item in [*state.get("planned", []), *state["queue"]]),
                "The session still has open work. Keep its slot until the lead confirms completion.")
        return op, session

    with locked(delivery) as data:
        op, original = idle(data)
        if original is None:
            return op["ended"]
    try:
        proof = inspect(dict(delivery=delivery, operation=operation, session=original["session"]))
    except Exception as error:
        raise Held(UNCERTAIN) from error
    with locked(delivery) as data:
        op, session = idle(data)
        if session is None:
            return op["ended"]
        require(session == original, UNCERTAIN)
        require(isinstance(proof, dict) and proof.get("operation") == operation
                and proof.get("session") == session["session"] and proof.get("status") == "ended"
                and isinstance(proof.get("evidence"), str) and proof["evidence"].strip(), UNCERTAIN)
        # A stop closes this session's launch and every acknowledged message.
        # A lane may already have hosted other sessions. Preserve their evidence.
        ended = dict(status="ended", evidence=model.digest(proof["evidence"]), at=int(time.time()))
        closed = set()
        for attempt, other in data["operations"].items():
            if (other["slot"] == op["slot"] and other["status"] == "received" and "ended" not in other
                    and other["receipt"]["session"] == session["session"]):
                other["ended"] = dict(ended, operation=attempt)
                closed.add(attempt)
        del data["sessions"][op["slot"]]
        for key, row in data["requests"].items():
            if row.get("operation") in closed:
                row["status"] = "ended"
            if data.get("issued", {}).get(key, {}).get("operation") in closed:
                del data["issued"][key]
        save(data)
        return op["ended"]


def assigned(data, context, key, *, waiting=False):
    """A plan or a queued instruction alone never authorizes a host call."""
    name = "waiting:" + key if waiting else key
    row = data["requests"].get(name)
    require(row, CONSENT)
    if row["status"] == "ended":
        raise Held("The prior session ended. Ask the lead to issue a new assignment with lead-assign.")
    require(row["status"] == ("requested" if waiting else "assigned")
            and row["consent"] in ("delegated", row["revision"]),
            CONSENT if waiting else consent_step(data, key, row["identity"]["lane"]))
    identity = row["identity"]
    lane = identity["lane"]
    require(identity["source"] == context["source"]["identity"],
            "The assignment scope changed. Ask the lead to issue its current revision with lead-assign.")
    state = context["state"]
    require(lane in state["laneOwnership"] and any(item["id"] == lane for item in state["lanes"]))
    if waiting:
        require(not any(item["lane"] == lane and item["stage"] != "settled" for item in state["planned"]),
                "This lane has work. Dispatch its approved assignment.")
    else:
        import decisions
        import rehearse
        for path in identity["grants"]:
            require(rehearse.flow.owners_of(state["laneOwnership"], path) == [lane]
                    and not any(fnmatch.fnmatchcase(region["path"], path) for region in state.get("laneRegions", [])),
                    "An assignment grant changed. Restore the approved ownership or request a new assignment.")
        require(key not in decisions.state.pending_assignments({"journal": context["journal"]}),
                "The next assignment is queued. Wait for the supervisor to release it.")
        require(any(item["subject"] == key and item["lane"] == lane and item["stage"] != "settled"
                    for item in state["planned"]))
        latest = next((event for event in reversed(context["journal"])
                       if event.get("subject") == key and event["kind"] == "lane.assigned"), None)
        require(row["seeded"] and (not latest or latest["data"].get("seeded") and latest["lane"] == lane)
                or not row["seeded"] and latest and row["event"] == model.digest(latest) and latest["lane"] == lane)
    return row, assess(data, context, identity["key"])


def dispatch_lane(delivery, lane, subjects, live, receiver=None, *, waiting=False):
    """Trusted host bridge for a new lane, an idle launch or a message to its existing session."""
    require(callable(receiver), DRIVER)
    with locked(delivery) as data:
        require(data, UNAVAILABLE)
        context, pin = verified(data), data["pin"]
        require(isinstance(subjects, list) and len(subjects) == len(set(subjects))
                and waiting is (not subjects) and live["role"] == "executor")
        import controls
        for key in subjects or [lane]:
            controls.admission(data, key, starting=True)
        work = [assigned(data, context, key, waiting=waiting) for key in subjects or [lane]]
        require(all(row["identity"]["lane"] == lane for row, _ in work))
        operation = model.digest([pin["work"], lane, [row["revision"] for row, _ in work]])
        for row, facts in work:
            if row.get("retryOf"):
                require(len(work) == 1 and row["retryOf"] == operation and row.get("retryConsent") == row["revision"],
                        "The operator must approve one retry of this assignment in the original session.")
                key = row["identity"]["key"]
                intent = dict(version=1, delivery=context["source"]["delivery"], outcome=pin["rows"][key]["title"],
                              **pin["edit"])
                result = strategy.resolve(intent, facts, context["policy"], context["strategy"],
                                          context["source"]["policyCommit"])
                require("retry" in result["permissions"], "The operator must restore retry permission.")
                operation = model.digest([operation, "retry"])
        old = data["operations"].get(operation)
        if old:
            require(old["status"] == "received", UNCERTAIN)
            return old["receipt"]
        session = data["sessions"].get(lane)
        require(all(not row.get("operation") and consented(data, row)
                    for row, _ in work), "Use the original assignment and confirmed session.")
        require(not waiting or not session, "A session already exists. Dispatch only its next approved assignment.")
        if not session and not waiting:
            planned = {item["subject"] for item in context["state"]["planned"]
                       if item["lane"] == lane and item["stage"] != "settled"}
            require(set(subjects) == planned,
                    "Include every outstanding assignment on this lane before starting a new session.")
        keys = [row["identity"]["key"] for row, _ in work]
        launch, binding = approved_launch(pin, keys, live, session)
        args = SimpleNamespace(work=pin["work"], digest=pin["policyDigest"], lane_launch=not session,
                               owner_replan=None, reason=None)
        tasks = [dict(facts["task"], subject=key) for key, (_, facts) in zip(subjects, work)]
        decision = model.assignment(args, dict(tasks=tasks, live=launch, waiting=waiting), scope=pin["revision"])
        require(decision["status"] == "selected" and decision["selected"]["bindingDigest"] == binding)
        assignments = [dict(subject=key, title=pin["rows"][key]["title"], revision=row["revision"],
                            grants=row["identity"]["grants"], note=row["identity"]["note"], base=row["identity"]["base"])
                       for key, (row, _) in zip(subjects, work)]
        with committing(data, context):
            for key in subjects:
                owning_checkout(pin, key)
                data.get("controls", {}).get(key, {}).pop("successor", None)
            for row, _ in work:
                row["operation"] = operation
                if not waiting:
                    # A later assignment draft is not evidence that the running session ended.
                    data.setdefault("issued", {})[row["identity"]["key"]] = row.copy()
            envelope = reserve(data, lane, subjects, operation, decision, receiver=receiver, lane=lane, work=pin["work"],
                               assignments=assignments, waiting=waiting)
    return deliver(envelope, receiver)


def executor(data, context, key):
    """Match the operation recorded against this exact revision, even on a reused lane."""
    row, facts = assigned(data, context, key)
    lane = row["identity"]["lane"]
    op = data["operations"].get(row.get("operation"))
    session = data["sessions"].get(lane)
    require(op and op["status"] == "received" and op["revisions"].get(key) == row["revision"] and op["slot"] == lane
            and session and op["receipt"]["session"] == session["session"], RECEIPT)
    return row, session, facts


def starting(c, key, lane, base):
    with locked(c.delivery) as data:
        if not data:
            return
        require(str(c.state.resolve()) == data["pin"]["directory"] and model.digest(c.raw) == data["pin"]["setup"]
                and base == data["pin"]["branch"])
        require(c.remote == data["pin"]["remote"])
        context = verified(data)
        row, _, _ = executor(data, context, key)
        require(row["identity"]["lane"] == lane)
        head = context["source"]["head"]
        path = c.lane_checkout(key)
        existing = path.exists()
        if not existing:
            model.git("-C", str(c.main), "fetch", "-q", "--no-tags", c.remote, "refs/heads/" + base)
            require(model.git("-C", str(c.main), "rev-parse", "FETCH_HEAD").decode().strip() == head,
                    "The fetched base changed. Reconcile the delivery before starting the checkout.")
        with committing(data, context):
            require(existing == path.exists(), "The lane checkout changed during start. Check it with the lead.")
            if existing:
                git = checkout_git(data["pin"], path)
                require(git("branch", "--show-current") == c.branch(key)
                        and git("merge-base", head, "HEAD") == head,
                        "Restore the assigned lane branch with the approved base before repeating lane-start.")
            return head


def owning_checkout(pin, story, checkout=None):
    """Only an executor about to start may lack a checkout. Existing paths must belong to this delivery."""
    import rehearse
    own, _, _ = rehearse.settings(pin["source"]["head"])
    lane = Path(pin["repository"]).parent / rehearse.flow.expand(
        own.get("laneCheckout", ".orchestration/lanes/{key}"), key=story)
    reason = "Use the current owning story checkout and branch."
    if checkout is None:
        if not present(lane):
            return
    else:
        require(Path(checkout) == lane, reason)
    git = checkout_git(pin, lane)
    require(git("branch", "--show-current") == own.get("branchPattern", "feature/{key}").format(key=story), reason)
    return lane


def review_policy(delivery, stage, subject):
    """A new review pins the approved policy. A later round keeps the original work identity."""
    with locked(delivery) as data:
        if not data:
            return None, None
        context = verified(data, lead=False, integration=stage == "integration")
        pin = data["pin"]
        keys = [subject] if stage == "story" else list(pin["rows"])
        require(stage == "story" or stage == "integration" and subject == delivery)
        if stage == "story":
            owning_checkout(pin, subject, Path.cwd())
        else:
            require(Path.cwd() == Path(pin["root"]), UNAVAILABLE)
        scope = review_scope(data, context, stage, keys)
        return dict(delivery=delivery, revision=pin["revision"], checkout=str(Path.cwd()), source=context["source"],
                    assignments=scope), context["spec"]


def review_scope(data, context, stage, keys):
    scope = {}
    for key in keys:
        if stage == "story":
            row, _, _ = executor(data, context, key)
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
    approval = state["approval"]

    def check_owner(pin):
        if state["stage"] == "story":
            owning_checkout(pin, state["subject"], approval["checkout"])
        else:
            require(approval["checkout"] == pin["root"])
        check_candidate(approval["checkout"], state["identity"]["candidate"], state["identity"]["tree"])

    with locked(approval["delivery"]) as data:
        require(data and data["pin"]["revision"] == approval["revision"])
        context = verified(data, integration=state["stage"] == "integration")
        require(context["source"] == approval["source"])
        keys = list(approval["assignments"])
        import controls
        if not resume:
            for key in keys:
                controls.admission(data, key, starting=True)
        require(review_scope(data, context, state["stage"], keys) == approval["assignments"]
                and model.digest(context["spec"]) == state["policyDigest"])
        check_owner(data["pin"])
        slots = {name: "review:" + model.digest([state["work"], name]) for name in state["identity"]["lenses"]}
        slot = slots[lens]
        session = data["sessions"].get(slot)
        require(bool(session) == resume, "Resume the same reviewer or return to the lead for a replan.")
        active = state["active"].get(lens)
        fenced = False
        if data["pin"].get("budget") and replace and active and active["status"] == "pending":
            prior = data["operations"].get(replace)
            if prior and prior["status"] == "absent" and prior["slot"] == slot and prior["ended"]["evidence"]:
                # Only explicit replacement after an independent host fence
                # retires a pending attempt. Never reuse its result identity.
                require(not os.path.lexists(model_review.review_file(state, dict(attempt=replace))), UNCERTAIN)
                if active["attempt"] == replace:
                    active["status"] = "absent"
                    fenced = True
                elif active.get("previous") == replace:
                    # The replacement was staged but its own reservation
                    # failed. prepare_attempt rechecks the original decision.
                    fenced = True
        require(not replace or session and session["operation"] == replace or fenced, "Name the current review attempt.")
        available(data, slot, group=slots.values())
        recover = bool(active and active["status"] == "pending")
        if recover:
            # Both writers are locked. Only absence of this exact reservation proves no call was possible.
            require(active["attempt"] not in data["operations"], UNCERTAIN)
        attempt = model_review.prepare_attempt(
            state, lens, short, live, replace, resume, recover=recover,
            authorized=lambda launch: approved_launch(data["pin"], keys, launch, session))
        operation = attempt["attempt"]
        with committing(data, context, integration=state["stage"] == "integration"):
            check_owner(data["pin"])
            model_review.policy.resume(state["work"], state["policyDigest"])
            active = model_review.attempt(state, lens, operation)
            require(not os.path.lexists(model_review.review_file(state, active)),
                    "Review evidence already exists at the planned result path. Reconcile it before dispatch.")
            brief = model_review.brief_file(state, active)
            require(model_review.sha(model_review.read_bytes(brief)) == active["briefDigest"],
                    "Restore the exact instructions prepared for this review attempt.")
            if not recover:
                model_review.write(state)
            return reserve(data, slot, keys, operation, attempt, receiver=receiver, group=slots.values(), work=state["work"], attempt=operation,
                           lens=lens, prompt=attempt["prompt"], result=attempt["result"])


def dispatch_review(meta, preparation, lens, live, receiver=None, *, resume=False, replace=None):
    """Use the original prepared lens, candidate and result destination in the trusted driver."""
    import model_review
    require(callable(receiver), DRIVER)
    try:
        with model_review.lock():
            path = Path(meta)
            value = model.read_json(path, "preparation")
            marker = value["selection"]
            state = model_review.current(value, marker["stage"], marker["subject"])
            require(state and state.get("approval") and state["consumed"] is None
                    and marker["preparation"] == preparation and lens in value["lenses"]
                    and path.resolve() == Path(state["folder"]) / f"round-{value['round']}.meta.json")
            envelope = review_request(state, lens, state["shorts"][lens], live, replace, resume, receiver)
        return dict(deliver(envelope, receiver), attempt=envelope["operation"], result=envelope["result"])
    except Held:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise Held("Check the current review preparation and its pending attempts in the original checkout.") from error


def dispatch_advice(delivery, story, obligation, data, receiver=None):
    """Only the current executor may ask a permitted, stronger read-only specialist."""
    import model_review
    try:
        with model_review.lock(), locked(delivery) as ledger, contextlib.ExitStack() as guard:
            require(ledger, UNAVAILABLE)
            context, pin = verified(ledger, lead=False), ledger["pin"]
            row, session, _ = executor(ledger, context, story)
            lane = owning_checkout(pin, story, Path.cwd())
            candidate = model.git("rev-parse", "HEAD").decode().strip()
            tree = model.git("rev-parse", "HEAD^{tree}").decode().strip()
            check_candidate(str(lane), candidate, tree)
            slot = "advice:" + model.digest([story, obligation])
            completed = False
            if data.get("event") == "return":
                attempt = data.get("attempt")
                operation = ledger["operations"].get(attempt, {})
                require(operation.get("status") == "received", UNCERTAIN)
                if pin.get("budget"):
                    # Never close the consultation on an orphaned receipt.
                    # After a lost reply only the identical completion may replay.
                    specialist = ledger["sessions"].get(slot)
                    require(operation["slot"] == slot and operation["receipt"]["operation"] == attempt, UNCERTAIN)
                    completed = "ended" in operation
                    if completed:
                        require(not specialist and operation["ended"]["operation"] == attempt
                                and operation["ended"]["evidence"] == model.digest(data), UNCERTAIN)
                    else:
                        require(specialist and specialist["operation"] == attempt
                                and specialist["session"] == operation["receipt"]["session"]
                                and specialist["binding"] == operation["binding"]
                                and specialist["expected"] == operation["expected"], UNCERTAIN)

            if data.get("event") in ("design", "conflict", "repair-failed"):
                require(callable(receiver), DRIVER)
                require(data["owner"].get("inherited") == session["expected"]
                        and not data["owner"]["modelControl"], "Confirm the assigned owner's current pairing.")
                owner = model.resolve(context["spec"], dict(data["owner"], role="executor"))
                require(owner["status"] == "selected" and owner["selected"]["bindingDigest"] == session["binding"])
                live, binding = approved_launch(pin, [story], dict(data["live"], role="specialist"))
                specialist = model.resolve(context["spec"], live)
                require("write" not in live["capabilities"] and specialist["status"] == "selected"
                        and specialist["selected"]["bindingDigest"] == binding,
                        "The approved read-only specialist is unavailable. Verify current host capabilities.")

            def authorize(decision):
                require(decision is not None and decision["selected"]["bindingDigest"] == binding,
                        "No permitted stronger specialist is available. Ask the lead for help.")
                import controls
                controls.admission(ledger, story, starting=True)
                available(ledger, slot)
                guard.enter_context(committing(ledger, context, lead=False))
                owning_checkout(pin, story, lane)
                check_candidate(str(lane), candidate, tree)

            outcome = model_review.consultation(context["spec"], pin["work"], delivery, story, obligation,
                                                candidate, tree, data, assignment=row["revision"], authorize=authorize,
                                                operations=ledger["operations"] if pin.get("budget") else None)
            if outcome["status"] != "launch":
                if outcome["status"] == "advice":
                    if completed:
                        return outcome
                    if pin.get("budget"):
                        operation["ended"] = dict(
                            status="ended", operation=attempt, at=int(time.time()), evidence=model.digest(data))
                    ledger["sessions"].pop(slot, None)
                    request = ledger.get("controls", {}).get(story, {}).get("advice")
                    if request and ledger["history"][request].get("attempt") == data["attempt"]:
                        ledger["history"][request].update(status="Advice received", settledAt=int(time.time()*1000))
                        del ledger["controls"][story]["advice"]
                    save(ledger)
                return outcome
            operation = outcome["attempt"]
            request = ledger.get("controls", {}).get(story, {}).get("advice")
            if request:
                ledger["history"][request].update(attempt=operation, status="Waiting for evidence")
            envelope = reserve(ledger, slot, [story], operation, outcome["dispatch"], receiver=receiver, work=pin["work"],
                               attempt=operation, prompt=outcome["prompt"], obligation=obligation, readOnly=True)
        return dict(deliver(envelope, receiver), attempt=operation, authority="owner")
    except Held:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise Held("Check the original advice request, its candidate and the permission for this specialist.") from error


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["consent", "scope"])
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--integration", action="store_true")
    parser.add_argument("--lane")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--subject")
    which.add_argument("--waiting", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "scope":
            if args.lane or args.waiting or args.subject:
                parser.error("scope takes the delivery and optionally --integration")
            with locked(args.delivery) as data:
                require(data, UNAVAILABLE)
                print(json.dumps(verified(data, scope_only=True, integration=args.integration), indent=2))
                return 0
        if args.integration or not args.lane or not (args.subject or args.waiting):
            parser.error("consent takes a lane and --subject or --waiting")
        number = consent(args.delivery, args.lane, args.subject, waiting=args.waiting)
        print("Consent recorded for revision", number)
        return 0
    except Held as error:
        print(error)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
