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

    def test_marks_keep_their_order_with_the_page_mark_last(self) -> None:
        self.assertEqual(ps.MARKS, ("listener", "stale", "quiet", "page"))

    def test_a_live_record_with_a_week_old_entry_and_no_wait_is_quiet_and_one_waiting_is_not(self) -> None:
        journal = [{"kind": "lane.assigned", "at": ago(hours=7)}]
        drawn, _ = read_record({}, journal, needs_list())
        self.assertEqual(drawn["marks"], [{"kind": "quiet", "since": ago(hours=7)}])
        drawn, _ = read_record({"lanes": [lane("lane-1", "waiting", "Finance")]}, journal, needs_list())
        self.assertEqual(drawn["marks"], [])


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
                                 "integration": "integration-PH-1"})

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


if __name__ == "__main__":
    unittest.main()
