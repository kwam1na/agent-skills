"""Read authorized program questions without forwarding answers, history or credentials."""
import contextlib
import datetime
import re
from pathlib import Path
import sys
import threading
import time

import decisions
import rehearse
from controls import writer, digest, require

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "delivery-views/scripts"))
import program_state as sheet


def route_status(key, directory, journal, event):
    """Read the existing notification ledger. Never retry, dispatch or reuse a thread."""
    try:
        own = writer.model.registered_document(writer.model.registered_commit(), ".agents/run-delivery.json", "route", {})
        route = decisions.messaging.settings(own)
        if not route["problems"]:
            result = decisions.notice(directory, journal, event, dict(delivery=key, route=route["conf"]))
            return result["status"]
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return "unconfirmed"


def subject_of(record):
    value = record.get("subject")
    return value if isinstance(value, str) and re.fullmatch("[A-Za-z0-9_.-]{1,100}", value) else None


def priority(item):
    since = sheet.parse_time(item.get("since"))
    return not item.get("holding"), since is None, since


def agenda(key, journal, state, report, now, directory=None):
    """The journal owns question identity and settlement, even after an older report reappears."""
    answered = {e["data"]["question"] for e in journal if e["kind"] == "question.answered"}
    start = decisions.messaging.tracker_publisher.init_id(journal)
    questions = {}
    last = None
    for event in journal:
        kind = event["kind"]
        if kind in ("integration.requested", "integration.landed", "integration.suite.started",
                    "integration.suite") or kind == "review.round" and event.get("subject") == key:
            last = event
        if kind != "question.asked" or event["id"] in answered:
            continue
        ref = decisions.question_reference(key, start, event)
        status = route_status(key, directory, journal, event) if directory else "unconfirmed"
        questions[decisions.entry_ref(event)] = dict(reference=ref, number=event["id"], since=event["at"],
                                                    subject=subject_of(event), holding=event["data"].get("holding", True),
                                                    private=bool(event["data"].get("private")), notice=status)
    lead, actions = [], []
    if last:
        kind = last["kind"]
        at = sheet.parse_time(last["at"])
        if kind == "integration.requested":
            lead.append("Check the integration request · Merge status unknown")
        elif kind == "integration.suite.started":
            fresh = at and 0 <= (now - at).total_seconds() <= sheet.STALE_SECONDS
            lead.append("Integration suite started · Result pending" if fresh else "Suite status unknown")
        elif kind == "review.round":
            lead.append("Check the integration review result")
    stamp = sheet.parse_time(report.get("at"))
    if report.get("running") is not False and stamp and 0 <= (now - stamp).total_seconds() <= sheet.STALE_SECONDS:
        for item in report.get("items", []):
            if not isinstance(item, dict) or item.get("kind") == "question":
                continue
            if item.get("who") == "operator":
                # Report text can include private prompts, paths and message payloads.
                label = {"drafts": "Check draft changes before merging",
                         "runnerHold": "Resolve the runner hold",
                         "suiteRunning": "Check the running suite"}.get(item.get("kind"), "Review the operator request")
                actions.append(dict(label=label, holding=item.get("holding") is True, subject=subject_of(item),
                                    since=item.get("since") if sheet.parse_time(item.get("since")) else None))
            elif item.get("who") == "lead" and item.get("kind") == "suiteRunning":
                lead.append("Suite running at last report")
            elif item.get("who") == "lead" and item.get("holding") is True:
                lead.append("Check the lead’s task list")
    else:
        lead.append("Lead report missing or stale")
    subjects = {item["subject"] for item in decisions.rows(state)}
    return dict(questions=sorted(questions.values(), key=priority), actions=actions, lead=list(dict.fromkeys(lead)),
                waiting=sheet.named_waits(state, journal, subjects), report=report.get("at"))


def authorized_member(program, row):
    """A matching program is necessary but cannot confer a member read."""
    import program_controls as pc
    key = row["key"]
    with writer.locked(key) as data:
        require(data and data.get("initialized"))
        pin = data["pin"]
        permission = data.get("programGrants", {}).get(program, {})
        pc.original_member(pin, row)
        require("inspect" in permission.get("actions", []) and permission["expires"] > time.time()
                and permission.get("scope") == pc.registration_scope(pc.authority(program)))
        root, directory = Path(pin["root"]), Path(pin["directory"])
        writer.checkout_git(pin, root)
        require(digest(rehearse.dashboard_installation(root)) == pin["installation"])
        registered = writer.model.read_json(rehearse.flow.registry_path(root, key), "registered lead")
        require(registered["key"] == key and registered["state"] == str(directory) and registered["lead"] == str(root))
        with decisions.state.file_lock(directory / decisions.state.STATE_LOCK, shared=True):
            state = decisions.state.read_state(directory)
            require(state["meta"].get("trackerParent") == key)
            journal = decisions.state.read_journal(directory)
            require(journal)
            try:
                report = writer.model.read_json(directory / sheet.NEEDS_FILE, "report")
            except (OSError, ValueError):
                report = {}
            view = agenda(key, journal, state, report, datetime.datetime.now(datetime.timezone.utc), directory)
            require(permission["expires"] > time.time())
            return digest([permission, pin, journal[0], row["revision"]]), directory, view


def summary(members, available, gaps):
    expected = len(members)
    count = sum(len(m.get("questions", [])) for m in members)
    coverage = f"{available} of {expected} report" + ("s" if expected != 1 else "") + " available"
    questions = f"{count} open question" + ("s" if count != 1 else "")
    if not available:
        questions = "Open question count unknown"
    elif gaps or available != expected:
        questions += " in available reports · Program total unknown"
    if gaps:
        guidance = "Compare the registered roster with the plan links. Refresh the member reports and check inspect permission."
    elif available != expected:
        guidance = "Refresh missing reports and renew inspect permission in each affected member’s terminal."
    elif any(m.get("actions") for m in members):
        guidance = "Review the operator requests in the original member terminals."
    elif count:
        guidance = "Use the member’s original terminal to answer."
    else:
        guidance = "Check outside waits and lead tasks below."
    return " · ".join([*gaps, coverage, questions]), guidance


class Desk:
    action = "inspect"

    def __init__(self, program):
        self.program = program
        self.history = None
        self.terminal = decisions.terminal_identity()

    def scope(self):
        import program_controls as pc
        require(self.terminal and self.terminal == decisions.terminal_identity())
        grant = pc.authority(self.program)
        require("inspect" in grant["actions"])
        current, gaps = pc.coverage(grant)
        return grant, current, gaps

    def read(self, number=1):
        grant, current, gaps = self.scope()
        members, bindings = [], []
        parties, since, attention = {}, {}, []
        for key in grant["members"]:
            member = dict(key=key, status="Unavailable")
            members.append(member)
            if key not in current or current[key]["source"] != "record":
                continue
            try:
                binding, _, view = authorized_member(self.program, current[key])
            except (OSError, ValueError, KeyError, TypeError, decisions.state.StateError):
                continue
            bindings.append([key, binding])
            for wait in view.pop("waiting"):
                party = wait["party"]
                parties.setdefault(party, []).append(key)
                if party not in since or priority(wait) < priority(dict(since=since[party])):
                    since[party] = wait["since"]
            attention.extend(dict(item, key=key) for item in [*view["questions"], *view["actions"]])
            member.update(view, status="Report", reason="History unavailable")
            if not gaps and self.history and key == self.history.key and binding == self.history.binding:
                member.update(history=self.history.panel.origin + "/", reason="Pair separately to read history")
        require((grant, current, gaps) == self.scope())
        attention.sort(key=priority)
        parties = dict(sorted(parties.items(), key=lambda pair: priority(dict(since=since[pair[0]]))))
        # The paired tab may refresh the same reports. A changed enrollment,
        # membership cut or member permission requires a new pairing.
        scope = digest([self.program, grant, current, gaps, bindings])
        revision = digest([scope, members, attention, parties, since])
        status, guidance = summary(members, len(bindings), gaps)
        extra = {}
        if "budget" in grant:
            import program_controls as pc
            usage = (pc.launch_summary(self.program, grant) if len(bindings) == len(members)
                     else dict(hold=pc.LIMIT_HOLD, monitor=pc.MONITOR))
            extra["launches"] = usage
            revision = digest([revision, usage])
        source = dict(delivery=self.program, action="inspect")
        return dict(source=source, sourceRevision=scope, revision=revision, number=1, control=True, **extra,
                    title=self.program, headline="Member reports", text="Program decisions",
                    current=status, effect=guidance, membershipIncomplete=bool(gaps), members=members, parties=parties,
                    attention=attention, waitSince=since,
                    restricted=True, unavailable="Read only", receipt=None, status="open", continues=[], waiting=[],
                    subject=None, options=[dict(id="inspect", label="Read only")])


class History:
    """One independent pairing. The linked program tab must remain approved for its lifetime."""

    def __init__(self, desk, key):
        import retrospective
        self.desk, self.key = desk, key
        self.parent = self.tab = None
        self.grant, rows, gaps = desk.scope()
        require(not gaps and key in rows)
        self.binding, directory, _ = authorized_member(desk.program, rows[key])
        self.reader = retrospective.Reader(retrospective.arguments([key, "--dashboard"]))
        require(self.reader.record().resolve() == directory.resolve())
        self.directory = directory
        self.panel = retrospective.HistoryDashboard(self.read)

    def valid(self):
        if self.parent is not None:
            with self.parent.lock:
                self.parent.prune()
                require(any(tab is self.tab for tab in self.parent.grants.values()))
        grant, rows, gaps = self.desk.scope()
        require(not gaps and grant == self.grant and self.key in rows)
        binding, directory, _ = authorized_member(self.desk.program, rows[self.key])
        require(binding == self.binding and directory == self.directory and self.reader.record().resolve() == directory.resolve())

    def read(self):
        self.valid()
        context = self.reader.read()
        self.valid()
        return context

    def authorize(self, parent, code):
        key, _, code = code.partition(" ")
        with parent.lock:
            parent.prune()
            if key != self.key or len(parent.grants) != 1:
                return False
            tab, = parent.grants.values()
            if not tab["serial"] or self.tab and self.tab is not tab:
                return False
        self.parent, self.tab = parent, tab
        self.valid()
        return self.panel.authorize(code.upper())


@contextlib.contextmanager
def connected(desk, key):
    if not key:
        yield
        return
    try:
        history = History(desk, key)
    except (ImportError, OSError, KeyError, ValueError, TypeError, RuntimeError, rehearse.flow.Stop):
        print("History unavailable. Check the installed reader and member permission in the original checkout.")
        yield
        return
    desk.history = history
    with history.panel:
        thread = threading.Thread(target=history.panel.serve_forever, daemon=True)
        thread.start()
        try:
            yield
        finally:
            history.panel.revoke()
            history.panel.shutdown()
            thread.join()
            desk.history = None
