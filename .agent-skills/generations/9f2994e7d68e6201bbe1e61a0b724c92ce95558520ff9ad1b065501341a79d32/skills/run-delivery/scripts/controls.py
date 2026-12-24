"""Private controls for one approved delivery. No host commands come from the page."""
import argparse
import copy
import contextlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import admission as writer
import decisions

digest = writer.model.digest
require = writer.require
RECOVERY = ("cancel", "restart", "reassign")
ACTIONS = {
    "pause": ("Pause new starts", "New starts wait. Work already running continues."),
    "resume": ("Resume new starts", "New work can start after the remaining checks pass."),
    "limit": ("Set the session limit", "Existing sessions continue. New work waits for room including review slots."),
    "hold": ("Hold integration", "Checks and reviews continue. No new merge can start."),
    "release": ("Release the integration hold", "Current checks and separate approvals still apply."),
    "thorough": ("Require thorough review", "Integration also needs an independent assessment."),
    "critical": ("Require critical review", "Integration needs independent and adversarial assessments and human review."),
    "retry": ("Allow one retry", "The lead can send this assignment once more after the host proved no effect."),
    "advice": ("Request specialist advice", "Ask the executor for read-only advice. It cannot replace review."),
    "cancel": ("Request cancellation", "Hold new work. The host must confirm the stop and the lead must reconcile ownership."),
    "restart": ("Request a restart", "Keep the approved model and review. Wait for a confirmed stop and reconciliation."),
    "reassign": ("Request reassignment", "Keep the current claim until a confirmed stop and reconciliation. Confirm the next lane separately."),
    "show": ("Review work", "No change requested."),
}


def admission(data, key, *, starting=False):
    for scope in ("*", key):
        state = data.get("controls", {}).get(scope, {})
        require(not state.get("recovery"),
                "Stop requested. The lead must reconcile the prior claim before assigning a successor.")
        require(not state.get("cancelled"), "Cancelled. Make a new plan before starting this work again.")
        if starting:
            require(not state.get("paused"), writer.PAUSED)


def stop_scope(data, context, key):
    row = data.get("issued", {}).get(key, data["requests"].get(key, {}))
    operation = row.get("operation")
    op = data["operations"].get(operation)
    require(op and op["status"] in ("pending", "received") and "ended" not in op,
            "Choose an issued assignment.")
    lane = op["slot"]
    session = data["sessions"].get(lane)
    attempts = {k: v for k, v in data["operations"].items() if v["slot"] == lane and "ended" not in v}
    require(op["revisions"] == {key: row["revision"]} and op["subjects"] == [key]
            and all(r["subjects"] in ([], [key]) and (k == operation or r["status"] == "received"
                    and session and r["receipt"]["session"] == session["session"]) for k, r in attempts.items())
            and (op["status"] == "pending" or session and session["operation"] == operation)
            and not any(item["subject"] == key for item in context["state"]["queue"]),
            "The lead must resolve shared sessions and queued work before requesting a stop.")
    return dict(delivery=data["pin"]["delivery"], subject=key, revision=row["revision"], operation=operation,
                attempts=sorted(attempts), session=session and session["session"], lane=lane,
                ownership=digest([context["state"]["laneOwnership"], context["state"].get("laneRegions")]))


def assurance_request(pin, context, key, level):
    choice = pin["rows"][key]["choices"]
    request = dict(version=1, delivery=context["source"]["delivery"], outcome=pin["rows"][key]["title"], **pin["edit"])
    if level != choice["assurance"]["value"]:
        request.pop("useRepositorySettings", None)
        request["preferences"] = dict(request.get("preferences", {}), assurance=level,
                                      autonomy=choice["autonomy"]["value"], intelligence=choice["intelligence"]["value"])
    return request


class Control:
    """A pairing can issue only the action, subject and value selected in the terminal."""

    def __init__(self, delivery, action, subject=None, slots=None):
        self.delivery, self.action, self.subject, self.slots = delivery, action, subject, slots
        self.scope = subject or "*"
        self.original = None
        self.integration = None
        self.terminal = decisions.terminal_identity()

    def context(self, data):
        if self.integration is None:
            try:
                current = writer.verified(data)
            except writer.Held:
                if not data["pin"]["integration"] or self.action not in ("show", "hold", "release", "critical", "thorough"):
                    raise
                current = writer.verified(data, integration=True)
                self.integration = True
            else:
                self.integration = False
            return current
        return writer.verified(data, integration=self.integration)

    def describe(self, data, context):
        pin, key, action = data["pin"], self.subject, self.action
        require(key is None or key in pin["rows"], "Choose an approved story.")
        require(action not in (*RECOVERY, "advice", "retry") or key, "Choose a story with --subject.")
        require((action == "limit") == (self.slots is not None))
        if action == "limit":
            require(not key and 1 <= self.slots <= pin["limit"], "Keep the limit within the approved delivery capacity.")
        state = data.get("controls", {}).get(self.scope, {})
        request = data["requests"].get(key, {})
        receipt = data.get("history", {}).get(self.original)
        if action == "retry" and not receipt:
            require(request.get("retryOf") and not request.get("retryConsent") and not request.get("operation"),
                    "The host must prove this assignment failed without an effect before another attempt.")
        if action in ("resume", "pause", "restart", "reassign", "cancel", "advice", "retry") and not receipt:
            admission(data, key)
        if action in ("retry", "advice") and not receipt:
            admission(data, key, starting=True)
            writer.assigned(data, context, key)
        if action == "advice" and not receipt:
            require("specialist" in pin["rows"][key]["roles"] and request.get("operation"),
                    "No approved specialist or active executor. Ask the lead to review the plan.")
        if action in RECOVERY and not receipt:
            stop_scope(data, context, key)
            require(not state.get("recovery"), "A stop is already pending. Ask the lead to reconcile the original request.")
        if action in ("thorough", "critical") and not receipt:
            for subject in [key] if key else pin["rows"]:
                facts = writer.assess(data, context, subject)
                proposal = writer.strategy.resolve(assurance_request(pin, context, subject, action), facts,
                                                   context["policy"], context["strategy"], context["source"]["policyCommit"])
                roles = [r for r in ("reviewer", "adversarial", "human") if "capacity:" + r in proposal.get("issues", [])]
                require(not roles, "Missing review capacity for " + ", ".join(roles) + ". Keep the current level.")
                require(proposal.get("status") == "eligible", "Review the proposed assurance with the lead.")
        title = pin["rows"][key]["title"] if key else context["state"]["meta"]["headline"]
        label, effect = ACTIONS[action]
        if self.slots:
            label += f" to {self.slots}"
        if key:
            lane = request.get("identity", {}).get("lane") or pin["rows"][key]["lane"]
            title = f"{title} · {lane}"
        source = dict(delivery=self.delivery, subject=key, action=action, slots=self.slots)
        revision = digest([source, data, context])
        if receipt:
            revision = self.original
        elif action == "show":
            receipt = next((r for r in reversed(data.get("history", {}).values()) if r["scope"] == self.scope), None)
        continues, waits, unaffected = [], [], []
        for item in context["state"]["planned"]:
            if item["stage"] == "settled":
                continue
            name = item["subject"]
            row = data["requests"].get(name, {})
            active = data["operations"].get(row.get("operation"), {}).get("status")
            line = pin["rows"][name]["title"] + " · " + (item.get("lane") or "Unassigned")
            if name == key:
                continue
            if active == "received":
                continues.append(line)
            elif active == "pending":
                waits.append(line + " · Host reply unknown")
            elif key and name != key and not any(data.get("controls", {}).get(k, {}).get("paused")
                                                  for k in ("*", name)):
                unaffected.append(line)
            elif name != key or not key:
                waits.append(line + " · " + item["stage"])
        if action == "pause" and key:
            effect = "Only new starts for this task wait. Work already running continues."
        current = ("Starts paused" if state.get("paused") or data.get("controls", {}).get("*", {}).get("paused")
                   else "Starts subject to checks")
        if data["operations"].get(request.get("operation"), {}).get("status") == "pending":
            current = "Host reply unknown · Ask the lead to verify the original request"
        if request.get("retryOf") and not request.get("retryConsent"):
            current = "No effect confirmed · Ask the operator to allow one retry"
        if state.get("successor") and request.get("status") == "ended":
            current = "Stop confirmed · Ask the lead to issue the next assignment"
        if state.get("recovery"):
            current = "Stop requested · Waiting for the host and the lead"
        elif state.get("cancelled"):
            current = "Cancelled · No new starts"
        if state.get("hold") or data.get("controls", {}).get("*", {}).get("hold"):
            current += " · Integration held"
        if state.get("assurance"):
            current += " · " + state["assurance"].capitalize() + " review"
        current += f" · Delivery limit {data.get('limit', pin['limit'])}"
        return dict(source=source, sourceRevision=revision, revision=revision, number=1,
                    text=label + "?", title=title, subject=key, headline=context["state"]["meta"]["headline"],
                    continues=continues, unaffected=unaffected, waiting=waits, effect=effect, current=current, control=True,
                    restricted=False, unavailable=None, receipt=receipt, status="recorded" if receipt or action == "show" else "open",
                    options=[dict(id=action, label=label)])

    def read(self, number=1):
        with writer.locked(self.delivery) as data:
            require(data and self.terminal and decisions.terminal_identity() == self.terminal, writer.UNAVAILABLE)
            view = self.describe(data, self.context(data))
            if self.original is None:
                self.original = view["revision"]
            return view

    def committing(self, data, context):
        return writer.committing(data, context, integration=self.integration)

    def answer(self, number, revision, via, choice, *, authorize=contextlib.nullcontext):
        try:
            with writer.locked(self.delivery) as data:
                require(self.terminal and decisions.terminal_identity() == self.terminal, decisions.RESTRICTED)
                require(data and choice == self.action != "show" and revision == self.original)
                context = self.context(data)
                view = self.describe(data, context)
                if view["receipt"]:
                    return view["receipt"]
                require(view["revision"] == revision)
                with self.committing(data, context), authorize():
                    row = data.setdefault("controls", {}).setdefault(self.scope, {})
                    action = self.action
                    status = "Confirmed"
                    if action in ("pause", "resume"):
                        row["paused"] = action == "pause"
                    elif action in ("hold", "release"):
                        row["hold"] = action == "hold"
                    elif action == "limit":
                        data["limit"] = self.slots
                    elif action in ("thorough", "critical"):
                        require(row.get("assurance") != "critical", "Critical review already applies.")
                        row["assurance"] = action
                    elif action in RECOVERY:
                        require(not row.get("recovery"), writer.UNCERTAIN)
                        row["recovery"] = revision
                        status = "Waiting for evidence"
                    elif action == "retry":
                        assignment = data["requests"][self.subject]
                        assignment["retryConsent"] = assignment["revision"]
                    elif action == "advice":
                        require(not row.get("advice"), "Advice already requested. Check with the executor.")
                        row["advice"] = revision
                        status = "Requested"
                    else:
                        raise writer.Held(writer.STALE)
                    receipt = dict(scope=self.scope, choice=choice, label=view["options"][0]["label"], status=status,
                                   revision=revision, by=decisions.account(), via=via, effectAt=int(time.time()*1000),
                                   before=view["current"], reason=view["effect"])
                    data.setdefault("history", {})[revision] = receipt
                    writer.save(data)
                    return receipt
        except writer.Held as error:
            if via == "dashboard":
                raise decisions.Refused(decisions.STALE) from error
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--subject")
    parser.add_argument("--slots", type=int)
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    try:
        require(decisions.terminal_identity(), decisions.RESTRICTED)
        control = Control(args.delivery, args.action, args.subject, args.slots)
        view = control.read()
        def safe(value):
            return writer.label(value).replace(r"\u00b7", "·")
        print(safe(view["title"]), view["current"])
        if args.action != "show":
            print(view["text"], view["effect"])
        elif view["receipt"]:
            print(view["receipt"]["reason"])
        for name in view["unaffected"]:
            print("Unaffected ·", safe(name))
        for name in view["continues"]:
            print("In progress ·", safe(name))
        for name in view["waiting"]:
            print("Outstanding ·", safe(name))
        if args.serve:
            return decisions.serve(control, 1)
        receipt = view["receipt"]
        if args.action != "show":
            writer.confirm("No host command will run. Existing reviews and claims stay in place.")
            receipt = control.answer(1, view["revision"], "session", args.action)
        if receipt:
            print(receipt["status"], receipt["label"], receipt["by"], time.ctime(receipt["effectAt"]/1000))
        return 0
    except writer.Held as error:
        print(error, file=sys.stderr)
        return 1


def reconcile(delivery, subject, inspect):
    """Only independent host and ownership observations can settle an issued stop."""
    require(callable(inspect), writer.DRIVER)
    with writer.locked(delivery) as data:
        require(data, writer.UNAVAILABLE)
        context = writer.verified(data)
        request = data["controls"][subject]["recovery"]
        identity = dict(stop_scope(data, context, subject), request=request)
        lane = identity["lane"]
        previous = digest([data, context])
    try:
        proof = inspect(copy.deepcopy(identity))
    except Exception as error:
        raise writer.Held(writer.UNCERTAIN) from error
    with writer.locked(delivery) as data:
        context = writer.verified(data)
        require(digest([data, context]) == previous)
        control = data["controls"][subject]
        receipt = data["history"][request]
        require(isinstance(proof, dict) and proof.get("identity") == identity and proof.get("acknowledged") is True
                and all(proof.get(k) is True for k in ("work", "files", "effects", "ownership", "claimCleared"))
                and writer.strategy.reference(proof.get("evidence")), writer.UNCERTAIN)
        require(identity == dict(stop_scope(data, context, subject), request=request))
        with writer.committing(data, context):
            ended = dict(status="ended", evidence=digest(proof), at=int(time.time()))
            for attempt in identity["attempts"]:
                data["operations"][attempt].update(status="ended", ended=dict(ended, operation=attempt))
            data.get("issued", {}).pop(subject, None)
            data["sessions"].pop(lane, None)
            row = data["requests"][subject]
            row["status"] = "ended"
            row.pop("retryOf", None)
            row.pop("retryConsent", None)
            del control["recovery"]
            control["cancelled"] = receipt["choice"] == "cancel"
            control["successor"] = receipt["choice"]
            control["priorLane"] = lane
            receipt.update(status="Stop confirmed", settledAt=ended["at"]*1000, evidence=ended["evidence"])
            writer.save(data)
            return receipt


def settle_dispatch(delivery, operation, inspect):
    """A trusted status reader must fence a failed operation before a single new attempt is possible."""
    require(callable(inspect), writer.DRIVER)
    with writer.locked(delivery) as data:
        require(data, writer.UNAVAILABLE)
        op = data["operations"][operation]
        if op["status"] == "received":
            return op["receipt"]
        stopped = data["pin"].get("budget") and op["status"] == "ended"
        if stopped and "receipt" in op:
            return op["receipt"]
        require(stopped or op["status"] == "pending", writer.UNCERTAIN)
        single = len(op["revisions"]) == 1
        require(single or data["pin"].get("budget"), writer.UNCERTAIN)
        key = next(iter(op["revisions"])) if single else None
        query = dict(delivery=delivery, operation=operation, envelope=op["envelope"], subject=key,
                     revision=op["revisions"].get(key), session=data["sessions"].get(op["slot"], {}).get("session"))
    try:
        proof = inspect(query.copy())
    except Exception as error:
        raise writer.Held(writer.UNCERTAIN) from error
    require(isinstance(proof, dict) and proof.get("identity") == query
            and writer.strategy.reference(proof.get("evidence")), writer.UNCERTAIN)
    if stopped:
        # A stop frees the slot, but it does not establish whether a start
        # happened. Never restore a stopped session while settling its cost.
        with writer.locked(delivery) as data:
            op = data["operations"][operation]
            require(op["status"] == "ended" and "receipt" not in op
                    and op["envelope"] == query["envelope"], writer.UNCERTAIN)
            if proof.get("status") == "received":
                require(proof.get("operation") == operation and digest(proof.get("request")) == op["envelope"]
                        and isinstance(proof.get("session"), str) and proof["session"].strip(), writer.UNCERTAIN)
                op["receipt"] = dict(status="received", operation=operation, session=proof["session"])
            else:
                require(proof.get("status") == "temporary" and proof.get("fenced") is True
                        and proof.get("noEffect") is True, writer.UNCERTAIN)
                op.update(status="absent")
            op["settlement"] = digest(proof)
            writer.save(data)
            return op.get("receipt", dict(status="absent", operation=operation))
    if proof.get("status") == "received":
        envelope = proof.get("request")
        require(isinstance(envelope, dict) and digest(envelope) == query["envelope"], writer.UNCERTAIN)
        return writer.acknowledge(envelope, proof)
    require(proof.get("status") == "temporary" and proof.get("fenced") is True
            and proof.get("noEffect") is True, writer.UNCERTAIN)
    with writer.locked(delivery) as data:
        op = data["operations"][operation]
        require(op["status"] == "pending" and op["envelope"] == query["envelope"], writer.UNCERTAIN)
        if data["pin"].get("budget") and (not single or data["requests"][key].get("retryOf")):
            # A fence frees capacity only. It grants no new attempt or assignment.
            op.update(status="absent", ended=dict(at=int(time.time()), evidence=digest(proof)))
            writer.save(data)
            return dict(status="absent", operation=operation)
        context = writer.verified(data)
        row, facts = writer.assigned(data, context, key)
        op = data["operations"][operation]
        require(op["status"] == "pending" and row.get("operation") == operation
                and row["revision"] == query["revision"] and not row.get("retryOf"), writer.UNCERTAIN)
        with writer.committing(data, context):
            op.update(status="absent", ended=dict(at=int(time.time()), evidence=digest(proof)))
            # Fenced absence retires the proposed message, never the acknowledged
            # assignment that was running when it was sent. Keep retry consent
            # on the failed revision and bind any stop to the receiver's actual one.
            issued = data.setdefault("issued", {})
            issued.pop(key, None)
            session = data["sessions"].get(op["slot"])
            if session:
                prior = data["operations"][session["operation"]]
                require(prior["slot"] == op["slot"] and prior["status"] == "received"
                        and prior["receipt"]["session"] == session["session"] == query["session"]
                        and "ended" not in prior, writer.UNCERTAIN)
                if key in prior["revisions"]:
                    issued[key] = dict(operation=session["operation"], revision=prior["revisions"][key],
                                       identity=dict(key=key, lane=prior["slot"]))
            del row["operation"]
            row["retryOf"] = operation
            if data["pin"]["rows"][key]["choices"]["autonomy"]["value"] == "autonomous":
                row["retryConsent"] = row["revision"]
            writer.save(data)
            return dict(status="absent", operation=operation)


def clear_for_merge(journal, subjects, directory):
    """The hardening writer owns both the wait reduction and the file/journal consistency verdict."""
    held = getattr(decisions.state, "merge_held", None)
    consistent = getattr(decisions.state, "approvals_current", None)
    require(callable(held) and callable(consistent),
            "Approval checks unavailable. Ask the lead to verify current sign-offs before any manual merge.")
    waiting = held(journal)
    require(isinstance(waiting, set) and consistent(journal, directory) is True, "Verify approvals against the delivery file.")
    require(not waiting.intersection(subjects), "A merge decision is outstanding. Ask the named reviewer to clear it.")


CONDITIONAL = ("Automatic integration unavailable. The lead must verify permissions, current holds, checks and "
               "sign-offs for both revisions and use a forge that enforces both heads together.")
UNKNOWN = "The forge result is unknown. Reconcile the original operation before another attempt."


def obligations(data, context, key, scope, facts):
    """Compute obligations again for the exact pair. Neither a preview nor an assignment is merge consent."""
    pin = data["pin"]
    original = writer.assess(data, context, key)
    choice = pin["rows"][key]["choices"]
    states = [data.get("controls", {}).get(name, {}) for name in ("*", key)]
    require(not any(state.get("hold") for state in states), "Integration held. Ask the operator to release the hold.")
    level = max([choice["assurance"]["value"], *(s.get("assurance", "standard") for s in states)],
                key=writer.strategy.AXES["assurance"].index)
    require(facts.get("scope") == scope and facts.get("grant", {}).get("scope") == scope)
    # Only the scoped evidence and decisions may change. Never manufacture authority by moving a grant.
    def stable(row):
        return {**{k: v for k, v in row.items() if k not in ("scope", "grant", "evidence", "decisions")},
                "grant": {k: v for k, v in row["grant"].items() if k != "scope"}}
    require(stable(facts) == stable(original))
    request = assurance_request(pin, context, key, level)
    proposal = writer.strategy.resolve(request, facts, context["policy"], context["strategy"],
                                       context["source"]["policyCommit"])
    require(proposal.get("status") == "eligible", "The lead must verify current authority and capacity.")
    missing = set(proposal["decisions"]["integration"]["missing"]) - {"strategy"}
    require(proposal["status"] == "eligible" and not missing,
            "The lead needs current checks, independent evidence and applicable human decisions for both heads.")
    return proposal["revision"], proposal["evidenceDigest"]


def integrate(delivery, adapter, step, candidate, target, *, subject=None, branch=None, handed=None,
              directory=None, base=None, remote=None, resume_only=False):
    """Trusted driver only. A receiver prepares outside locks, then asks to commit its conditional transaction."""
    final = step == "promote"
    require(step in ("move", "ready", "merge", "promote"))
    require(getattr(adapter, "conditional_heads", None) is True and callable(getattr(adapter, "inspect", None))
            and callable(getattr(adapter, "apply", None)), CONDITIONAL)
    with writer.locked(delivery) as data:
        require(data, writer.UNAVAILABLE)
        pin = data["pin"]
        context = writer.verified(data, integration=final)
        keys = list(pin["rows"]) if final else [subject]
        if final:
            require(candidate == context["source"]["head"] and target == context["source"]["target"])
            branch, base, remote = pin["branch"], pin["integration"], pin["remote"]
        else:
            require(str(directory) == pin["directory"] and base == pin["branch"] and remote == pin["remote"]
                    and target == context["source"]["head"] and subject in pin["rows"] and branch and handed)
            require(any(item["subject"] == subject and item["stage"] == "merging" and item["head"] == handed
                        and item.get("syncedHead") == candidate for item in context["state"]["queue"]),
                    "Verify the exact checked queue candidate before merging.")
        clear_for_merge(context["journal"], keys, Path(pin["directory"]))
        scopes = {k: dict(delivery=context["source"]["delivery"], subject=k, candidate=candidate, target=target,
                          revision=context["source"]["version"]) for k in keys}
        request = dict(delivery=delivery, step=step, scopes=scopes, remote=remote, base=base, branch=branch,
                       candidate=candidate, target=target, handed=handed)
        prior = digest([data, context])
        operations = data.get("integrations", {})
        require(not any(r["status"] == "pending" and set(keys).intersection(r["request"]["scopes"])
                        for r in operations.values()), UNKNOWN)
        failed = [k for k, row in operations.items() if row["request"] == request and row["status"] == "absent"]
        require(len(failed) <= 1, "Stop and review the failed integration with the lead.")
        operation = digest([pin["work"], request, failed])
        previous = operations.get(operation)
        require(not previous or step in ("move", "ready") and previous["status"] == "applied"
                and previous["request"] == request, "This forge operation already ran. Check its receipt with the lead.")
        require(previous or not resume_only, "The checked branch moved without a confirmed receipt.")
    try:
        report = adapter.inspect(copy.deepcopy(request))
    except Exception as error:
        raise writer.Held(CONDITIONAL) from error
    require(isinstance(report, dict) and report.get("request") == request and report.get("checks") is True
            and report.get("review") is True and report.get("authority") is True, CONDITIONAL)
    require(isinstance(report.get("facts"), dict) and all(isinstance(report["facts"].get(k), dict) for k in keys), CONDITIONAL)
    evidence = {key: obligations(data, context, key, scopes[key], report["facts"][key]) for key in keys}
    if previous:
        # Never infer the step from a receipt alone. A fresh independent reading must still
        # see the exact refs and the requested step at the receiver.
        observed = report.get("applied")
        require(isinstance(observed, dict) and observed.get("operation") == operation
                and observed.get("candidate") == candidate and observed.get("target") == target
                and observed.get("step") == step and writer.strategy.reference(observed.get("evidence")),
                "Verify the original branch move or draft status at both current heads before continuing.")
    committed = False

    def authorize():
        nonlocal committed
        with writer.locked(delivery) as current:
            live = writer.verified(current, integration=final)
            require(not committed and digest([current, live]) == prior)
            with writer.committing(current, live, integration=final):
                clear_for_merge(live["journal"], keys, Path(pin["directory"]))
                require(report.get("expiresAt", 0) > time.time(), "Refresh the forge evidence and approvals.")
                if previous:
                    return operation
                current.setdefault("integrations", {})[operation] = dict(
                    request=request, evidence=evidence, status="pending", at=int(time.time()))
                writer.save(current)
                committed = True
                return operation

    if previous:
        return authorize()
    try:
        reply = adapter.apply(copy.deepcopy(request), digest(report), authorize)
    except writer.Held:
        raise
    except Exception as error:
        raise writer.Held(UNKNOWN if committed else CONDITIONAL) from error
    require(committed and isinstance(reply, dict) and reply.get("operation") == operation
            and reply.get("status") == "applied" and writer.strategy.reference(reply.get("evidence")), UNKNOWN)
    with writer.locked(delivery) as current:
        current["integrations"][operation].update(status="applied", receipt=digest(reply), at=int(time.time()))
        writer.save(current)
    return operation


def reconcile_forge(delivery, operation, inspect):
    """Confirm an exact effect or fenced absence without assuming the old target is still current."""
    require(callable(inspect), CONDITIONAL)
    with writer.locked(delivery) as data:
        require(data and Path.cwd() == Path(data["pin"]["root"]), writer.UNAVAILABLE)
        row = data["integrations"][operation]
        if row["status"] != "pending":
            return row["status"]
        query = dict(operation=operation, request=row["request"])
    try:
        proof = inspect(copy.deepcopy(query))
    except Exception as error:
        raise writer.Held(UNKNOWN) from error
    require(isinstance(proof, dict) and proof.get("identity") == query and writer.strategy.reference(proof.get("evidence"))
            and (proof.get("status") == "applied" or proof.get("status") == "absent" and proof.get("fenced") is True),
            UNKNOWN)
    with writer.locked(delivery) as data:
        current = data["integrations"][operation]
        require(current == row, UNKNOWN)
        current.update(status=proof["status"], receipt=digest(proof), at=int(time.time()))
        writer.save(data)
        return current["status"]


def promote(delivery, adapter):
    """Final target promotion has its own evidence. The integration journal records the result afterwards."""
    with writer.locked(delivery) as data:
        require(data, writer.UNAVAILABLE)
        source = writer.verified(data, integration=True)["source"]
    return integrate(delivery, adapter, "promote", source["head"], source["target"])


if __name__ == "__main__":
    sys.exit(main())
