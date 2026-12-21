"""Read authorized program questions without forwarding answers, history or credentials."""
from collections import Counter
import contextlib
import datetime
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
                                                    private=bool(event["data"].get("private")), notice=status)
    lead = []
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
    if stamp and 0 <= (now - stamp).total_seconds() <= sheet.STALE_SECONDS:
        for item in report.get("items", []):
            if item.get("who") == "lead" and item.get("kind") == "suiteRunning":
                lead.append("Suite running at last report")
            elif item.get("who") == "lead" and item.get("kind") not in ("listener", "question"):
                lead.append("Check the lead’s task list")
    else:
        lead.append("Lead report missing or stale")
    subjects = {item["subject"] for item in decisions.rows(state)}
    return dict(questions=list(questions.values()), lead=list(dict.fromkeys(lead)),
                waiting=sheet.named_waits(state, journal, subjects), report=report.get("at"))


def authorized_member(program, row):
    """A matching program is necessary but cannot confer a member read."""
    import program_controls as pc
    key = row["key"]
    with writer.locked(key) as data:
        require(data and data.get("initialized"))
        pin = data["pin"]
        permission = data.get("programGrants", {}).get(program, {})
        require(pin["source"]["identity"] == row["identity"] and pin["source"]["plan"] == row["plan"]
                and "inspect" in permission.get("actions", []) and permission["expires"] > time.time()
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
            return digest([permission, pin, journal[0]]), directory, view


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
        rows = pc.observe(grant["plan"]) or []
        current = {}
        identities = Counter(row.get("identity") for row in rows)
        unlisted = sum(r["key"] not in grant["members"] for r in rows)
        for key, plan in grant["members"].items():
            found = [r for r in rows if r["key"] == key]
            if len(found) == 1 and pc.matches(found[0], plan) and identities[found[0]["identity"]] == 1:
                current[key] = found[0]
        missing = len(grant["members"]) - len(current)
        gaps = []
        if unlisted:
            gaps.append(f"{unlisted} unlisted row" + ("s" if unlisted != 1 else ""))
        if missing:
            gaps.append(f"{missing} member" + ("s" if missing != 1 else "") + " unverified")
        return grant, current, gaps

    def read(self, number=1):
        grant, current, gaps = self.scope()
        members, bindings = [], []
        parties = {}
        for key in grant["members"]:
            member = dict(key=key, status="Unavailable")
            members.append(member)
            if key not in current:
                continue
            try:
                binding, _, view = authorized_member(self.program, current[key])
            except (OSError, ValueError, KeyError, TypeError, decisions.state.StateError):
                continue
            bindings.append([key, binding])
            for wait in view.pop("waiting"):
                parties.setdefault(wait["party"], []).append(key)
            member.update(view, status="Report", reason="History unavailable")
            if not gaps and self.history and key == self.history.key and binding == self.history.binding:
                member.update(history=self.history.panel.origin + "/", reason="Pair separately to read history")
        require((grant, current, gaps) == self.scope())
        revision = digest([self.program, grant, bindings])
        status, guidance = summary(members, len(bindings), gaps)
        source = dict(delivery=self.program, action="inspect")
        return dict(source=source, sourceRevision=revision, revision=revision, number=1, control=True,
                    title=self.program, headline="Member reports", text="Program decisions",
                    current=status, effect=guidance, membershipIncomplete=bool(gaps), members=members, parties=parties,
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
