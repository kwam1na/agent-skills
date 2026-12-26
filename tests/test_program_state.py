"""A program's line states, flags, stacking and program state: delivery-views' program_state.py.

The state sheet is a pure function over what program.py finds for each member and what its record holds, with the
clock injected. Stacking reads the program plan's `Cut from` column and is checked against git through one injected
call; one class builds a fixture repository shaped like the admin data layer's real branches and checks it for real.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import agent_skills

from tests.quiet_git import quieten


PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
MODULE = PRODUCT_ROOT / "skills/delivery-views/scripts/program_state.py"

_spec = importlib.util.spec_from_file_location("program_state_under_test", MODULE)
ps = importlib.util.module_from_spec(_spec)
sys.modules["program_state_under_test"] = ps
_spec.loader.exec_module(ps)

NOW = datetime.datetime(2026, 12, 3, 12, 0, 0, tzinfo=datetime.timezone.utc)


def ago(**delta) -> str:
    return (NOW - datetime.timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def facts(*, live=True, closed=False, met=True, needs=(), last=None, listed=None, read=None, stops=(0, 0),
          queued=False, review=False, building=False, waits=(), listener=False, integration=None) -> dict:
    """What a member's record or archive holds, as record_facts reads it: an idle delivery whose list was rewritten a
    minute ago, unless told otherwise."""
    return {"live": live, "closed": closed, "finishMet": met,
            "needs": [{"text": text, "kind": "question", "since": None} if isinstance(text, str) else text
                      for text in needs],
            "listener": listener, "lastEntry": last or ago(minutes=5), "listAt": listed or ago(minutes=1),
            "readAt": read, "stops": list(stops), "queued": queued, "review": review, "building": building,
            "waits": [{"party": party, "since": None} if isinstance(party, str) else party for party in waits],
            "integration": integration}


ON_MAIN = {"state": "On main", "branch": None, "waiting": False}
IN_QA = {"state": "In QA", "branch": "dev-alt-8", "waiting": False}
IN_QA_WAITING = {"state": "In QA", "branch": "dev-alt-8", "waiting": True}
OPEN_ONLY = {"state": None, "branch": None, "waiting": True}


def line(row: int, plan_state: str = "Planning", found: dict | None = None, release: dict | None = None) -> dict:
    """A line as the program sheet reads it: its row, the plan-side state V26-4067 decided, its facts and release."""
    return ps.line(row, plan_state, found, release, NOW)


def lane(id_: str, state: str, waiting_on: str | None = None, since: str | None = None) -> dict:
    return {"id": id_, "state": state, "waitingOn": waiting_on, "since": since or ago(hours=1)}


def needs_list(*items: dict, at: str | None = None, running: bool = True) -> dict:
    return {"spec": "delivery-needs-you/1", "running": running, "at": at or ago(minutes=2), "items": list(items)}


QUESTION = {"text": "Answer lane-1's question.", "kind": "question", "who": "operator", "since": ago(hours=2)}
LISTENER = {"text": "The lead isn't listening.", "kind": "listener", "who": "lead"}


def OVERDUE(level: str) -> dict:  # noqa: N802  (a fixture, named as the item it is)
    """A lead's stopped item the supervisor marked overdue at `level`, worded by its own headline."""
    return {"text": "FX-2 was stopped. Accept it again or end it.", "kind": "stopped", "who": "lead",
            "since": ago(hours=2), "said": {"headline": "FX-2 was stopped"},
            "overdue": {"level": level, "seconds": 7200, "limit": 3600 if level == "operator" else 1800}}


def read_record(state: dict, journal=(), needs: dict | None = None, *, live: bool = True, read: str | None = None):
    """The line the sheet reads from a hand-made record, with its facts."""
    found = ps.record_facts(state, list(journal), needs, live=live, read=read)
    return ps.line(1, "Ready", found, None, NOW), found


def ms(at: str) -> int:
    return int(stamp(at) * 1000)


def stamp(at: str) -> float:
    return datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()


def member_folder(case: unittest.TestCase, state: dict, journal=(), needs: dict | None = None, *,
                  status: dict | None = None, terminal: str | None = None, confirmed: str | None = None) -> Path:
    """A member's folder as the hub reads it: its record, and, when told, what its hosted publisher wrote beside it (an
    identity, its status, its owner and a final cut in `terminal`'s state), or for a hosted copy when its page was
    last confirmed. The clock is NOW's."""
    temporary = tempfile.TemporaryDirectory()
    case.addCleanup(temporary.cleanup)
    folder = Path(temporary.name)
    (folder / "state.json").write_text(json.dumps(state))
    (folder / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in journal))
    if needs is not None:
        (folder / "needs-you.json").write_text(json.dumps(needs))
    if status is not None or terminal is not None:
        (folder / "hosted-identity.json").write_text(json.dumps({"spec": "hosted-delivery-identity/1",
                                                                 "receipt": {"digest": "a" * 64}}))
        (folder / "hosted-owner.json").write_text(json.dumps({"pid": 4242}))
    if status is not None:
        (folder / "hosted-status.json").write_text(json.dumps({"spec": "hosted-delivery-status/1", **status}))
    if terminal is not None:
        (folder / "hosted-terminal.json").write_text(json.dumps(
            {"spec": "hosted-terminal/1", "state": terminal, "digest": "a" * 64 if terminal == "published" else None}))
    if confirmed is not None:
        (folder / "hosted-current.json").write_text(json.dumps({"sourceConfirmedAt": ms(confirmed)}))
    ps_now = NOW.timestamp()
    for name in ("state.json", "journal.jsonl", "needs-you.json"):
        if (folder / name).exists():
            os.utime(folder / name, (ps_now, ps_now))
    return folder


class LineStateTests(unittest.TestCase):
    def test_each_state_in_the_order_the_sheet_gives(self) -> None:
        cases = [
            ("Idle", facts(), None),
            ("Idle", facts(), ON_MAIN),  # a live record wins whatever its ship pull requests say
            ("Needs you", facts(needs=["Answer the lane."], waits=["Finance"], queued=True), None),
            ("Waiting", facts(waits=["Finance"]), None),
            ("Merging", facts(queued=True, review=True, building=True, waits=["Finance"]), None),
            ("In review", facts(review=True, building=True, waits=["Finance"]), None),
            ("Building", facts(building=True, waits=["Finance"]), None),
            ("On main", facts(closed=True, met=False), ON_MAIN),
            ("On main", facts(closed=True), ON_MAIN),
            ("In QA", facts(closed=True, met=False), IN_QA),  # not Ended
            ("In QA", facts(closed=True), IN_QA),
            ("Ended", facts(closed=True, met=False), None),
            ("Ended", facts(closed=True, met=False), OPEN_ONLY),
            ("Closed", facts(closed=True), None),
            ("Closed", facts(closed=True, needs=["Answer."], waits=["Finance"]), None),
            ("Closed", facts(live=False, closed=True), {"state": None, "branch": None, "waiting": False}),
        ]
        for want, found, release in cases:
            with self.subTest(want=want, found=found, release=release):
                self.assertEqual(ps.line_state("Planning", found, release), want)

    def test_with_nothing_delivered_the_plan_side_state_stands(self) -> None:
        for plan_state in ("Ready", "Planning", "Proposed"):
            self.assertEqual(ps.line_state(plan_state, None, None), plan_state)
            self.assertEqual(ps.line_state(plan_state, None, ON_MAIN), plan_state)

    def test_an_archive_that_never_closed_is_a_delivery_still_running_elsewhere(self) -> None:
        self.assertEqual(ps.line_state("Ready", facts(live=False), None), "Idle")
        self.assertEqual(ps.line_state("Ready", facts(live=False, building=True), None), "Building")

    def test_running_is_no_line_state_and_every_state_is_listed_once(self) -> None:
        self.assertNotIn("Running", ps.STATES)
        self.assertEqual(ps.STATES, ps.CLOSED_STATES + ps.RUNNING_STATES + ps.PLAN_STATES)
        self.assertEqual(len(set(ps.STATES)), len(ps.STATES))

    def test_finish_met_means_every_finish_line_met(self) -> None:
        state = {"finish": [{"id": "a", "met": True}, {"id": "b", "met": False}], "planned": [], "queue": []}
        journal = [{"kind": "finish.met", "at": ago(hours=2)}, {"kind": "delivery.closed", "at": ago(hours=1)}]
        found = ps.record_facts(state, journal, None, live=False)
        self.assertEqual((found["closed"], found["finishMet"]), (True, False))
        self.assertEqual(ps.line_state("Ready", found, None), "Ended")
        state["finish"][1]["met"] = True
        self.assertEqual(ps.line_state("Ready", ps.record_facts(state, journal, None, live=False), None), "Closed")


class LandedReleaseTests(unittest.TestCase):
    """`landed_release`: On main from the record's own landing, where the ship pull requests say nothing."""

    def test_only_a_closed_member_landed_on_the_default_branch_with_no_word_from_its_ships_reads_on_main(self) -> None:
        landed = {**facts(closed=True), "landed": ["main"]}
        nothing = {"state": None, "branch": None, "waiting": False}
        for release in (None, nothing):
            self.assertEqual(ps.landed_release(landed, release, "main"), ON_MAIN)
        for release in (ON_MAIN, IN_QA, IN_QA_WAITING, OPEN_ONLY):
            self.assertIs(ps.landed_release(landed, release, "main"), release)
        for held, default in ((None, "main"), ({**landed, "closed": False}, "main"), ({**landed, "landed": ["dev-alt-3"]}, "main"),
                              ({**landed, "landed": []}, "main"), (facts(closed=True), "main"), (landed, "trunk"), (landed, None)):
            with self.subTest(held=held and held.get("landed"), default=default):
                self.assertIs(ps.landed_release(held, nothing, default), nothing)


class StatesFromRecordsTests(unittest.TestCase):
    """Each state, and each adjacent pair of states, from a hand-made record."""

    def state(self, state: dict, journal=(), needs: dict | None = None) -> str:
        return read_record(state, journal, needs)[0]["state"]

    def test_every_running_state_from_a_record(self) -> None:
        self.assertEqual(self.state({"queue": [{"subject": "PH-1", "stage": "checking"}]}), "Merging")
        self.assertEqual(self.state({"lanes": [lane("lane-1", "reviewing")]}), "In review")
        self.assertEqual(self.state({"planned": [{"subject": "PH-1", "stage": "review"}]}), "In review")
        self.assertEqual(self.state({"lanes": [lane("lane-1", "working")]}), "Building")
        self.assertEqual(self.state({"planned": [{"subject": "PH-1", "stage": "building"}]}), "Building")
        self.assertEqual(self.state({"lanes": [lane("lane-1", "idle"), lane("lane-2", "idle")]}), "Idle")
        self.assertEqual(self.state({"lanes": [lane("lane-1", "waiting", "Finance")]}), "Waiting")

    def test_a_working_lane_beside_a_held_party_is_building_and_still_names_the_party(self) -> None:
        drawn, _ = read_record({"lanes": [lane("lane-1", "working"), lane("lane-2", "waiting", "Finance")]})
        self.assertEqual((drawn["state"], drawn["waitingOn"]), ("Building", ["Finance"]))
        said = ps.attention([drawn])
        self.assertEqual(said["waiting"], [{"party": "Finance", "rows": [1], "since": ago(hours=1)}])

    def test_order_one_row_per_adjacent_pair(self) -> None:
        held = lane("lane-9", "waiting", "Finance")
        flight = {"subject": "PH-1", "stage": "checking"}
        cases = [
            ("Needs you", {"lanes": [held]}, needs_list(QUESTION)),
            ("Merging", {"queue": [flight], "lanes": [lane("lane-1", "reviewing")]}, None),
            ("In review", {"lanes": [lane("lane-1", "reviewing"), lane("lane-2", "working")]}, None),
            ("Merging", {"queue": [flight], "lanes": [held]}, None),
            ("In review", {"lanes": [lane("lane-1", "reviewing"), held]}, None),
            # A hand-off waiting on the lead's acceptance is in review, never in the queue's flight.
            ("In review", {"queue": [{"subject": "PH-1", "stage": "queued", "pending": True}]}, None),
            ("In review", {"queue": [{"subject": "PH-1", "stage": "queued", "pending": True}],
                           "lanes": [lane("lane-2", "working")]}, None),
        ]
        for want, state, needs in cases:
            with self.subTest(want=want, state=state):
                self.assertEqual(self.state(state, (), needs), want)

    def test_a_closed_record_whose_list_still_runs_with_a_question_is_closed_with_no_needs(self) -> None:
        drawn, found = read_record({"lanes": [lane("lane-1", "waiting", "Finance")]},
                                   [{"kind": "delivery.closed", "at": ago(hours=7)}],
                                   needs_list(QUESTION, LISTENER, at=ago(hours=2)))
        self.assertEqual((drawn["state"], drawn["needs"], drawn["waits"], drawn["waitingOn"], drawn["marks"]),
                         ("Closed", [], [], [], []))
        self.assertEqual((found["needs"], found["listener"], found["waits"]), ([], False, []))
        self.assertEqual(ps.attention([drawn]), {"needs": [], "waiting": []})


class CardFactsTests(unittest.TestCase):
    """`card_facts`: the state a member card alone gives, for a member whose page can't be read."""

    def read(self, **card) -> dict:
        return ps.line(1, "Ready", ps.card_facts({"spec": "member-card/1", "key": "PH-1", **card}, NOW), None, NOW)

    def test_a_closed_card_reads_closed_or_ended_and_a_running_one_idle_and_stale_once_an_hour_old(self) -> None:
        closed = self.read(phase="closed", at=ago(hours=3), stops=[4, 4])
        self.assertEqual((closed["state"], closed["marks"], closed["stops"]), ("Closed", [], [4, 4]))
        self.assertEqual(self.read(phase="ended", at=ago(hours=3))["state"], "Ended")
        old = self.read(phase="running", at=ago(hours=2), stops=[1, 3])
        self.assertEqual((old["state"], old["marks"], old["stops"], old["needs"], old["waits"]),
                         ("Idle", [{"kind": "stale", "since": ago(hours=2)}], [1, 3], [], []))
        self.assertEqual(self.read(phase="running", at=ago(minutes=5))["marks"], [])
        # A card stamped ahead of the hub's clock is heard from now.
        self.assertEqual(self.read(phase="running", at=ago(hours=-2))["marks"], [])
        self.assertEqual(ps.card_facts({"phase": "running", "at": ago(hours=-2)}, NOW)["lastEntry"], ago())
        self.assertEqual(ps.card_facts({"phase": "running", "at": ago(minutes=5), "integration": "integrate/x",
                                        "stops": [3, 1]}, NOW)["integration"], "integrate/x")
        self.assertEqual(ps.card_facts({"phase": "running", "at": ago(minutes=5), "stops": [3, 1]}, NOW)["stops"],
                         [0, 0])

    def test_a_card_standing_in_for_a_page_that_could_not_be_read_says_so_from_when_it_was_written(self) -> None:
        for phase, state in (("running", "Idle"), ("closed", "Closed")):
            with self.subTest(phase=phase):
                card = {"phase": phase, "at": ago(minutes=5), "stops": [0, 18],
                        "page": "https://views.example/d/" + "e" * 64}
                drawn = ps.line(1, "Ready", ps.card_facts(card, NOW, "answered 403"), None, NOW)
                self.assertEqual((drawn["state"], drawn["marks"]), (state, [
                    {"kind": "page", "since": ago(minutes=5), "why": "unread-card: answered 403"}]))
        # A card that names no page has none to be refused.
        self.assertIsNone(ps.card_facts({**card, "page": None}, NOW, "answered 403")["page"])

    def test_the_reason_a_page_could_not_be_read_is_kept_beside_the_card(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            self.assertIsNone(ps.unread(folder))
            for held, said in (({"unread": "answered 403"}, "answered 403"), ({"sourceConfirmedAt": 5}, None),
                               ({"unread": ""}, None), ({"unread": 403}, None), ([], None)):
                with self.subTest(held=held):
                    (folder / "hosted-current.json").write_text(json.dumps(held))
                    self.assertEqual(ps.unread(folder), said)


class NeedsTests(unittest.TestCase):
    def test_only_an_item_for_the_operator_is_a_need(self) -> None:
        odd = {"text": "Sign the release note.", "kind": "signature", "who": "operator", "since": ago(hours=3)}
        unaddressed = {"text": "Answer the lane.", "kind": "question"}
        drawn, found = read_record({}, (), needs_list(unaddressed, odd, LISTENER))
        self.assertEqual(found["needs"], [{"text": "Sign the release note.", "kind": "signature",
                                           "since": ago(hours=3), "waitingOn": "operator"}])
        self.assertEqual(drawn["state"], "Needs you")
        # An item of kind question with no `who`, from an older cut, is the lead's: no need.
        drawn, found = read_record({}, (), needs_list(unaddressed))
        self.assertEqual((found["needs"], drawn["state"]), ([], "Idle"))

    def test_a_listener_item_is_a_mark_and_a_question_is_a_need(self) -> None:
        drawn, _ = read_record({}, (), needs_list(LISTENER))
        self.assertEqual((drawn["state"], drawn["needs"], drawn["marks"]), ("Idle", [], [{"kind": "listener"}]))
        self.assertEqual(ps.attention([drawn])["needs"], [])
        drawn, _ = read_record({}, (), needs_list(QUESTION))
        self.assertEqual((drawn["state"], drawn["marks"]), ("Needs you", []))
        self.assertEqual(ps.attention([drawn])["needs"], [{"rows": [1], "text": "Answer lane-1's question.",
                                                           "kind": "question", "since": ago(hours=2),
                                                           "waitingOn": "operator"}])

    def test_a_need_is_said_by_its_headline_when_the_supervisor_words_one(self) -> None:
        worded = {**QUESTION, "said": {"headline": "Lane 1 asks a question"}}
        self.assertEqual(read_record({}, (), needs_list(worded))[1]["needs"][0]["text"], "Lane 1 asks a question")

    def test_needs_you_from_a_stopped_supervisor_lists_nothing(self) -> None:
        # Its last list stands written, but nobody is keeping it: no item is read from it.
        _, found = read_record({}, (), needs_list(QUESTION, LISTENER, running=False))
        self.assertEqual((found["needs"], found["listener"]), ([], False))
        # A paused list, written by a stopped supervisor with nothing on it, is never Needs you.
        drawn, found = read_record({}, (), needs_list(OVERDUE("operator"), running=False))
        self.assertEqual((found["needs"], drawn["state"]), ([], "Idle"))

    def test_a_lead_item_overdue_at_the_operator_s_level_is_a_need_and_at_the_lead_s_is_not(self) -> None:
        drawn, found = read_record({}, (), needs_list(OVERDUE("operator")))
        self.assertEqual(found["needs"], [{"text": f"The lead hasn't acted on this since {ago(hours=2)}: FX-2 was stopped",
                                           "kind": "stopped", "since": ago(hours=2), "waitingOn": "lead"}])
        self.assertEqual(drawn["state"], "Needs you")
        self.assertEqual(ps.attention([drawn])["needs"], [{
            "rows": [1], "text": f"The lead hasn't acted on this since {ago(hours=2)}: FX-2 was stopped",
            "kind": "stopped", "since": ago(hours=2), "waitingOn": "lead"}])
        drawn, found = read_record({}, (), needs_list(OVERDUE("lead")))
        self.assertEqual((found["needs"], drawn["state"]), ([], "Idle"))
        # Only a lead's item escalates: a lane's, overdue at the operator's level, is no need.
        drawn, found = read_record({}, (), needs_list({**OVERDUE("operator"), "who": "lane-1"}))
        self.assertEqual((found["needs"], drawn["state"]), ([], "Idle"))
        # The operator's own item says whom it waits on too.
        self.assertEqual(read_record({}, (), needs_list(QUESTION))[1]["needs"][0]["waitingOn"], "operator")


def lead_hold_entries(state: dict, journal: list[dict], *argv: str) -> list[dict]:
    """What run-delivery's own `lead-hold <argv>` journals on a record holding `state` and `journal`, as entries: its
    `main`, parsing the command line and running `lead_hold` in this process, with only the record's read, the state
    tool's journal write, the command's name and what main does around every command stood in for, so the flag and the
    hold's data are the command's own, never a copy."""
    import contextlib
    import io
    import json
    import types
    from unittest import mock
    spec = importlib.util.spec_from_file_location("run_delivery_for_holds", PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py")
    rd = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(rd)
    finally:
        sys.dont_write_bytecode = previous
    written: list[dict] = []

    def state_tool(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        named = dict(zip(args[1::2], args[2::2]))
        written.append({"id": len(journal) + len(written) + 1, "kind": named["--kind"], "subject": named["--subject"],
                        "at": ago(minutes=1), "data": json.loads(named["--data"])})
        return subprocess.CompletedProcess(args, 0, json.dumps({"entry": {"id": written[-1]["id"]}}), "")
    # run-delivery's own main parses the command line and dispatches to lead_hold; what it does around every command
    # in a real repository (credentials, Node, hubs, held decisions, signals) stands still here.
    quiet = lambda *args, **kwargs: None  # noqa: E731
    # Give the unenrolled delivery its own empty store, independent of the invoking checkout.
    with tempfile.TemporaryDirectory() as private, \
            mock.patch.object(rd.admission.model, "store", return_value=Path(private) / "model-selection"), \
            mock.patch.object(rd, "cfg", lambda: types.SimpleNamespace(release=PRODUCT_ROOT, delivery="PH-1")), \
            mock.patch.object(rd, "load_state", lambda: {"state": state, "journal": journal}), \
            mock.patch.object(rd, "state_tool", state_tool), mock.patch.object(rd, "flow_command", lambda: "run-delivery"), \
            mock.patch.object(rd, "receive_hosted_credentials", quiet), mock.patch.object(rd, "adopt_node", quiet), \
            mock.patch.object(rd, "quarantine_hosted_checkout", quiet), mock.patch.object(rd, "hubs_registered", lambda: False), \
            mock.patch.object(rd, "journal_held_before", lambda: []), mock.patch.object(rd.signal, "signal", quiet), \
            mock.patch.object(rd, "supervisor_line", lambda c: None), mock.patch.object(rd, "hosted_line", lambda c: None), \
            contextlib.redirect_stdout(io.StringIO()):
        rd.main(["lead-hold", *argv])
    return written


class WaitsTests(unittest.TestCase):
    def test_a_hold_journalled_by_lead_hold_on_finance_is_a_wait_on_finance(self) -> None:
        """The two lanes' seam: run-delivery's `lead-hold PH-2 --text T --on Finance` journals `story.held`, and the
        hub's record_facts names Finance among the record's waits from that entry as journalled."""
        state = {"planned": [{"subject": "PH-2", "stage": "planned"}], "queue": [], "lanes": []}
        journal = [{"id": 1, "kind": "lane.assigned", "subject": "PH-1", "at": ago(hours=2), "data": {}}]
        written = lead_hold_entries(state, journal, "PH-2", "--text", "waits on the budget", "--on", " Finance ")
        self.assertEqual([entry["kind"] for entry in written], ["story.held"])
        facts_ = ps.record_facts(state, journal + written, None, live=True)
        self.assertEqual(facts_["waits"], [{"party": "Finance", "since": written[0]["at"]}])
        self.assertEqual(ps.line(1, "Ready", facts_, None, NOW)["state"], "Waiting")
        # Without --on, the hold names nobody.
        plain = lead_hold_entries(state, journal, "PH-2", "--text", "waits on the budget")
        self.assertEqual(ps.record_facts(state, journal + plain, None, live=True)["waits"], [])

    def waits(self, state: dict, journal=()) -> list[dict]:
        return read_record(state, journal)[1]["waits"]

    def test_a_standing_story_hold_names_its_party_until_it_is_released(self) -> None:
        held = {"kind": "story.held", "subject": "PH-2", "at": ago(hours=3), "data": {"text": "Budget", "on": "Legal"}}
        drawn, _ = read_record({"planned": [{"subject": "PH-2", "stage": "planned"}]}, [held])
        self.assertEqual((drawn["state"], drawn["waitingOn"]), ("Waiting", ["Legal"]))
        released = {"kind": "story.unheld", "subject": "PH-2", "at": ago(hours=1), "data": {}}
        drawn, _ = read_record({"planned": [{"subject": "PH-2", "stage": "planned"}]}, [held, released])
        self.assertEqual((drawn["state"], drawn["waitingOn"]), ("Idle", []))
        # An assignment ends a hold, as the state tool's holds do; a hold naming nobody names no party.
        assigned = {"kind": "lane.assigned", "subject": "PH-2", "at": ago(hours=1)}
        self.assertEqual(self.waits({}, [held, assigned]), [])
        self.assertEqual(self.waits({}, [{**held, "data": {"text": "Budget"}}]), [])

    def test_the_lead_the_operator_a_story_or_a_lane_of_its_own_and_nobody_name_no_party(self) -> None:
        state = {"planned": [{"subject": "PH-9", "stage": "planned"}],
                 "lanes": [lane("lane-1", "waiting", "lead"), lane("lane-2", "waiting", "PH-9"),
                           lane("lane-3", "blocked"), lane("lane-4", "blocked", "operator"),
                           lane("lane-5", "waiting", "lane-1"), lane("lane-6", "blocked", "  "),
                           lane("lane-7", "waiting", "You"), lane("lane-8", "waiting", "user"),
                           lane("lane-9", "waiting", "PH-5")],
                 # PH-5's candidate was stopped: no stop, but still one of the delivery's own stories.
                 "queue": [{"subject": "PH-5", "stage": "stopped"}]}
        drawn, found = read_record(state)
        self.assertEqual((found["waits"], drawn["state"]), ([], "Idle"))

    def test_a_party_is_named_once_with_its_earliest_since_longest_wait_first(self) -> None:
        state = {"lanes": [lane("lane-1", "waiting", "Finance", ago(hours=1)),
                           lane("lane-2", "blocked", " Reviewer  A ", ago(hours=2)),
                           lane("lane-3", "waiting", "Finance", ago(hours=4)),
                           lane("lane-4", "working", "Design")]}
        held = {"kind": "story.held", "subject": "PH-2", "at": ago(hours=6), "data": {"text": "t", "on": "Reviewer A"}}
        self.assertEqual(self.waits(state, [held]), [{"party": "Reviewer A", "since": ago(hours=6)},
                                                     {"party": "Finance", "since": ago(hours=4)}])
        # A lane hold and a story hold at different times keep the earlier, whichever came first.
        later = {**held, "at": ago(minutes=10)}
        self.assertEqual(self.waits({"lanes": [lane("lane-1", "waiting", "Legal", ago(hours=5))]},
                                    [{**later, "data": {"on": "Legal"}}]), [{"party": "Legal", "since": ago(hours=5)}])
        self.assertEqual(self.waits({"lanes": [lane("lane-1", "waiting", "Legal", ago(minutes=5))]},
                                    [{**held, "data": {"on": "Legal"}}]), [{"party": "Legal", "since": ago(hours=6)}])


def named(entry_id: int, on: str, holds: str, *, subject: str | None = None, at: str | None = None) -> dict:
    """A `wait.named` entry as `lead-wait-on` journals it."""
    return {"id": entry_id, "kind": "wait.named", "at": at or ago(hours=3), **({"subject": subject} if subject else {}),
            "data": {"on": on, "text": f"{on} has to answer", "holds": holds}}


def named_item(entry: dict) -> dict:
    """The `namedWait` item run-delivery lists for a standing wait, the operator's."""
    return {"text": f"Waiting on {entry['data']['on']}", "kind": "namedWait", "who": "operator",
            "since": entry["at"], "fields": {"entry": entry["id"], "on": entry["data"]["on"]}}


class NamedWaitsTests(unittest.TestCase):
    """`lead-wait-on`'s waits on the hub: a standing `wait.named` is a wait on its party, never one of the operator's
    own needs, and a release wait outlives the close until the line reads On main."""

    STORY = {"planned": [{"subject": "PH-7", "stage": "planned"}],
             "queue": [{"subject": "PH-2", "stage": "queued"}], "lanes": [lane("lane-1", "handed")]}

    def test_a_running_record_with_a_story_wait_on_finance_reads_waiting_on_finance_not_needs_you(self) -> None:
        wait = named(4, "Finance", "merge", subject="PH-2")
        drawn, found = read_record(self.STORY, [wait], needs_list(named_item(wait)))
        self.assertEqual(found["needs"], [])
        self.assertEqual(found["waits"], [{"party": "Finance", "since": wait["at"]}])
        # The story's merge is held for Finance, so its queued candidate is not merging.
        self.assertEqual((drawn["state"], drawn["waitingOn"], drawn["needs"]), ("Waiting", ["Finance"], []))
        self.assertEqual(ps.attention([drawn]), {
            "needs": [], "waiting": [{"party": "Finance", "rows": [1], "since": wait["at"]}]})

    def test_a_delivery_wait_names_its_party_and_a_cleared_one_nobody(self) -> None:
        wait = named(5, "Legal", "release")
        drawn, _ = read_record({}, [wait])
        self.assertEqual((drawn["state"], drawn["waitingOn"]), ("Waiting", ["Legal"]))
        cleared = {"id": 6, "kind": "wait.cleared", "at": ago(hours=1), "answers": [5], "data": {"on": "Legal"}}
        drawn, found = read_record({}, [wait, cleared])
        self.assertEqual((drawn["state"], drawn["waitingOn"], found["waits"]), ("Idle", [], []))

    def test_a_merge_wait_holds_only_its_own_story_s_candidate(self) -> None:
        state = {"queue": [{"subject": "PH-2", "stage": "queued"}, {"subject": "PH-3", "stage": "checking"}]}
        drawn, found = read_record(state, [named(4, "Finance", "merge", subject="PH-2")])
        self.assertEqual((found["queued"], drawn["state"], drawn["waitingOn"]), (True, "Merging", ["Finance"]))
        # An approval's merge wait naming no story holds every merge; one naming stories holds only theirs.
        every = {**named(7, "Finance", "merge"), "data": {"on": "Finance", "text": "t", "holds": "merge",
                                                          "approval": "approval-1"}}
        self.assertFalse(read_record(state, [every])[1]["queued"])
        some = {**every, "data": {**every["data"], "stories": ["PH-2"]}}
        self.assertTrue(read_record(state, [some])[1]["queued"])
        self.assertFalse(read_record({"queue": [{"subject": "PH-2", "stage": "queued"}]}, [some])[1]["queued"])

    def test_a_closed_record_keeps_its_standing_release_waits_until_the_release_is_on_main(self) -> None:
        journal = [named(4, "Finance", "release", at=ago(hours=9)), named(5, "Design", "merge", subject="PH-2"),
                   {"id": 8, "kind": "delivery.closed", "at": ago(hours=2)}]
        found = ps.record_facts({"lanes": [lane("lane-1", "waiting", "Legal")]}, journal, None, live=True)
        self.assertEqual((found["waits"], found["releaseWaits"]),
                         ([], [{"party": "Finance", "since": ago(hours=9)}]))
        for release, state in ((None, "Closed"), (IN_QA, "In QA")):
            with self.subTest(state=state):
                drawn = ps.line(1, "Ready", found, release, NOW)
                self.assertEqual((drawn["state"], drawn["waitingOn"], drawn["needs"]), (state, ["Finance"], []))
                self.assertEqual(ps.attention([drawn])["waiting"],
                                 [{"party": "Finance", "rows": [1], "since": ago(hours=9)}])
        ended = ps.line(1, "Ready", {**found, "finishMet": False}, None, NOW)
        self.assertEqual((ended["state"], ended["waitingOn"]), ("Ended", ["Finance"]))
        drawn = ps.line(1, "Ready", found, ON_MAIN, NOW)
        self.assertEqual((drawn["state"], drawn["waits"], drawn["waitingOn"]), ("On main", [], []))
        self.assertEqual(ps.attention([drawn])["waiting"], [])

    def test_release_waits_name_each_party_once_from_its_earliest_wait_and_never_an_unnamed_one(self) -> None:
        journal = [named(4, "Finance", "release", at=ago(hours=2)), named(5, "Finance", "release", at=ago(hours=6)),
                   named(6, "operator", "release"), named(7, "Legal", "release", at=ago(hours=4)),
                   {"id": 8, "kind": "delivery.closed", "at": ago(hours=1)}]
        self.assertEqual(ps.record_facts({}, journal, None, live=True)["releaseWaits"],
                         [{"party": "Finance", "since": ago(hours=6)}, {"party": "Legal", "since": ago(hours=4)}])

    def test_a_named_wait_on_the_operator_or_the_lead_stays_a_need(self) -> None:
        """An approval's merge wait names the operator: the hub lists it as a need, since it names no party."""
        wait = named(4, "operator", "merge")
        wait["data"].update(approval="approval-1")
        drawn, found = read_record(self.STORY, [wait], needs_list(named_item(wait)))
        self.assertEqual(([need["kind"] for need in found["needs"]], found["waits"], drawn["state"]),
                         (["namedWait"], [], "Needs you"))

    def test_a_running_record_keeps_no_release_waits_apart_and_a_card_none(self) -> None:
        found = ps.record_facts({}, [named(4, "Finance", "release")], None, live=True)
        self.assertEqual(found["releaseWaits"], [])
        self.assertEqual(ps.card_facts({"phase": "closed", "at": ago(hours=1)}, NOW)["releaseWaits"], [])

    def test_a_need_keeps_its_journal_entry_when_it_names_a_whole_one(self) -> None:
        asked = [{**QUESTION, "fields": {"entry": 12}}, {**QUESTION, "fields": {"entry": "12"}},
                 {**QUESTION, "fields": {"entry": True}}, {**QUESTION, "fields": {"entry": 0}}, QUESTION]
        needs = ps.record_facts({}, [], needs_list(*asked), live=True)["needs"]
        self.assertEqual([need.get("entry") for need in needs], [12, None, None, None, None])
        self.assertEqual(["entry" in need for need in needs], [True, False, False, False, False])
        drawn = ps.line(1, "Ready", ps.record_facts({}, [], needs_list(asked[0]), live=True), None, NOW)
        self.assertEqual(ps.attention([drawn])["needs"], [{
            "rows": [1], "text": QUESTION["text"], "kind": "question", "since": QUESTION["since"],
            "waitingOn": "operator", "entry": 12}])


class FollowUpTests(unittest.TestCase):
    """A closed member's follow-up, from the follow-up's own record: how many of its pull requests merged, of how many,
    and its state, stopped when one stopped, merged once every one merged, else waiting."""

    def record(self, *states: str, of: str = "PH-1") -> dict:
        return {"meta": {"followUp": {"of": of, "base": "main", "prs": [
            {"url": f"https://example.test/pr/{n}", "order": n, "state": state} for n, state in enumerate(states, 1)]}}}

    def test_a_follow_up_of_two_pull_requests_one_merged_is_one_of_two_waiting(self) -> None:
        self.assertEqual(ps.follow_up("PH-9", self.record("merged", "waiting"), "PH-1"),
                         {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"})

    def test_its_state_stopped_merged_or_waiting(self) -> None:
        for states, state in ((("merged", "stopped"), "stopped"), (("merged", "merged"), "merged"),
                              (("waiting",), "waiting"), (("stopped", "waiting"), "stopped")):
            with self.subTest(states=states):
                self.assertEqual(ps.follow_up("PH-9", self.record(*states), "PH-1")["state"], state)

    def test_another_member_s_follow_up_or_a_record_it_cant_read_is_none(self) -> None:
        self.assertIsNone(ps.follow_up("PH-9", self.record("waiting", of="PH-2"), "PH-1"))
        for state in ({}, {"meta": {"followUp": {"of": "PH-1"}}}, {"meta": {"followUp": {"of": "PH-1", "prs": []}}},
                      {"meta": {"followUp": {"of": "PH-1", "prs": ["x"]}}}, [], None,
                      {"meta": {"followUp": {"of": "PH-1", "prs": [{"state": "lost"}]}}}):
            with self.subTest(state=state):
                self.assertIsNone(ps.follow_up("PH-9", state, "PH-1"))


class MarksTests(unittest.TestCase):
    def marks(self, found: dict, release: dict | None = None) -> list[dict]:
        return ps.line(1, "Ready", found, release, NOW)["marks"]

    def test_a_live_list_over_an_hour_old_is_stale(self) -> None:
        self.assertEqual(self.marks(facts(listed=ago(minutes=59))), [])
        self.assertEqual(self.marks(facts(listed=ago(minutes=61))), [{"kind": "stale", "since": ago(minutes=61)}])
        unread = facts()
        unread["listAt"] = None  # a live record with no list at all is behind
        self.assertEqual(self.marks(unread), [{"kind": "stale"}])

    def test_a_hosted_copy_read_over_an_hour_ago_is_stale_and_an_archive_never_is(self) -> None:
        self.assertEqual(self.marks(facts(live=False, read=ago(minutes=61))),
                         [{"kind": "stale", "since": ago(minutes=61)}])
        self.assertEqual(self.marks(facts(live=False, read=ago(minutes=30), listed=ago(hours=9))), [])
        self.assertEqual(self.marks(facts(live=False, listed=ago(hours=9))), [])

    def test_quiet_after_six_hours_without_a_journal_entry_unless_it_waits_on_a_party(self) -> None:
        self.assertEqual(self.marks(facts(last=ago(hours=5))), [])
        self.assertEqual(self.marks(facts(last=ago(hours=7))), [{"kind": "quiet", "since": ago(hours=7)}])
        self.assertEqual(self.marks(facts(last=ago(hours=7), waits=["Finance"])), [])

    def test_marks_in_their_order_and_never_the_state(self) -> None:
        found = facts(last=ago(hours=7), listed=ago(hours=2), listener=True, building=True)
        drawn = ps.line(1, "Ready", found, None, NOW)
        self.assertEqual((drawn["state"], [mark["kind"] for mark in drawn["marks"]]),
                         ("Building", ["listener", "stale", "quiet"]))

    def test_a_closed_record_has_no_waits_and_no_marks_and_adds_nothing(self) -> None:
        # With no hosted identity, or with its final cut published.
        for hosted in ({}, {"terminal": "published"}, {"status": {"state": "final-published"}}):
            with self.subTest(hosted=hosted):
                folder = member_folder(self, {"lanes": [lane("lane-1", "waiting", "Finance")]},
                                       [{"kind": "delivery.closed", "at": ago(hours=7)}],
                                       needs_list(LISTENER, at=ago(hours=2)), **hosted)
                drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: True, now=NOW), None, NOW)
                self.assertEqual((drawn["state"], drawn["waits"], drawn["marks"]), ("Closed", [], []))
                self.assertEqual(ps.attention([drawn]), {"needs": [], "waiting": []})

    def test_a_closed_member_whose_final_cut_isnt_the_one_its_publisher_accepted_is_pending(self) -> None:
        folder = member_folder(self, {}, [{"kind": "delivery.closed", "at": ago(hours=7)}], needs_list(),
                               terminal="published")
        (folder / "hosted-identity.json").write_text(json.dumps({"spec": "hosted-delivery-identity/1",
                                                                 "receipt": {"digest": "b" * 64}}))
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, alive=lambda owner: True, now=NOW), None, NOW)
        self.assertEqual(drawn["marks"], [{"kind": "page", "why": "final-publication-pending"}])

    def test_a_page_failed_with_no_since_is_behind_since_its_last_publish(self) -> None:
        folder = member_folder(self, {}, [], needs_list(), status={"state": "failed", "code": "network"})
        (folder / "hosted-identity.json").write_text(json.dumps({"spec": "hosted-delivery-identity/1", "receipt": {
            "digest": "a" * 64, "publishedAt": ms(ago(hours=4))}}))
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: True, now=NOW), None, NOW)
        self.assertEqual(drawn["marks"], [{"kind": "page", "since": ago(hours=4), "why": "failed"}])

    def test_without_a_liveness_check_given_a_watcher_is_read_from_its_owner_record(self) -> None:
        # The owner record names no running watcher (it holds no start time), so the publisher's own check fails.
        folder = member_folder(self, {}, [], needs_list(), status={"state": "current"})
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, now=NOW), None, NOW)
        self.assertEqual([(mark["kind"], mark["why"]) for mark in drawn["marks"]], [("page", "owner_gone")])

    def test_the_page_mark_from_the_publisher_s_state(self) -> None:
        for state in ("failed", "stopped", "final-publication-pending"):
            with self.subTest(state=state):
                self.assertEqual(ps.page_mark(state, since=ago(hours=3), owner_running=True, heard=ago(hours=1)),
                                 {"kind": "page", "since": ago(hours=3), "why": state})
        for state in ("current", "pending", "retrying"):
            with self.subTest(state=state):
                self.assertIsNone(ps.page_mark(state, since=None, owner_running=True, heard=ago(hours=1)))
                self.assertEqual(ps.page_mark(state, since=None, owner_running=False, heard=ago(hours=1)),
                                 {"kind": "page", "since": ago(hours=1), "why": "owner_gone"})
        for state in (None, "disabled", "unpublished", "final-published"):
            with self.subTest(state=state):
                self.assertIsNone(ps.page_mark(state, since=ago(hours=3), owner_running=False, heard=ago(hours=1)))
        self.assertEqual(ps.page_mark("failed", since=None, owner_running=True, heard=None), {"kind": "page", "why": "failed"})

    def test_a_running_member_whose_page_failed_is_marked_and_keeps_its_items(self) -> None:
        folder = member_folder(self, {}, [], needs_list(QUESTION), status={"state": "failed", "code": "network",
                                                                          "since": ms(ago(hours=3))})
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: True, now=NOW), None, NOW)
        self.assertEqual((drawn["state"], drawn["marks"]),
                         ("Needs you", [{"kind": "page", "since": ago(hours=3), "why": "failed"}]))
        self.assertEqual([need["text"] for need in drawn["needs"]], ["Answer lane-1's question."])

    def test_a_running_member_whose_page_is_current_is_unmarked_while_its_watcher_runs(self) -> None:
        folder = member_folder(self, {}, [], needs_list(QUESTION), status={"state": "current"})
        seen = []
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: seen.append(owner) or True, now=NOW),
                        None, NOW)
        self.assertEqual((drawn["state"], drawn["marks"]), ("Needs you", []))
        self.assertEqual(seen, [{"pid": 4242}])
        # Its watcher gone, the status it left reads stopped since the publisher's files were last written.
        os.utime(folder / "hosted-status.json", (stamp(ago(minutes=50)),) * 2)
        os.utime(folder / "hosted-owner.json", (stamp(ago(hours=5)),) * 2)
        os.utime(folder / "hosted-identity.json", (stamp(ago(hours=6)),) * 2)
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: False, now=NOW), None, NOW)
        self.assertEqual(drawn["marks"], [{"kind": "page", "since": ago(minutes=50), "why": "owner_gone"}])
        # Or since the viewer last confirmed it, when that is later.
        folder = member_folder(self, {}, [], needs_list(), status={"state": "current",
                                                                   "sourceConfirmedAt": ms(ago(minutes=20))})
        os.utime(folder / "hosted-status.json", (stamp(ago(minutes=50)),) * 2)
        os.utime(folder / "hosted-owner.json", (stamp(ago(hours=5)),) * 2)
        os.utime(folder / "hosted-identity.json", (stamp(ago(hours=6)),) * 2)
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=True, alive=lambda owner: False, now=NOW), None, NOW)
        self.assertEqual(drawn["marks"], [{"kind": "page", "since": ago(minutes=20), "why": "owner_gone"}])

    def test_a_closed_member_whose_final_cut_is_pending_is_marked(self) -> None:
        folder = member_folder(self, {}, [{"kind": "delivery.closed", "at": ago(hours=7)}], needs_list(),
                               terminal="publication-pending", status={"state": "retrying", "code": "network",
                                                                       "since": ms(ago(hours=6))})
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, alive=lambda owner: True, now=NOW), None, NOW)
        self.assertEqual((drawn["state"], drawn["marks"]),
                         ("Closed", [{"kind": "page", "since": ago(hours=6), "why": "final-publication-pending"}]))
        self.assertEqual(ps.attention([drawn]), {"needs": [], "waiting": []})

    def test_a_hosted_copy_unconfirmed_for_over_an_hour_is_marked_and_lists_none_of_its_items(self) -> None:
        folder = member_folder(self, {}, [], needs_list(QUESTION), confirmed=ago(hours=2))
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, copied=True, now=NOW), None, NOW)
        self.assertEqual((drawn["state"], drawn["needs"]), ("Idle", []))
        self.assertIn({"kind": "page", "since": ago(hours=2), "why": "unconfirmed"}, drawn["marks"])
        folder = member_folder(self, {}, [], needs_list(QUESTION), confirmed=ago(minutes=5))
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, copied=True, now=NOW), None, NOW)
        self.assertEqual((drawn["state"], [mark["kind"] for mark in drawn["marks"]]), ("Needs you", []))
        # A copy that never said when it was confirmed is unconfirmed.
        folder = member_folder(self, {}, [], needs_list(QUESTION))
        drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, copied=True, now=NOW), None, NOW)
        self.assertEqual((drawn["state"], [mark for mark in drawn["marks"] if mark["kind"] == "page"]),
                         ("Idle", [{"kind": "page", "why": "unconfirmed"}]))

    def test_a_copy_whose_page_could_not_be_read_says_so_since_its_facts_and_keeps_a_recent_copys_items(self) -> None:
        for confirmed, since, state in ((ago(minutes=5), ago(minutes=5), "Needs you"), (ago(hours=2), ago(hours=2), "Idle"),
                                        (ago(hours=1), ago(hours=1), "Needs you"),
                                        (ago(hours=1, seconds=1), ago(hours=1, seconds=1), "Idle"),
                                        (None, ago(), "Idle")):
            with self.subTest(confirmed=confirmed):
                folder = member_folder(self, {}, [], needs_list(QUESTION), confirmed=confirmed)
                current = folder / "hosted-current.json"
                held = json.loads(current.read_text()) if current.exists() else {"sourceConfirmedAt": None}
                current.write_text(json.dumps({**held, "unread": "answered 403"}))
                drawn = ps.line(1, "Ready", ps.folder_facts(folder, live=False, copied=True, now=NOW), None, NOW)
                self.assertEqual(drawn["state"], state)
                self.assertEqual([mark for mark in drawn["marks"] if mark["kind"] == "page"],
                                 [{"kind": "page", "since": since, "why": "unread-copy: answered 403"}])

    def test_marks_keep_their_order_with_the_page_mark_last(self) -> None:
        self.assertEqual(ps.MARKS, ("listener", "stale", "quiet", "page", "unfound", "unlisted"))

    def test_a_live_record_with_a_week_old_entry_and_no_wait_is_quiet_and_one_waiting_is_not(self) -> None:
        journal = [{"kind": "lane.assigned", "at": ago(hours=7)}]
        drawn, _ = read_record({}, journal, needs_list())
        self.assertEqual(drawn["marks"], [{"kind": "quiet", "since": ago(hours=7)}])
        drawn, _ = read_record({"lanes": [lane("lane-1", "waiting", "Finance")]}, journal, needs_list())
        self.assertEqual(drawn["marks"], [])

    def test_a_lane_s_run_going_here_keeps_its_line_building_and_not_quiet_while_it_gets_further(self) -> None:
        start = {"id": 1, "kind": "lane.run.started", "at": ago(hours=8), "lane": "lane-1", "subject": "PH-1",
                 "data": {"run": "r1", "kind": "check", "head": "a" * 40, "total": 5}}
        end = {"id": 2, "kind": "lane.run.finished", "at": ago(hours=7), "subject": "PH-1", "answers": [1], "data": {}}
        file = {"version": "lane-run/1", "run": "r1", "total": 5, "done": 0, "results": [], "advancedAt": ago(minutes=1)}

        def read(journal: list, **changes) -> dict:
            folder = member_folder(self, {}, journal, needs_list())
            (folder / "lane-runs").mkdir()
            (folder / "lane-runs" / "PH-1.json").write_text(json.dumps({**file, **changes}))
            return ps.line(1, "Ready", ps.folder_facts(folder, live=True, now=NOW), None, NOW)
        quiet = {"kind": "quiet", "since": ago(hours=8)}
        self.assertEqual([read([start])[name] for name in ("state", "marks")], ["Building", []])
        # One that hasn't got further for over six hours is quiet, since it last did.
        self.assertEqual(read([start], advancedAt=ago(hours=7))["marks"], [{"kind": "quiet", "since": ago(hours=7)}])
        # Only a failed check is counted failed, not one skipped for it.
        results = [{"check": name, "result": name} for name in ("passed", "failed", "skipped")]
        folder = member_folder(self, {}, [start])
        (folder / "lane-runs").mkdir()
        (folder / "lane-runs" / "PH-1.json").write_text(json.dumps({**file, "done": 3, "results": results}))
        self.assertEqual(ps.runs_going(folder, [start]), [{"story": "PH-1", "kind": "check", "total": 5, "done": 3, "failed": 1}])
        # Once the delivery closed, a run nothing answered is no news of it.
        closed = member_folder(self, {}, [start, {"id": 2, "kind": "delivery.closed", "at": ago(hours=7), "data": {}}])
        (folder / "lane-runs").rename(closed / "lane-runs")
        found = ps.folder_facts(closed, live=True, now=NOW)
        self.assertEqual((found["closed"], found["building"], "advancedAt" in found), (True, False, False))
        # A file of another run, of another version, of a run that ended or of one its entry ended says nothing.
        for name, journal, changes, since in (("another run", [start], {"run": "r0"}, 8), ("version", [start], {"version": "lane-run/2"}, 8),
                                              ("ended", [start], {"finishedAt": ago(minutes=1)}, 8), ("answered", [start, end], {}, 7)):
            with self.subTest(name):
                drawn = read(journal, **changes)
                self.assertEqual((drawn["state"], drawn["marks"]), ("Idle", [{**quiet, "since": ago(hours=since)}]))


class RecordFactsTests(unittest.TestCase):
    def test_what_a_record_holds(self) -> None:
        # As the store writes it: a story handed to the queue leaves the planned list.
        state = {"finish": [], "meta": {"integration": {"base": "integration-PH-1"}},
                 "planned": [{"subject": "PH-3", "stage": "settled"}, {"subject": "PH-5", "stage": "planned"}],
                 "queue": [{"subject": "PH-2", "stage": "merged"}, {"subject": "PH-4", "stage": "checking"}],
                 "lanes": [lane("lane-1", "waiting", "PH-5"), lane("lane-2", "blocked", "Finance", ago(hours=2))]}
        journal = [{"kind": "lane.assigned", "at": ago(hours=3)}, {"kind": "candidate.handed", "at": ago(hours=2)}]
        needs = needs_list(QUESTION, LISTENER, {"text": "Accept PH-4's hand-off.", "kind": "handoff", "who": "lead"})
        found = ps.record_facts(state, journal, needs, live=True)
        self.assertEqual(found, {"live": True, "closed": False, "finishMet": True,
                                 "needs": [{"text": "Answer lane-1's question.", "kind": "question",
                                            "since": ago(hours=2), "waitingOn": "operator"}],
                                 "listener": True, "lastEntry": ago(hours=2), "listAt": ago(minutes=2), "readAt": None,
                                 "stops": [2, 4], "queued": True, "review": False, "building": False,
                                 "waits": [{"party": "Finance", "since": ago(hours=2)}],
                                 "releaseWaits": [], "landed": [], "integration": "integration-PH-1"})

    def test_a_landing_counts_until_a_story_merges_after_it_in_the_records_own_order(self) -> None:
        def landed(*kinds: tuple[str, str | None]) -> list[str]:
            # The times run backwards: entries from two machines are in the record's order, not their clocks'.
            journal = [{"id": n, "kind": kind, "at": ago(hours=n), "data": {"target": target, "head": "a" * 40}}
                       for n, (kind, target) in enumerate(kinds, start=1)]
            return ps.record_facts({}, journal, None, live=False)["landed"]
        merged, closed = ("candidate.merged", None), ("delivery.closed", None)
        self.assertEqual(landed(merged, closed), [])
        self.assertEqual(landed(merged, closed, ("integration.landed", "main")), ["main"])
        self.assertEqual(landed(merged, ("integration.landed", "dev-alt-3"), ("integration.landed", "main"), closed),
                         ["dev-alt-3", "main"])
        # Reopened: a story merged after the landing hasn't landed, until the delivery lands again.
        again = (merged, closed, ("integration.landed", "main"), merged, closed)
        self.assertEqual(landed(*again), [])
        self.assertEqual(landed(*again, ("integration.landed", "main")), ["main"])
        for data in (None, {}, {"target": 5}, {"target": ""}):
            self.assertEqual(ps.record_facts({}, [{"kind": "integration.landed", "data": data}], None, live=True)["landed"], [])

    def test_a_queue_holding_only_landed_or_stopped_candidates_is_not_merging(self) -> None:
        state = {"planned": [{"subject": "PH-1", "stage": "building"}],
                 "queue": [{"subject": "PH-2", "stage": "merged"}, {"subject": "PH-3", "stage": "stopped"},
                           {"subject": "PH-4", "stage": "queued", "pending": True}]}
        found = ps.record_facts(state, [], None, live=True)
        # A candidate waiting on the lead's acceptance isn't in the queue's flight.
        self.assertFalse(found["queued"])
        self.assertEqual((found["needs"], found["lastEntry"], found["listAt"]), ([], None, None))
        # PH-1 planned, PH-2 landed, PH-4 handed and pending: 1 of 3; the stopped PH-3 isn't a stop.
        self.assertEqual(found["stops"], [1, 3])

    def test_stops_count_every_story_whether_planned_queued_or_landed(self) -> None:
        state = {"planned": [{"subject": f"PH-{n}", "stage": "building"} for n in (5, 6, 7)],
                 "queue": [{"subject": "PH-1", "stage": "merged"}, {"subject": "PH-2", "stage": "merged"},
                           {"subject": "PH-3", "stage": "checking"}, {"subject": "PH-4", "stage": "queued"}]}
        self.assertEqual(ps.record_facts(state, [], None, live=True)["stops"], [2, 7])
        everything = {"planned": [], "queue": [{"subject": "PH-1", "stage": "merged"},
                                               {"subject": "PH-2", "stage": "checking"}]}
        self.assertEqual(ps.record_facts(everything, [], None, live=True)["stops"], [1, 2])
        # A stopped candidate handed again is one story.
        again = {"planned": [{"subject": "PH-1", "stage": "building"}],
                 "queue": [{"subject": "PH-1", "stage": "stopped"}, {"subject": "PH-1", "stage": "queued"}]}
        self.assertEqual(ps.record_facts(again, [], None, live=True)["stops"], [0, 1])

    def test_every_in_flight_stage_is_merging(self) -> None:
        for stage in ("queued", "syncing", "synced", "checking", "checked", "merging"):
            with self.subTest(stage=stage):
                found = ps.record_facts({"queue": [{"subject": "PH-1", "stage": stage}]}, [], None, live=True)
                self.assertTrue(found["queued"])

    def test_a_hosted_copy_says_when_it_was_read(self) -> None:
        self.assertEqual(ps.record_facts({}, [], None, live=False, read=ago(hours=2))["readAt"], ago(hours=2))


class ProgramStateTests(unittest.TestCase):
    """The canvas's four boards, as text, and the precedence between program states."""

    def program(self, *lines: dict) -> dict:
        return ps.program_state(list(lines))

    def test_the_drafting_board(self) -> None:
        said = self.program(line(1, "Planning"), line(2, "Proposed"), line(3, "Proposed"), line(4, "Proposed"))
        self.assertEqual(said, {"state": "Drafting", "headline": "Planning line 1.", "note": None})

    def test_the_underway_needs_you_board(self) -> None:
        said = self.program(line(1, found=facts(closed=True), release=OPEN_ONLY),
                            line(2, found=facts(stops=(5, 7), needs=["Accept V-2's hand-off."])),
                            line(3, "Proposed"), line(4, "Proposed"))
        self.assertEqual(said, {"state": "Needs you", "headline": "Line 2 needs you: Accept V-2's hand-off.",
                                "note": None})
        first = line(1, found=facts(closed=True), release=OPEN_ONLY)
        self.assertEqual((first["state"], first["needs"], first["marks"]), ("Closed", [], []))

    def test_the_releasing_board_as_today(self) -> None:
        said = self.program(*(line(n, found=facts(live=False, closed=True), release=IN_QA) for n in (1, 2, 3)),
                            line(4, "Ready"))
        self.assertEqual(said, {"state": "Releasing", "headline": "3 lines closed; 3 in QA.", "note": None})

    def test_the_complete_board(self) -> None:
        said = self.program(*(line(n, found=facts(live=False, closed=True), release=ON_MAIN) for n in range(1, 5)))
        self.assertEqual(said, {"state": "Complete", "headline": "Delivered: 4 lines on main.", "note": None})

    def test_needs_you_over_releasing_and_underway_over_releasing(self) -> None:
        closed = line(1, found=facts(live=False, closed=True), release=IN_QA)
        asking = line(2, found=facts(live=False, needs=["Merge the ship PR."]))
        self.assertEqual(self.program(closed, asking)["state"], "Needs you")
        running = line(2, found=facts(stops=(1, 3)))
        self.assertEqual(self.program(closed, running),
                         {"state": "Underway", "headline": "Line 2 is running: 1 of 3 stops.", "note": None})

    def test_every_running_state_keeps_the_program_underway(self) -> None:
        closed = line(1, found=facts(live=False, closed=True), release=IN_QA)
        for found in (facts(), facts(waits=["Finance"]), facts(queued=True), facts(review=True),
                      facts(building=True)):
            running = line(2, found=found)
            with self.subTest(state=running["state"]):
                self.assertEqual(self.program(closed, running)["state"], "Underway")

    def test_underway_names_the_line_furthest_along(self) -> None:
        # By share of stops done: line 3 has done more, line 2 is further along.
        said = self.program(line(1, found=facts(stops=(2, 8))), line(2, found=facts(stops=(3, 4))),
                            line(3, found=facts(stops=(4, 9))))
        self.assertEqual(said["headline"], "Line 2 is running: 3 of 4 stops.")

    def test_needs_you_names_the_first_line_asking_and_its_first_item(self) -> None:
        said = self.program(line(1, "Ready"), line(2, found=facts(needs=["First thing.", "Second thing."])),
                            line(3, found=facts(needs=["Third line's thing."])))
        self.assertEqual(said["headline"], "Line 2 needs you: First thing.")

    def test_releasing_counts_lines_on_main_among_the_closed(self) -> None:
        said = self.program(line(1, found=facts(live=False, closed=True), release=ON_MAIN),
                            line(2, found=facts(live=False, closed=True)))
        self.assertEqual(said, {"state": "Releasing", "headline": "2 lines closed; 0 in QA.", "note": None})

    def test_a_stale_line_adds_a_note_and_never_takes_the_headline(self) -> None:
        said = self.program(line(1, found=facts(stops=(1, 2), listed=ago(minutes=61))), line(2, "Proposed"))
        self.assertEqual(said, {"state": "Underway", "headline": "Line 1 is running: 1 of 2 stops.",
                                "note": "Line 1 is out of date: nothing new from it for over an hour."})
        said = self.program(line(1, found=facts(listed=ago(hours=2))), line(2, found=facts(listed=ago(hours=3))))
        self.assertEqual(said["note"], "Lines 1 and 2 are out of date: nothing new from them for over an hour.")

    def test_ended_beside_closed_and_a_closed_line_merged_to_main(self) -> None:
        ended = line(1, found=facts(live=False, closed=True, met=False))
        closed = line(2, found=facts(live=False, closed=True))
        self.assertEqual((ended["state"], closed["state"]), ("Ended", "Closed"))
        self.assertEqual(self.program(ended, closed),
                         {"state": "Releasing", "headline": "2 lines closed; 0 in QA.", "note": None})
        on_main = line(1, found=facts(live=False, closed=True, met=False), release=ON_MAIN)
        self.assertEqual(on_main["state"], "On main")
        self.assertEqual(self.program(on_main, line(2, found=facts(live=False, closed=True), release=ON_MAIN)),
                         {"state": "Complete", "headline": "Delivered: 2 lines on main.", "note": None})

    def test_complete_says_how_many_ended(self) -> None:
        said = self.program(line(1, found=facts(live=False, closed=True), release=ON_MAIN),
                            line(2, found=facts(live=False, closed=True, met=False)),
                            line(3, found=facts(live=False, closed=True), release=ON_MAIN))
        self.assertEqual(said["headline"], "Delivered: 2 lines on main. 1 ended.")

    def test_a_live_record_beside_a_merged_ship_pull_request_is_running(self) -> None:
        running = line(1, found=facts(stops=(2, 3)), release=ON_MAIN)
        self.assertEqual(running["state"], "Idle")
        self.assertEqual(self.program(running, line(2, found=facts(live=False, closed=True), release=ON_MAIN))["state"],
                         "Underway")

    def test_drafting_names_the_first_line_not_yet_started_and_one_line_reads_singular(self) -> None:
        said = self.program(line(1, found=facts(live=False, closed=True), release=ON_MAIN), line(2, "Ready"),
                            line(3, "Proposed"))
        self.assertEqual(said["headline"], "Planning line 2.")
        said = self.program(line(1, found=facts(live=False, closed=True), release=IN_QA), line(2, "Ready"))
        self.assertEqual(said["headline"], "1 line closed; 1 in QA.")
        self.assertEqual(self.program(line(1, found=facts(live=False, closed=True), release=ON_MAIN))["headline"],
                         "Delivered: 1 line on main.")

    def test_a_program_with_no_lines_is_drafting(self) -> None:
        self.assertEqual(self.program(), {"state": "Drafting", "headline": "No lines yet.", "note": None})


class AttentionTests(unittest.TestCase):
    def test_closed_lines_are_counted_and_needs_come_in_line_order(self) -> None:
        lines = [line(1, found=facts(needs=["First."])), line(2, found=facts(live=False, closed=True)),
                 line(3, found=facts(needs=[{"text": "Third.", "kind": "drafts", "since": ago(hours=1)}])),
                 line(4, found=facts(live=False, closed=True, met=False)), line(5, "Proposed")]
        self.assertEqual(ps.closed_count(lines), [2, 5])
        self.assertEqual(ps.attention([lines[2], lines[0]])["needs"][0]["rows"], [3])
        self.assertEqual(ps.attention(lines)["needs"], [
            {"rows": [1], "text": "First.", "kind": "question", "since": None, "waitingOn": "operator"},
            {"rows": [3], "text": "Third.", "kind": "drafts", "since": ago(hours=1), "waitingOn": "operator"}])

    def test_a_closed_line_s_open_ship_pull_request_is_the_operator_s_to_merge(self) -> None:
        closed = line(1, found=facts(live=False, closed=True, needs=["Old."], listener=True,
                                     last=ago(hours=9), listed=ago(hours=3)), release=OPEN_ONLY)
        self.assertEqual((closed["state"], closed["needs"], closed["marks"]), ("Closed", [], []))
        self.assertEqual(ps.attention([closed]), {"needs": [{"rows": [1], "text": "Merge its ship pull request",
                                                             "kind": "shipPullRequest", "since": None,
                                                             "waitingOn": "operator"}],
                                                  "waiting": []})
        # A running line's open ship pull request is still the delivery's own.
        self.assertEqual(ps.attention([line(1, found=facts(), release=OPEN_ONLY)])["needs"], [])

    def test_ten_parties_across_thirty_lines_one_row_each_longest_first(self) -> None:
        lines = []
        for row in range(1, 31):
            party = f"Party {row % 10}"
            since = ago(hours=(row % 10) + 1, minutes=row)
            lines.append(line(row, found=facts(waits=[{"party": party, "since": since}])))
        waiting = ps.attention(lines)["waiting"]
        self.assertEqual(len(waiting), 10)
        self.assertEqual([row["party"] for row in waiting], [f"Party {n}" for n in (9, 8, 7, 6, 5, 4, 3, 2, 1, 0)])
        self.assertEqual(waiting[0], {"party": "Party 9", "rows": [9, 19, 29], "since": ago(hours=10, minutes=29)})
        self.assertTrue(all(len(row["rows"]) == 3 for row in waiting))

    def test_each_half_holds_at_most_its_maximum_in_order(self) -> None:
        lines = [line(row, found=facts(needs=[f"Need {row}-{n}." for n in range(3)],
                                       waits=[{"party": f"Party {row}-{n}", "since": ago(hours=300 - row, minutes=n)}
                                              for n in range(3)]))
                 for row in range(1, 71)]
        said = ps.attention(lines)
        self.assertEqual((len(said["needs"]), len(said["waiting"])), (ps.MAX_ATTENTION, ps.MAX_ATTENTION))
        self.assertEqual([need["text"] for need in said["needs"][:4]], ["Need 1-0.", "Need 1-1.", "Need 1-2.", "Need 2-0."])
        self.assertEqual(said["needs"][-1]["text"], "Need 67-1.")
        self.assertEqual([row["party"] for row in said["waiting"][:2]], ["Party 1-2", "Party 1-1"])

    def test_a_party_with_no_since_comes_last(self) -> None:
        lines = [line(1, found=facts(waits=["Undated"])),
                 line(2, found=facts(waits=[{"party": "Dated", "since": ago(minutes=1)}]))]
        self.assertEqual([row["party"] for row in ps.attention(lines)["waiting"]], ["Dated", "Undated"])


def member(row: int, key: str, *, cut: str | None = None, depends=(), integration: str | None = "auto",
           state: str = "Closed") -> dict:
    return {"row": row, "key": key, "cutFrom": cut, "dependsOn": list(depends), "state": state,
            "integration": f"integration-{key}" if integration == "auto" else integration}


class StackingTests(unittest.TestCase):
    def stack(self, members: list[dict], check=lambda cut, branch: True) -> tuple[dict, list[str]]:
        return ps.stacking(members, default="main", check=check)

    def test_cut_from_names_a_line_by_its_integration_or_ship_branch(self) -> None:
        drawn, warnings = self.stack([
            member(1, "PH-1"), member(2, "PH-12", cut="ship/PH-1"), member(3, "PH-3", cut="integration-PH-12"),
            member(4, "PH-4", cut="ship/PH-12-main"), member(5, "PH-5", depends=(1, 4)),
            member(6, "PH-6", cut="main", depends=(1,))])
        # An empty Cut from, or one naming the default branch, is not stacked, whatever Depends on says.
        self.assertEqual(drawn, {1: {"from": None, "dashed": False}, 2: {"from": 1, "dashed": False},
                                 3: {"from": 2, "dashed": False}, 4: {"from": 2, "dashed": False},
                                 5: {"from": None, "dashed": False}, 6: {"from": None, "dashed": False}})
        self.assertEqual(warnings, [])

    def test_a_ship_branch_matches_its_own_key_only(self) -> None:
        drawn, _ = self.stack([member(1, "SHFT-775"), member(2, "SHFT-7750"),
                               member(3, "SHFT-9", cut="ship/SHFT-7750-dev-alt-8"),
                               member(4, "SHFT-10", cut="ship/SHFT-775")])
        self.assertEqual((drawn[3]["from"], drawn[4]["from"]), (2, 1))

    def test_table_order_unlike_cut_order(self) -> None:
        drawn, warnings = self.stack([member(1, "PH-1"), member(2, "PH-2", cut="integration-PH-3"),
                                      member(3, "PH-3", cut="integration-PH-1")])
        self.assertEqual(([drawn[n]["from"] for n in (1, 2, 3)], warnings), ([None, 3, 1], []))

    def test_an_unknown_branch_its_own_branch_and_a_cycle_are_drawn_from_the_default_branch(self) -> None:
        drawn, warnings = self.stack([
            member(1, "PH-1", cut="feature/elsewhere"), member(2, "PH-2", cut="ship/PH-2-main"),
            member(3, "PH-3", cut="integration-PH-4"), member(4, "PH-4", cut="integration-PH-3"),
            member(5, "PH-5", cut="integration-PH-4")])
        self.assertEqual([drawn[n]["from"] for n in range(1, 6)], [None, None, None, None, 4])
        self.assertEqual(warnings, [
            "row 1's Cut from, feature/elsewhere, names no line's branch and not main, so it is drawn from main",
            "row 2's Cut from, ship/PH-2-main, names its own branch, so it is drawn from main",
            "rows 3 and 4 name each other's branches in Cut from, a cycle, so they are drawn from main"])

    def test_a_branch_that_shares_no_work_is_drawn_as_written_with_a_warning(self) -> None:
        asked = []

        def check(cut: str, branch: str) -> bool | None:
            asked.append((cut, branch))
            return cut != "integration-PH-1"
        drawn, warnings = self.stack([member(1, "PH-1"), member(2, "PH-2", cut="integration-PH-1"),
                                      member(3, "PH-3", cut="integration-PH-2")], check)
        self.assertEqual((drawn[2]["from"], drawn[3]["from"]), (1, 2))
        self.assertEqual(warnings, ["row 2 shares no work with integration-PH-1, which its Cut from names: its "
                                    "integration branch was cut from main's history, so check its Cut from"])
        self.assertEqual(asked, [("integration-PH-1", "integration-PH-2"), ("integration-PH-2", "integration-PH-3")])

    def test_the_check_is_skipped_once_the_parent_is_on_main_and_when_it_cannot_tell(self) -> None:
        asked = []

        def check(cut: str, branch: str) -> bool | None:
            asked.append(cut)
            return None
        drawn, warnings = self.stack([member(1, "PH-1", state="On main"), member(2, "PH-2", cut="ship/PH-1-main"),
                                      member(3, "PH-3", cut="integration-PH-2")], check)
        self.assertEqual((drawn[2]["from"], warnings, asked), (1, [], ["integration-PH-2"]))

    def test_a_line_with_no_integration_branch_yet_is_dashed(self) -> None:
        asked = []
        drawn, warnings = self.stack([
            member(1, "PH-1"), member(2, "PH-2", integration=None, cut="integration-PH-1"),
            member(3, "PH-3", integration=None, depends=(1, 2)), member(4, None, integration=None, state="Proposed"),
            member(5, "PH-5", integration=None), member(6, "PH-6", integration=None, cut="main", depends=(1,))],
            lambda cut, branch: asked.append(cut) or True)
        # Row 6 names the default branch: drawn from it, not off its dependency.
        self.assertEqual(drawn, {1: {"from": None, "dashed": False}, 2: {"from": 1, "dashed": True},
                                 3: {"from": 2, "dashed": True}, 4: {"from": None, "dashed": True},
                                 5: {"from": None, "dashed": True}, 6: {"from": None, "dashed": True}})
        self.assertEqual((warnings, asked), ([], []))


def git(cwd: Path, *argv: str) -> str:
    return subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class AdminChainTests(unittest.TestCase):
    """A fixture repository built like the admin data layer's branches: 7683's ship branch for main merges main into
    its integration branch, 7691 is cut from that ship branch, 7750 from 7691's integration branch and 7807 from
    7750's, plus a branch cut from main that a Cut from wrongly names."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="program-state-"))
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", str(cls.tmp)], check=False)
        origin, work = cls.tmp / "origin.git", cls.tmp / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        quieten(origin)
        subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
        quieten(work)
        for name, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
            git(work, "config", name, value)
        cls.work = work

        def commit(message: str) -> None:
            (work / "log.txt").open("a").write(message + "\n")
            git(work, "add", "log.txt")
            git(work, "commit", "-q", "-m", message)
        commit("main")
        git(work, "checkout", "-q", "-b", "integration-SHFT-7683")
        commit("7683 work")
        git(work, "checkout", "-q", "main")
        commit("main moves on")
        git(work, "checkout", "-q", "-b", "ship/SHFT-7683-main", "integration-SHFT-7683")
        git(work, "merge", "-q", "--no-edit", "-X", "theirs", "main")
        for key, base in (("7691", "ship/SHFT-7683-main"), ("7750", "integration-SHFT-7691"),
                          ("7807", "integration-SHFT-7750")):
            git(work, "checkout", "-q", "-b", f"integration-SHFT-{key}", base)
            commit(f"{key} work")
        git(work, "checkout", "-q", "-b", "integration-SHFT-9000", "main")
        commit("cut from main")
        git(work, "checkout", "-q", "--orphan", "integration-SHFT-9999")
        commit("no shared history")
        git(work, "checkout", "-q", "main")
        git(work, "push", "-q", "origin", "--all")
        cls.check = staticmethod(ps.git_check(work, "origin", "main"))

    def chain(self, on_main=()) -> list[dict]:
        rows = [member(1, "SHFT-7683"), member(2, "SHFT-7691", cut="ship/SHFT-7683-main"),
                member(3, "SHFT-7750", cut="integration-SHFT-7691"),
                member(4, "SHFT-7807", cut="integration-SHFT-7750")]
        for entry in rows:
            if entry["key"] in on_main:
                entry["state"] = "On main"
        return rows

    def test_the_chain_is_drawn_in_order_with_no_warning(self) -> None:
        drawn, warnings = ps.stacking(self.chain(), default="main", check=self.check)
        self.assertEqual([drawn[n]["from"] for n in (1, 2, 3, 4)], [None, 1, 2, 3])
        self.assertEqual(warnings, [])

    def test_the_same_once_its_first_two_lines_are_on_main(self) -> None:
        git(self.work, "checkout", "-q", "main")
        before = git(self.work, "rev-parse", "HEAD")
        self.addCleanup(lambda: (git(self.work, "push", "-q", "-f", "origin", f"{before}:refs/heads/main"),
                                 git(self.work, "reset", "-q", "--hard", before)))
        git(self.work, "merge", "-q", "--no-edit", "integration-SHFT-7691")
        git(self.work, "push", "-q", "origin", "main")
        # 7683 and 7691 are on main now: their checks are skipped; 7807's, off 7750, still runs and passes.
        self.assertTrue(self.check("integration-SHFT-7750", "integration-SHFT-7807"))
        drawn, warnings = ps.stacking(self.chain(on_main=("SHFT-7683", "SHFT-7691")), default="main",
                                      check=self.check)
        self.assertEqual(([drawn[n]["from"] for n in (1, 2, 3, 4)], warnings), ([None, 1, 2, 3], []))

    def test_the_git_check_tells_shared_work_from_none(self) -> None:
        self.assertTrue(self.check("ship/SHFT-7683-main", "integration-SHFT-7691"))
        self.assertTrue(self.check("integration-SHFT-7750", "integration-SHFT-7807"))
        # 9000 was cut from main: the 7750 branch it names shares only main's history with it.
        self.assertFalse(self.check("integration-SHFT-7750", "integration-SHFT-9000"))
        self.assertIsNone(self.check("integration-SHFT-1", "integration-SHFT-7807"))
        self.assertIs(self.check("integration-SHFT-7750", "integration-SHFT-9999"), False)
        drawn, warnings = ps.stacking([*self.chain(), member(5, "SHFT-9000", cut="integration-SHFT-7750")],
                                      default="main", check=self.check)
        self.assertEqual(drawn[5]["from"], 3)
        self.assertEqual(warnings, ["row 5 shares no work with integration-SHFT-7750, which its Cut from names: its "
                                    "integration branch was cut from main's history, so check its Cut from"])


class ProgramChanges(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        import contextlib
        import copy

        with patch.object(sys, "path", list(sys.path)):
            sys.path.insert(0, str(PRODUCT_ROOT / "skills/run-delivery/scripts"))
            import program_controls as pc
        self.pc = pc
        self.real_member = pc.Member
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.policy = dict(plan="docs/p.md", members={k: k + ".md" for k in ("A", "B")},
                           actions=["pause", "default"], expires=10**11)
        self.rows = [dict(key=k, plan=p, slug=k, revision="1", source="record", marks=[],
                          stage="running") for k, p in self.policy["members"].items()]
        self.complete, self.problems = True, []
        self.effects = []
        self.attempts = []
        self.grants = {"A", "B"}
        self.lost = False
        self.deadline = 10**11
        test = self

        class Member:
            def __init__(self, key, action, slots):
                self.key = key

            def inspect(self, program, row, held=None):
                if self.key not in test.grants:
                    return "Excluded", "Grant unavailable", None
                return "Eligible", "Pause new starts", "initial-" + self.key

            def receipt(self, token):
                return token in test.effects

            def apply(self, program, row, token, via, authorize):
                test.attempts.append(token)
                if test.lost == "refused":
                    raise pc.writer.Held("Before the write")
                if token not in test.effects:
                    with authorize(test.deadline):
                        if test.lost == "before":
                            raise OSError()
                        test.effects.append(token)
                        if test.lost == "crash":
                            raise SystemExit("interrupted after effect")
                        if test.lost:
                            raise OSError()
                return "Confirmed"

        for obj, attr, replacement in [
            (pc.writer, "locked", lambda key: contextlib.nullcontext(None)),
            (pc, "Member", Member), (pc, "private_root", lambda: self.directory),
            (pc, "authority", lambda name: copy.deepcopy(self.policy)),
            (pc, "observe", lambda grant: dict(complete=self.complete, problems=list(self.problems), members=copy.deepcopy(self.rows))),
            (pc.decisions, "terminal_identity", lambda: "terminal"),
            (pc.writer, "confirm", lambda prompt: None),
        ]:
            self.enterContext(patch.object(obj, attr, replacement))
        self.allow = contextlib.nullcontext

    def test_launch_allowances_reject_unmeasured_caps_and_hold_when_unavailable(self):
        for invalid in (dict(tokens=100), dict(money=10), dict(launches=10, concurrent=2, money=50),
                        dict(launches=True, concurrent=2), dict(launches=20, concurrent=0)):
            with self.assertRaisesRegex(self.pc.writer.Held, "Monitoring only"):
                self.pc.validate_budget(invalid)
        self.policy.update(budget=dict(launches=20, concurrent=2), actions=["budget", "inspect"])
        self.pc.validate_budget(self.policy["budget"])
        self.complete = False
        summary = self.pc.launch_text(self.pc.launch_summary("work", self.policy))
        self.assertIn("Shared launches held", summary)
        self.assertIn("Remaining credit unknown", summary)
        self.assertNotIn("launches left", summary)

    def change(self, action="pause", value=None):
        return self.pc.Change("work", action, value)

    def test_every_row_must_match_the_independent_roster(self):
        import copy
        original = copy.deepcopy(self.rows)
        for rows in (None, [], original[:1], original + [original[0]], original + [dict(original[0], key="C")],
                     [dict(original[0], plan="B.md"), dict(original[1], plan="A.md")],
                     [original[0], dict(original[1], marks=[dict(kind="unfound", reason="Missing record")])],
                     [original[0], dict(original[1], revision="")]):
            with self.subTest(rows=rows):
                self.rows = rows
                self.assertTrue(self.change().read()["restricted"])
        self.rows = original
        self.assertFalse(self.change().read()["restricted"])

    def test_only_an_explicitly_covered_planning_row_is_a_future_target(self):
        self.rows[0].update(key=None, stage="planning", source="preview")
        preview = lambda: self.change("default", "quality").read()
        self.assertEqual("Eligible", preview()["members"][0]["status"])
        self.assertFalse(preview()["restricted"])
        self.complete = False
        self.assertTrue(preview()["restricted"])
        self.complete = True
        self.problems = ["unresolved"]
        self.assertTrue(preview()["restricted"])
        self.problems = []
        self.rows[0]["plan"] = "unknown.md"
        self.assertTrue(preview()["restricted"])
        self.rows[0].update(plan="A.md", revision=None)
        self.assertTrue(preview()["restricted"])
        self.rows[0].update(key="A", revision="2", stage="ended", source="archive")
        self.assertEqual("Excluded", self.change().read()["members"][0]["status"])
        self.rows[0].update(stage="running", source="card")
        self.assertEqual("Unreachable", self.change().read()["members"][0]["status"])

    def test_drift_before_confirmation_is_atomic(self):
        import copy
        original = copy.deepcopy(self.rows)
        for drift in ("revision", "grant", "member", "unlisted", "incomplete"):
            self.complete = True
            self.rows = copy.deepcopy(original)
            self.grants.add("B")
            change = self.change()
            before = change.read()
            if drift == "revision":
                self.rows[1]["revision"] = "2"
            elif drift == "incomplete":
                self.complete = False
            elif drift == "unlisted":
                self.rows.append(dict(original[0], key="C", plan="C.md", marks=[dict(kind="unlisted", reason="new")]))
            elif drift == "grant":
                self.grants.remove("B")
            else:
                self.rows.pop()
            with self.assertRaises(self.pc.decisions.Refused):
                change.answer(1, before["revision"], "terminal", "pause")
            self.assertEqual([], self.effects)

    def test_lost_ack_resumes_only_current_granted_members(self):
        change = self.change()
        before = change.read()
        self.lost = True
        change.answer(1, before["revision"], "terminal", "pause")
        self.assertEqual(["initial-A"], self.effects)
        self.lost = False
        self.grants.remove("B")
        later = self.change()
        later.recover()
        self.assertEqual(["initial-A"], self.effects)
        self.assertEqual(["Confirmed", "Held"], [r["status"] for r in later.read()["members"]])
        self.grants.add("B")
        later.recover()
        later.recover()
        self.assertEqual(["initial-A", "initial-B"], self.effects)

    def test_elapsed_permission_during_membership_recheck_never_reaches_the_write(self):
        import contextlib
        from types import SimpleNamespace
        from unittest.mock import patch
        pc = self.pc
        coverage, persist = pc.coverage, pc.decisions.persist
        for phase in ("coverage", "save", "final coverage", "authorization"):
            for grant in ("member", "program"):
                with self.subTest(phase=phase, grant=grant), \
                     patch.object(pc, "private_root", return_value=self.directory / (phase + grant)):
                    self.attempts.clear()
                    self.effects.clear()
                    clock, saved = [100], []
                    self.deadline = 101 if grant == "member" else 200
                    self.policy["expires"] = 101 if grant == "program" else 200

                    def observe(rule):
                        result = coverage(rule)
                        if self.attempts and phase == ("final coverage" if saved else "coverage"):
                            clock[0] = 102
                        return result

                    def save(path, state):
                        persist(path, state)
                        if state["last"]["members"][0]["status"] == "Unknown":
                            saved.append(clock[0])
                            if phase == "save":
                                clock[0] = 102

                    @contextlib.contextmanager
                    def authorize():
                        if self.attempts and phase == "authorization":
                            clock[0] = 102
                        yield

                    change = self.change()
                    with patch.object(pc, "time", SimpleNamespace(time=lambda: clock[0])), \
                         patch.object(pc, "coverage", observe), patch.object(pc.decisions, "persist", save):
                        change.answer(1, change.read()["revision"], "dashboard", "pause", authorize=authorize)
                    self.assertEqual(102, clock[0])
                    self.assertEqual([] if phase == "coverage" else [100], saved)
                    self.assertEqual(["Held", "Accepted"], [m["status"] for m in change.read()["members"]])
                    self.assertFalse(self.effects)
                    self.deadline = self.policy["expires"] = 10**11
                    change.recover()
                    change.recover()
                    self.assertEqual(["initial-A", "initial-B"], self.effects)

    def test_drift_during_the_intent_flush_holds_only_previously_unattempted_work(self):
        from unittest.mock import patch
        pc = self.pc
        persist, coverage = pc.decisions.persist, pc.coverage
        for drift in ("revision", "unlisted", "authority", "last read"):
            for retry in (False, True):
                with self.subTest(drift=drift, retry=retry), \
                     patch.object(pc, "private_root", return_value=self.directory / (drift + str(retry))):
                    self.effects.clear()
                    change = self.change()
                    if retry:
                        self.lost = "before"
                        change.answer(1, change.read()["revision"], "session", "pause")
                        self.lost = False

                    intent_saved = False
                    def save(path, state):
                        nonlocal intent_saved
                        persist(path, state)
                        if state["last"]["members"][0]["status"] == "Unknown":
                            intent_saved = True
                            if drift == "revision":
                                self.rows[0]["revision"] = "changed"
                            elif drift == "unlisted":
                                self.complete = False
                            elif drift == "authority":
                                self.policy["owner"] = "different"

                    def observe(rule):
                        result = coverage(rule)
                        if intent_saved and drift == "last read":
                            self.policy["owner"] = "different"
                        return result

                    with patch.object(pc.decisions, "persist", save), patch.object(pc, "coverage", observe):
                        if retry:
                            change.recover()
                        else:
                            change.answer(1, change.read()["revision"], "session", "pause")
                    self.assertFalse(self.effects)
                    self.rows[0]["revision"] = "1"
                    self.complete = True
                    self.policy.pop("owner", None)
                    self.assertEqual("Unknown" if retry else "Held", change.read()["members"][0]["status"])
                    change.recover()
                    self.assertEqual(["initial-A", "initial-B"], self.effects)

    def test_failed_intent_replace_can_be_retired_but_never_clears_an_earlier_unknown(self):
        from unittest.mock import patch
        import json
        pc = self.pc
        self.policy["actions"].append("resume")
        replace = pc.os.replace
        for phase in ("before", "after"):
            for retry in (False, True):
                with self.subTest(phase=phase, retry=retry), \
                     patch.object(pc, "private_root", return_value=self.directory / (phase + str(retry))):
                    self.grants.add("B")
                    self.effects.clear()
                    change = self.change()
                    if retry:
                        self.lost = "before"
                        change.answer(1, change.read()["revision"], "session", "pause")
                        self.lost = False
                    target = 0 if retry else 1
                    seen = []

                    def interrupt(source, destination):
                        state = json.loads(Path(source).read_bytes())
                        if seen or state["last"]["members"][target]["status"] != "Unknown":
                            return replace(source, destination)
                        if phase == "after":
                            replace(source, destination)
                        seen.append(pc.decisions.saved(destination)["last"]["members"][target]["status"])
                        raise OSError("interrupted intent save")

                    with patch.object(pc.os, "replace", interrupt):
                        if retry:
                            change.recover()
                        else:
                            change.answer(1, change.read()["revision"], "session", "pause")
                    self.assertEqual(["Unknown" if retry or phase == "after" else "Accepted"], seen)
                    self.assertEqual("Unknown" if retry else "Held", change.read()["members"][target]["status"])
                    if retry:
                        self.assertFalse(self.effects)
                        with self.assertRaises(pc.writer.Held):
                            change.retire()
                        change.recover()
                        self.assertEqual(["initial-A", "initial-B"], self.effects)
                    else:
                        self.grants.remove("B")
                        change.recover()
                        self.assertEqual({"A": "Confirmed", "B": "Retired"}, change.retire())
                        self.assertEqual(["initial-A"], self.effects)
                        self.assertFalse(self.change("resume").read()["restricted"])

    def test_abrupt_loss_at_intent_replacement_preserves_the_actual_disk_state(self):
        from unittest.mock import patch
        import json
        pc = self.pc
        replace = pc.os.replace
        for after in (False, True):
            with self.subTest(after=after), patch.object(pc, "private_root", return_value=self.directory / str(after)):
                self.effects.clear()
                change = self.change()
                def interrupt(source, destination):
                    if json.loads(Path(source).read_bytes())["last"]["members"][0]["status"] == "Unknown":
                        if after:
                            replace(source, destination)
                        raise SystemExit("intent interrupted")
                    return replace(source, destination)

                with patch.object(pc.os, "replace", interrupt), self.assertRaisesRegex(SystemExit, "intent interrupted"):
                    change.answer(1, change.read()["revision"], "session", "pause")
                restored = self.change()
                self.assertEqual("Unknown" if after else "Accepted", restored.read()["members"][0]["status"])
                self.assertFalse(self.effects)
                if after:
                    with self.assertRaises(pc.writer.Held):
                        restored.retire()
                restored.recover()
                self.assertEqual(["initial-A", "initial-B"], self.effects)

    def test_abrupt_loss_after_effect_keeps_durable_unknown_until_original_receipt(self):
        self.lost = "crash"
        change = self.change()
        with self.assertRaisesRegex(SystemExit, "interrupted after effect"):
            change.answer(1, change.read()["revision"], "session", "pause")
        with self.pc.locked("work") as (_, state):
            self.assertTrue(state["pending"])
            self.assertEqual(["Unknown", "Accepted"], [m["status"] for m in state["last"]["members"]])
        self.assertEqual(["initial-A"], self.effects)
        self.lost = False
        later = self.change()
        later.recover()
        later.recover()
        self.assertEqual(["initial-A", "initial-B"], self.effects)
        self.assertEqual(self.effects, self.attempts)
        self.assertEqual(["Confirmed", "Confirmed"], [m["status"] for m in later.read()["members"]])

    def test_unknown_needs_original_receipt_or_unchanged_retry(self):
        change = self.change()
        self.lost = "before"
        change.answer(1, change.read()["revision"], "terminal", "pause")
        self.assertEqual([], self.effects)
        self.lost = False
        self.rows[0]["revision"] = "2"
        change.recover()
        self.assertEqual(["initial-B"], self.effects)
        self.assertEqual("Unknown", change.read()["members"][0]["status"])
        with self.assertRaises(self.pc.writer.Held):
            change.retire()
        self.rows[0]["revision"] = "1"
        self.lost = "refused"
        change.recover()
        self.assertEqual("Unknown", change.read()["members"][0]["status"])
        with self.assertRaises(self.pc.writer.Held):
            change.retire()
        self.lost = False
        change.recover()
        change.recover()
        self.assertEqual(["initial-B", "initial-A"], self.effects)

    def test_retiring_stale_rows_preserves_confirmed_pauses_across_renewal(self):
        self.policy["actions"].append("resume")
        self.policy["owner"] = "original"
        change = self.change()
        self.lost = True
        change.answer(1, change.read()["revision"], "terminal", "pause")
        self.lost = False
        self.rows[1]["revision"] = "2"
        change.recover()
        self.assertEqual(["Confirmed", "Held"], [m["status"] for m in change.read()["members"]])
        self.policy["owner"] = "new"
        with self.assertRaises(self.pc.writer.Held):
            change.recover()
        self.policy["members"]["C"] = "C.md"
        with self.assertRaises(self.pc.writer.Held):
            change.retire()
        del self.policy["members"]["C"]
        self.assertEqual({"A": "Confirmed", "B": "Retired"}, change.retire())
        self.assertEqual(["initial-A"], self.effects)
        self.assertFalse(self.change("resume").read()["restricted"])
        with self.assertRaises(self.pc.writer.Held):
            change.retire()

    def test_retirement_verifies_writer_batch_and_original_receipt_after_reenrollment(self):
        from unittest.mock import patch
        import copy
        pc = self.pc
        self.policy["owner"] = "original"
        change = self.change()
        self.lost = True
        change.answer(1, change.read()["revision"], "terminal", "pause")
        self.policy["owner"] = "renewed"
        with pc.locked("work") as (path, original):
            wrong = copy.deepcopy(original)
            wrong["last"]["source"]["writer"] = "other"
            pc.decisions.persist(path, wrong)
        with self.assertRaises(pc.writer.Held):
            change.retire()
        self.assertEqual(wrong, pc.decisions.saved(path))
        pc.decisions.persist(path, original)
        replacement = copy.deepcopy(original)
        replacement["last"]["revision"] = "another-batch"
        with patch.object(pc.writer, "confirm", side_effect=lambda _: pc.decisions.persist(path, replacement)):
            with self.assertRaises(pc.writer.Held):
                change.retire()
        self.assertEqual(replacement, pc.decisions.saved(path))
        pc.decisions.persist(path, original)
        with patch.object(pc.writer, "confirm", side_effect=lambda _: self.policy.update(owner="changed")):
            with self.assertRaises(pc.writer.Held):
                change.retire()
        self.assertEqual(original, pc.decisions.saved(path))
        self.assertEqual({"A": "Confirmed", "B": "Retired"}, change.retire())
        saved = pc.decisions.saved(path)
        self.assertFalse(saved["pending"])
        self.assertEqual("Partial", saved["retired"][original["last"]["revision"]]["receipt"]["status"])
        self.assertEqual(["initial-A"], self.effects)

    def test_two_previews_share_one_revision_even_for_different_defaults(self):
        self.rows[0].update(stage="planning", source="plan")
        left = self.change("default", "balanced")
        right = self.change("default", "quality")
        first, second = left.read(), right.read()
        left.answer(1, first["revision"], "terminal", "default")
        with self.assertRaises(self.pc.decisions.Refused):
            right.answer(1, second["revision"], "terminal", "default")
        self.assertEqual("balanced", self.change("default", "quality").read()["default"])

    def test_command_and_paired_default_race_at_one_revision(self):
        import concurrent.futures
        import threading
        self.rows[0].update(stage="planning", source="plan")
        tab = self.change("default", "quality")
        session = self.change("default", "balanced")
        revision = session.read()["revision"]
        with self.pc.decisions.QuestionDashboard(tab, 1) as server:
            code, request = server.begin()
            self.assertTrue(server.authorize_answer(code))
            grant = server.complete(code, request)
            body = {k: grant[k] for k in ("scope", "proof", "grant")}
            _, read = server.request("/read", dict(body, serial=1, edit=None))
            view = read["view"]
            answer = dict(body, serial=1, question=1, revision=view["revision"], choice="default",
                          confirmation=view["controls"]["default"])
            barrier = threading.Barrier(2)

            def terminal():
                barrier.wait(10)
                try:
                    session.answer(1, revision, "session", "default")
                except self.pc.decisions.Refused:
                    return 409
                return 200

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(terminal)
                barrier.wait(10)
                status, _ = server.request("/answer", answer)
                self.assertEqual([200, 409], sorted([status, result.result()]))
            self.assertEqual("quality" if status == 200 else "balanced", self.change().read()["default"])

    def test_revocation_while_waiting_for_the_confirmation_lock(self):
        import contextlib
        @contextlib.contextmanager
        def revoke():
            self.grants.remove("B")
            yield

        change = self.change()
        before = change.read()
        with self.assertRaises(self.pc.decisions.Refused):
            change.answer(1, before["revision"], "dashboard", "pause", authorize=revoke)
        self.assertEqual([], self.effects)
        self.assertFalse(list(self.directory.glob("*.json")))

    def test_recovery_does_not_extend_permission_or_membership(self):
        change = self.change()
        before = change.read()
        self.lost = True
        change.answer(1, before["revision"], "terminal", "pause")
        self.lost = False
        self.rows[1]["marks"] = [dict(kind="stale", reason="Expired report")]
        change.recover()
        self.assertEqual(["initial-A"], self.effects)
        self.rows[1]["marks"] = []
        self.policy["members"]["C"] = "C.md"
        self.rows.append(dict(self.rows[1], key="C", plan="C.md", slug="C"))
        with self.assertRaises(self.pc.writer.Held):
            change.recover()
        self.assertEqual(["initial-A"], self.effects)
        with self.assertRaises(self.pc.writer.Held):
            change.read()
        self.policy["members"].pop("C")
        self.assertEqual(["A", "B"], [m["key"] for m in change.read()["members"]])

    def test_viewer_scope_expiry_revocation_and_authorized_browser_confirmation(self):
        pc = self.pc
        now = [0]
        with pc.decisions.QuestionDashboard(self.change(), 1, clock=lambda: now[0]) as server:
            def tab(write):
                code, request = server.begin()
                self.assertTrue((server.authorize_answer if write else server.authorize)(code))
                grant = server.complete(code, request)
                body = {k: grant[k] for k in ("scope", "proof", "grant")}
                result, value = server.request("/read", dict(body, serial=1, edit=None))
                self.assertEqual(200, result)
                return body, value["view"]

            body, viewer = tab(False)
            self.assertFalse(viewer["controls"])
            self.assertEqual(403, server.request("/access", dict(body, scope="wrong"))[0])
            server.revoke()
            self.assertEqual(403, server.request("/access", body)[0])
            body, view = tab(True)
            now[0] += 301
            self.assertEqual(403, server.request("/access", body)[0])
            body, view = tab(True)
            self.assertEqual(self.change().read()["members"], view["members"])
            self.assertEqual([], self.effects)
            answer = dict(body, serial=1, question=1, choice="pause", revision=view["revision"],
                          confirmation=view["controls"]["pause"])
            self.assertEqual(200, server.request("/answer", answer)[0])
            self.assertEqual(403, server.request("/answer", answer)[0])
            self.assertEqual(["initial-A", "initial-B"], self.effects)

    def test_member_effect_uses_the_delivery_control_receipt_and_blocks_only_new_admission(self):
        import contextlib
        from unittest.mock import patch
        pc = self.pc
        row = self.rows[0]
        self.policy["actions"].extend(["resume", "limit"])
        data = dict(pin=dict(delivery="A", source=dict(delivery="first", record="A", identity="local",
                                                       plan=row["plan"]), rows={}, limit=5), requests={}, operations={},
                    programGrants={"work": dict(actions=["pause", "resume", "limit"], expires=10**11,
                                                scope=pc.registration_scope(self.policy))})
        context = dict(state=dict(planned=[], meta=dict(headline="Delivery A")))
        with patch.object(pc.writer, "locked", lambda key: contextlib.nullcontext(data)), \
             patch.object(pc.writer, "verified", return_value=context), \
             patch.object(pc.writer, "committing", return_value=contextlib.nullcontext()), \
             patch.object(pc.writer, "save") as save:
            member = self.real_member("A", "pause", None)
            with self.assertRaises(pc.writer.Held):
                member.inspect("work", row)
            row["slug"] = "first"
            with self.assertRaises(pc.writer.Held):
                member.inspect("work", dict(row, key="B"))
            self.assertEqual("Excluded", member.inspect("other", row)[0])
            pc.controls.admission(data, "story", starting=True)
            token = member.inspect("work", row)[2]
            permission = data["programGrants"]["work"]
            permission["expires"] = 0
            self.assertEqual("Excluded", member.inspect("work", row)[0])
            with self.assertRaises(pc.writer.Held):
                member.apply("work", row, token, "session", self.allow)
            save.assert_not_called()
            permission["expires"] = 10**11 + 1
            self.assertEqual(token, member.inspect("work", row)[2])
            self.policy["members"]["C"] = "new.md"
            self.assertEqual("Excluded", member.inspect("work", row)[0])
            self.policy["members"].pop("C")
            member.apply("work", row, token, "session", self.allow)
            self.assertTrue(member.receipt(token))
            with self.assertRaises(pc.writer.Held):
                pc.controls.admission(data, "story", starting=True)
            pc.controls.admission(data, "story")
            pc.controls.admission({}, "outside", starting=True)
            resume = self.real_member("A", "resume", None)
            resume.apply("work", row, resume.inspect("work", row)[2], "session", self.allow)
            pc.controls.admission(data, "story", starting=True)
            self.assertEqual(2, save.call_count)
            cap = self.real_member("A", "limit", 3)
            cap.apply("work", row, cap.inspect("work", row)[2], "session", self.allow)
            self.assertEqual(3, data["limit"])
            self.assertEqual("Already set", cap.inspect("work", row)[0])
            with self.assertRaises(pc.writer.Held):
                self.real_member("A", "limit", 6).inspect("work", row)
            self.assertEqual(3, save.call_count)

    def test_program_permission_and_member_expiry_at_commit_are_independent(self):
        from unittest.mock import patch
        import contextlib
        pc = self.pc
        self.policy["actions"].remove("pause")
        with self.assertRaises(pc.writer.Held):
            self.change().read()
        self.policy["actions"].extend(["pause", "resume"])
        records = {k: dict(pin=dict(delivery=k, source=dict(delivery=k, record=k, identity="local", plan=k+".md"),
                                    rows={}, limit=5), requests={}, operations={},
                           programGrants={"work": dict(actions=["pause", "resume"], expires=10**11,
                                                       scope=pc.registration_scope(self.policy))}) for k in ("A", "B")}
        @contextlib.contextmanager
        def expire(data, *args, **kwargs):
            if data is records["B"]:
                data["programGrants"]["work"]["expires"] = 1
            yield
        context = dict(state=dict(planned=[], meta=dict(headline="Delivery A")))
        with patch.object(pc, "Member", self.real_member), \
             patch.object(pc.writer, "locked", lambda key: contextlib.nullcontext(records[key])), \
             patch.object(pc.writer, "verified", return_value=context), \
             patch.object(pc.writer, "committing", expire), patch.object(pc.writer, "save") as save:
            for stage, source in (("planning", "plan"), ("running", "card"), ("closed", "archive")):
                original = self.rows[1].copy()
                self.rows[1].update(stage=stage, source=source)
                with pc.decisions.QuestionDashboard(self.change(), 1) as panel:
                    code, request = panel.begin()
                    self.assertTrue(panel.authorize_answer(code))
                    issued = panel.complete(code, request)
                    auth = {k: issued[k] for k in ("scope", "grant", "proof")}
                    view = panel.request("/read", dict(auth, serial=1, edit=None))[1]["view"]
                    body = dict(auth, serial=1, question=1, choice="pause", revision=view["revision"],
                                confirmation=view["controls"]["pause"])
                    admission = panel.admission
                    @contextlib.contextmanager
                    def started(body):
                        with admission(body):
                            self.rows[1] = original
                            yield
                    with patch.object(panel, "admission", started):
                        self.assertEqual(409, panel.request("/answer", body)[0])
                    self.assertEqual(403, panel.request("/answer", body)[0])
                    save.assert_not_called()
                    self.assertFalse(list(self.directory.glob("*.json")))
            change = self.change()
            change.answer(1, change.read()["revision"], "session", "pause")
            self.assertEqual(["Confirmed", "Held"], [m["status"] for m in change.read()["members"]])
            self.assertNotIn("controls", records["B"])
            records["B"]["programGrants"].clear()
            change.recover()
            save.assert_called_once_with(records["A"])
            self.assertEqual({"A": "Confirmed", "B": "Retired"}, change.retire())
            self.assertTrue(records["A"]["controls"]["*"]["paused"])
            resume = self.change("resume")
            resume.answer(1, resume.read()["revision"], "session", "resume")
            self.assertFalse(records["A"]["controls"]["*"]["paused"])
            self.assertNotIn("controls", records["B"])
            self.assertEqual(2, save.call_count)

    def test_future_default_only_reaches_selected_fresh_unpinned_delivery(self):
        from unittest.mock import patch
        self.rows[0].update(stage="planning", source="plan")
        change = self.change("default", "balanced")
        change.answer(1, change.read()["revision"], "session", "default")
        with patch.object(self.pc.writer.model, "registered_commit", return_value="trusted"), \
             patch.object(self.pc.writer.model, "registered_document", return_value={"work": self.policy}), \
             patch.object(self.pc, "authority_for_reader", return_value=self.policy):
            self.assertEqual("balanced", self.pc.future_default("A", "A.md"))
            self.assertIsNone(self.pc.future_default("B", "B.md"))
            self.rows[0]["revision"] = "2"
            self.assertIsNone(self.pc.future_default("A", "A.md"))
            self.rows[0]["revision"] = "1"
            self.rows[0]["marks"] = [dict(kind="unfound", reason="missing")]
            self.assertIsNone(self.pc.future_default("A", "A.md"))
            self.rows[0]["marks"] = []
            self.policy["owner"] = "new owner"
            self.assertIsNone(self.pc.future_default("A", "A.md"))
            self.assertIsNone(self.change().read()["default"])
            self.policy.pop("owner")
            self.policy["members"]["B"] = "new.md"
            self.assertIsNone(self.change().read()["default"])
            self.policy["members"]["B"] = "B.md"
            self.policy["actions"].remove("default")
            self.assertIsNone(self.pc.future_default("A", "A.md"))


if __name__ == "__main__":
    unittest.main()
