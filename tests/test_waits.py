"""What everything waits on: the derivation, its sentences, and every view that prints them.

The waits are derived from the record alone, in-process, from the fixture record under ``tests/fixtures/waits/``
and copies changed one fact at a time. Each case proves the wait, and the event that frees it.
"""

from __future__ import annotations

import builtins
import copy
import datetime
import importlib.util
import inspect
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import agent_skills
from tests.delivery_views_fixtures import config
from tests.quiet_git import quieten


ROOT = Path(__file__).resolve().parents[1]
# The product under test: this repository, or the extracted release candidate that qualification puts first on the
# path, so its shipped scripts are the ones exercised.
PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
SKILL = PRODUCT_ROOT / "skills/orchestrate-work"
SCRIPTS = SKILL / "scripts"
WORDS = SKILL / "references/wait-words.json"
FIXTURE = ROOT / "tests/fixtures/waits/record.json"


def _load(name: str, path: Path):
    # Importing the skill's modules here must not leave bytecode beside them.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path.parent))
        sys.dont_write_bytecode = previous


state_tool = _load("delivery_state", SCRIPTS / "delivery_state.py")
render_state = _load("render_state", SCRIPTS / "render_state.py")
run_delivery = _load("run_delivery", PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py")
views = _load("delivery_views_render", PRODUCT_ROOT / "skills/delivery-views/scripts/render.py")


def record() -> dict:
    """A fresh copy of the fixture record: APP-1 in review in lane 2, holding skills/render.py; APP-2 planned after
    it in lane 1; APP-3 planned in lane 3, naming skills/render.py; APP-4 planned in lane 2. Lanes 1 and 3 are idle."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def planned(document: dict, subject: str) -> dict:
    return next(item for item in document["state"]["planned"] if item["subject"] == subject)


def merge(document: dict, subject: str) -> None:
    """The story leaves the planned work and lands through the queue, as the runner leaves it."""
    item = planned(document, subject)
    document["state"]["planned"].remove(item)
    document["state"]["queue"].append({
        "order": len(document["state"]["queue"]) + 1, "subject": subject, "title": item["title"], "lane": item["lane"],
        "stage": "merged", "head": "b" * 40, "syncedHead": None, "leadInputs": [], "reportedRounds": 2,
        "runId": None, "checks": [], **{name: item[name] for name in ("after", "files") if name in item}})


def queue(document: dict, subject: str, stage: str, **fields: object) -> None:
    item = planned(document, subject)
    document["state"]["planned"].remove(item)
    document["state"]["queue"].append({
        "order": len(document["state"]["queue"]) + 1, "subject": subject, "title": item["title"], "lane": item["lane"],
        "stage": stage, "head": "b" * 40, "syncedHead": None, "leadInputs": [], "reportedRounds": 2,
        "runId": None, "checks": [], **{name: item[name] for name in ("after", "files") if name in item}, **fields})


def journal(document: dict, kind: str, subject: str, data: dict | None = None, lane: str | None = None) -> dict:
    entry = {"id": len(document["journal"]) + 1, "at": f"2026-11-17T12:{len(document['journal']):02d}:00Z",
             "kind": kind, "lane": lane, "subject": subject, "data": data or {}}
    document["journal"].append(entry)
    return entry


def row(document: dict, lane: str) -> dict:
    return next(entry for entry in document["state"]["lanes"] if entry["id"] == lane)


def of(document: dict, subject: str, **given) -> list[dict]:
    return [wait for wait in state_tool.waits(document, **given) if wait["subject"] == subject]


def shape(waits: list[dict]) -> list[tuple]:
    return [(wait["cause"], wait["on"]) for wait in waits]


class FixtureTests(unittest.TestCase):
    def test_the_fixture_is_a_record_the_state_tool_accepts(self) -> None:
        self.assertEqual(state_tool.state_errors(record()["state"]), [])


class OrderTests(unittest.TestCase):
    """c1: a planned story whose after keys have not all landed says which it waits on, and where that one stands."""

    def test_a_story_ordered_after_one_in_review_names_it_and_its_round_and_needs_no_one(self) -> None:
        [wait] = of(record(), "APP-2")
        self.assertEqual({key: wait[key] for key in ("on", "cause", "stage", "frees", "needsSomeone")},
                         {"on": "APP-1", "cause": "order", "stage": "review", "frees": "landed", "needsSomeone": False})
        self.assertEqual(wait["words"], "Waits for APP-1 to land. It is in review, round 2.")
        self.assertNotIn("since", wait)

    def test_the_wait_ends_when_the_story_it_names_merges(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertEqual(of(document, "APP-2"), [])

    def test_the_wait_ends_when_the_story_it_names_settles_instead(self) -> None:
        document = record()
        planned(document, "APP-1")["stage"] = "settled"
        self.assertEqual(of(document, "APP-2"), [])

    def test_with_two_after_keys_landing_the_first_leaves_one_wait_on_the_second(self) -> None:
        document = record()
        planned(document, "APP-2")["after"] = ["APP-1", "APP-4"]
        self.assertEqual(shape(of(document, "APP-2")), [("order", "APP-1"), ("order", "APP-4")])
        merge(document, "APP-1")
        [wait] = of(document, "APP-2")
        self.assertEqual((wait["on"], wait["stage"], wait["words"]),
                         ("APP-4", "planned", "Waits for APP-4 to land. It hasn't started."))

    def test_the_sentence_says_where_the_story_stands_in_the_queue(self) -> None:
        document = record()
        planned(document, "APP-1")["noChange"] = {"evidence": "the criteria hold", "baseHead": "a" * 40,
                                                  "handedAt": "2026-11-17T11:40:00Z"}
        [wait] = of(document, "APP-2")
        self.assertEqual(wait["words"], "Waits for APP-1 to land. It waits for the lead to accept it.")
        for stage, fields, said in (("queued", {"pending": True}, "It waits for the lead to accept it."),
                                    ("queued", {}, "It is in the queue."),
                                    ("checking", {}, "It is being checked."),
                                    ("stopped", {}, "It was stopped.")):
            with self.subTest(stage=stage, fields=fields):
                document = record()
                queue(document, "APP-1", stage, **fields)
                [wait] = of(document, "APP-2")
                self.assertEqual((wait["stage"], wait["words"]), (stage, f"Waits for APP-1 to land. {said}"))

    def test_a_story_already_started_waits_on_nothing(self) -> None:
        document = record()
        planned(document, "APP-2")["stage"] = "building"
        self.assertEqual(of(document, "APP-2"), [])

    def test_a_story_without_after_or_files_gets_no_order_or_files_wait_and_no_error(self) -> None:
        document = record()
        for subject in ("APP-2", "APP-3"):
            planned(document, subject).pop("after", None)
            planned(document, subject).pop("files", None)
        self.assertEqual([wait for wait in state_tool.waits(document) if wait["cause"] in ("order", "files")], [])


class QueuedTests(unittest.TestCase):
    """An assignment the lead queued on a blocker: the story waits for that blocker's merge on the lane it names, in
    place of its order wait on it, until the assignment is given or withdrawn."""

    def queued(self, document: dict, subject: str = "APP-2", after: str = "APP-1", lane: str = "lane-1") -> dict:
        return journal(document, "assignment.queued", subject, {"lane": lane, "title": lane, "after": after}, lane=lane)

    def test_a_queued_story_waits_on_its_blocker_s_merge_on_its_lane_in_place_of_its_order(self) -> None:
        document = record()
        entry = self.queued(document)
        [wait] = of(document, "APP-2")
        self.assertEqual({key: wait[key] for key in ("on", "cause", "stage", "frees", "needsSomeone", "since")},
                         {"on": "APP-1", "cause": "queued", "stage": "review", "frees": "landed", "needsSomeone": False,
                          "since": entry["at"]})
        self.assertEqual(wait["words"], "Starts on Lane 1 when APP-1 merges.")
        # The idle lane it is queued on says what its next story waits for, and draws no blocker pill for it.
        [lane] = of(document, "lane-1")
        self.assertEqual((lane["cause"], lane["on"], lane["words"]),
                         ("queued", "APP-2", "Lane 1 is next on APP-2, which starts on it when APP-1 merges."))
        self.assertNotIn("blocker", lane)

    def test_queued_on_another_lane_its_planned_lane_says_nothing_of_it(self) -> None:
        document = record()
        self.queued(document, lane="lane-3")
        self.assertEqual(shape(of(document, "APP-2")), [("queued", "APP-1")])
        self.assertEqual(of(document, "APP-2")[0]["words"], "Starts on Lane 3 when APP-1 merges.")
        self.assertEqual(of(document, "lane-1"), [])

    def test_its_other_after_keys_still_wait_by_order(self) -> None:
        document = record()
        planned(document, "APP-2")["after"] = ["APP-1", "APP-4"]
        self.queued(document)
        self.assertEqual(shape(of(document, "APP-2")), [("queued", "APP-1"), ("order", "APP-4")])

    def test_it_still_waits_once_the_blocker_merged_until_the_assignment_is_given(self) -> None:
        document = record()
        self.queued(document)
        merge(document, "APP-1")
        self.assertEqual(shape(of(document, "APP-2")), [("queued", "APP-1")])
        self.assertNotIn("APP-2", [item["subject"] for item in state_tool.free_to_start(document, state_tool.waits(document))])
        journal(document, "lane.assigned", "APP-2", {"title": "lane-1", "base": "c" * 40}, lane="lane-1")
        self.assertEqual(of(document, "APP-2"), [])

    def test_a_pending_assignment_ends_at_an_assignment_or_a_withdrawal_and_the_latest_queued_one_stands(self) -> None:
        document = record()
        self.assertEqual(state_tool.pending_assignments(document), {})
        first = self.queued(document)
        self.assertEqual(state_tool.pending_assignments(document), {"APP-2": first})
        later = self.queued(document, after="APP-4", lane="lane-2")
        self.assertEqual(state_tool.pending_assignments(document), {"APP-2": later})
        self.assertEqual(shape(of(document, "APP-2")), [("queued", "APP-4"), ("order", "APP-1")])
        journal(document, "assignment.withdrawn", "APP-2", lane="lane-2")
        self.assertEqual(state_tool.pending_assignments(document), {})
        self.assertEqual(shape(of(document, "APP-2")), [("order", "APP-1")])
        self.queued(document)
        journal(document, "lane.assigned", "APP-2", {"title": "lane-1"}, lane="lane-1")
        self.assertEqual(state_tool.pending_assignments(document), {})
        # Another story's assignment or withdrawal ends nothing.
        third = self.queued(document, subject="APP-3", after="APP-1", lane="lane-3")
        journal(document, "assignment.withdrawn", "APP-2", lane="lane-1")
        journal(document, "lane.assigned", "APP-4", {"title": "lane-2"}, lane="lane-2")
        self.assertEqual(state_tool.pending_assignments(document), {"APP-3": third})


class StrandedAssignmentTests(unittest.TestCase):
    """A queued assignment whose blocker closed without merging is one "Needs you" item; a blocker stopped or put back
    in the queue, or one completed with a merged row, leaves it waiting."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.c = SimpleNamespace(release=PRODUCT_ROOT, state=Path(folder.name),
                                 stories={key: {"title": key} for key in ("APP-1", "APP-2", "APP-3", "APP-4")})
        self.document = record()
        self.queued = journal(self.document, "assignment.queued", "APP-2",
                              {"lane": "lane-1", "title": "Lane 1", "after": "APP-1"}, lane="lane-1")

    def snapshot(self, **states: str) -> None:
        (self.c.state / "snapshots").mkdir(exist_ok=True)
        (self.c.state / "snapshots/tracker.json").write_text(json.dumps({
            "source": "tracker", "takenAt": "2026-12-20T00:00:00Z",
            "items": [{"subject": key, "state": state} for key, state in states.items()]}))

    def stranded(self) -> list[str]:
        return [key for key, _ in run_delivery.stranded_assignments(self.c, self.document)]

    def test_a_blocker_that_left_the_delivery_strands_it_once_as_one_item_holding_nothing(self) -> None:
        self.assertEqual(self.stranded(), [])
        del self.c.stories["APP-1"]
        self.assertEqual(self.stranded(), ["APP-2"])
        [item] = run_delivery.stranded_needs(self.c, self.document)
        self.assertEqual({name: item[name] for name in ("holding", "kind", "who", "subject", "lane", "fields", "source")},
                         {"holding": False, "kind": "assignmentStranded", "who": "lead", "subject": "APP-2",
                          "lane": "lane-1", "fields": {"on": "APP-1"},
                          "source": f"journal entry {self.queued['id']} (assignment.queued)"})
        self.assertEqual(item["text"], "APP-2 was to start on lane-1 when APP-1 merged, and APP-1 closed without merging")
        self.assertIn("lead-assign APP-2 --lane lane-1 --title 'Lane 1', or ", item["clears"])
        self.assertTrue(item["clears"].endswith("lead-assign APP-2 --withdraw"), item["clears"])
        # Withdrawn or assigned, it is gone.
        journal(self.document, "assignment.withdrawn", "APP-2", lane="lane-1")
        self.assertEqual(self.stranded(), [])

    def test_a_blocker_the_tracker_reads_canceled_or_completed_unmerged_strands_it_until_assigned(self) -> None:
        for state in ("canceled", "completed"):
            with self.subTest(state=state):
                self.snapshot(**{"APP-1": state})
                self.assertEqual(self.stranded(), ["APP-2"])
        journal(self.document, "lane.assigned", "APP-2", {"title": "APP-2"}, lane="lane-1")
        self.assertEqual(self.stranded(), [])

    def test_a_blocker_settled_with_no_change_strands_it(self) -> None:
        planned(self.document, "APP-1")["stage"] = "settled"
        self.assertEqual(self.stranded(), ["APP-2"])

    def test_a_blocker_stopped_put_back_or_completed_with_a_merged_row_leaves_it_waiting(self) -> None:
        self.snapshot(**{"APP-1": "started"})
        queue(self.document, "APP-1", "stopped")
        self.assertEqual(self.stranded(), [])
        self.document["state"]["queue"][-1]["stage"] = "queued"
        self.assertEqual(self.stranded(), [])
        self.document["state"]["queue"][-1]["stage"] = "merged"
        self.snapshot(**{"APP-1": "completed"})
        self.assertEqual(self.stranded(), [])


class FilesTests(unittest.TestCase):
    """c2: a planned story whose files another lane holds says which lane, and for which story."""

    def test_another_lanes_grant_and_its_unlanded_story_naming_the_file_give_a_wait_on_that_story(self) -> None:
        [wait] = of(record(), "APP-3")
        self.assertEqual({key: wait[key] for key in ("on", "cause", "stage", "frees", "needsSomeone")},
                         {"on": "APP-1", "cause": "files", "stage": "review", "frees": "landed", "needsSomeone": False})
        self.assertEqual(wait["words"], "Waits for APP-1 to land. Lane 2 holds skills/render.py for it.")

    def test_the_wait_ends_when_that_story_merges(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertEqual(of(document, "APP-3"), [])

    def test_the_wait_ends_when_the_lead_moves_the_file_to_the_storys_own_lane(self) -> None:
        document = record()
        ownership = document["state"]["laneOwnership"]
        ownership["lane-2"].remove("skills/render.py")
        ownership["lane-3"].append("skills/render.py")
        self.assertEqual(of(document, "APP-3"), [])

    def test_a_queued_story_still_holds_the_files_it_names_until_it_lands(self) -> None:
        document = record()
        queue(document, "APP-1", "checking")
        self.assertEqual(shape(of(document, "APP-3")), [("files", "APP-1")])

    def test_a_stopped_story_is_held_by_the_lane_it_is_now_assigned_to(self) -> None:
        document = record()
        queue(document, "APP-1", "stopped", assignedLane="lane-3")
        self.assertEqual(of(document, "APP-3"), [], "lane 3's own work holds nothing from lane 3")
        document = record()
        queue(document, "APP-1", "stopped", assignedLane="lane-1")
        document["state"]["laneOwnership"]["lane-1"].append("skills/render.py")
        row(document, "lane-1").update(state="blocked")
        [wait] = of(document, "APP-3")
        self.assertEqual((wait["on"], wait["needsSomeone"]), ("APP-1", True))
        self.assertEqual(wait["words"], "Waits for APP-1 to land. Lane 1 holds skills/render.py for it.")

    def test_a_grant_on_paths_the_story_does_not_name_gives_no_wait(self) -> None:
        document = record()
        planned(document, "APP-3")["files"] = ["skills/peers.py", "skills/other.py"]
        self.assertEqual(of(document, "APP-3"), [])

    def test_a_grant_to_the_storys_own_lane_gives_no_wait(self) -> None:
        document = record()
        planned(document, "APP-4")["files"] = ["skills/render.py"]
        self.assertEqual(of(document, "APP-4"), [])

    def test_a_grant_whose_story_naming_the_file_has_merged_gives_no_wait_though_it_still_stands(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertIn("skills/render.py", document["state"]["laneOwnership"]["lane-2"])
        self.assertEqual(of(document, "APP-3"), [])

    def test_a_region_grant_gives_no_wait(self) -> None:
        document = record()
        document["state"]["laneOwnership"]["lane-2"].remove("skills/render.py")
        document["state"]["laneRegions"] = [{"path": "skills/render.py", "lane": "lane-2", "start": 1, "end": 40,
                                             "baseHead": "a" * 40}]
        self.assertEqual(of(document, "APP-3"), [])

    def test_a_glob_grant_holds_the_files_under_it(self) -> None:
        document = record()
        planned(document, "APP-3")["files"] = ["skills/views/card.js"]
        [wait] = of(document, "APP-3")
        self.assertEqual(wait["words"], "Waits for APP-1 to land. Lane 2 holds skills/views/card.js for it.")

    def test_a_story_waiting_for_both_reasons_gives_both_in_the_tables_order(self) -> None:
        document = record()
        planned(document, "APP-3")["after"] = ["APP-4"]
        self.assertEqual(shape(of(document, "APP-3")), [("order", "APP-4"), ("files", "APP-1")])


class CarryTests(unittest.TestCase):
    """A story's `after` and `files` go with it into the queue at hand-off, by the forge's merge the reconcile sweep
    recovers, and back to the planned work on a rejection, so what waits on it still does until it lands."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        state = record()["state"]
        state["meta"]["handoffsNeedAcceptance"] = True
        (self.directory / state_tool.STATE_FILE).write_text(state_tool.dumps(state), encoding="utf-8")
        (self.directory / state_tool.JOURNAL_FILE).touch()

    def shown(self) -> dict:
        return {"state": state_tool.read_state(self.directory), "journal": state_tool.read_journal(self.directory)}

    def test_a_hand_off_carries_them_into_the_queue_and_a_rejection_carries_them_back(self) -> None:
        state_tool.handoff(self.directory, lane="lane-2", subject="APP-1", head="c" * 40, change_request="cr-1")
        [queued] = self.shown()["state"]["queue"]
        self.assertEqual((queued["subject"], queued["files"]), ("APP-1", ["skills/render.py", "skills/views/card.js"]))
        self.assertNotIn("after", queued)
        self.assertEqual(shape(of(self.shown(), "APP-3")), [("files", "APP-1")])
        state_tool.reject_handoff(self.directory, "APP-1", "not yet")
        back = planned(self.shown(), "APP-1")
        self.assertEqual(back["files"], ["skills/render.py", "skills/views/card.js"])
        self.assertEqual(shape(of(self.shown(), "APP-3")), [("files", "APP-1")])

    def test_a_planned_storys_after_rides_into_the_queue_too(self) -> None:
        state_tool.handoff(self.directory, lane="lane-1", subject="APP-2", head="c" * 40, change_request="cr-2")
        queued = next(item for item in self.shown()["state"]["queue"] if item["subject"] == "APP-2")
        self.assertEqual((queued["after"], queued["files"]), (["APP-1"], ["skills/waits.py"]))

    def test_a_merge_the_sweep_recovers_carries_them_into_the_queue(self) -> None:
        state = record()["state"]
        snapshot = {"source": "forge", "items": [{"subject": "APP-1", "state": "merged", "head": "c" * 40}]}
        lead = state_tool._plan(state, [snapshot], [])[0]
        queued = next(item for item in lead["queue"] if item["subject"] == "APP-1")
        self.assertEqual(queued["files"], ["skills/render.py", "skills/views/card.js"])


class HeldTests(unittest.TestCase):
    """c3: the lead can record why a story waits, and the reason is shown with it."""

    def test_a_hold_gives_a_held_wait_with_the_leads_text_and_since_when(self) -> None:
        document = record()
        held = journal(document, "story.held", "APP-4", {"text": "waits for the operator's call on the budget."})
        [wait] = of(document, "APP-4")
        self.assertEqual(wait, {"subject": "APP-4", "on": "lead", "cause": "held", "stage": "held", "frees": "assigned",
                                "since": held["at"], "needsSomeone": False,
                                "words": "Held by the lead: waits for the operator's call on the budget."})

    def test_assigning_the_story_ends_the_hold(self) -> None:
        document = record()
        journal(document, "story.held", "APP-4", {"text": "the budget"})
        journal(document, "lane.assigned", "APP-4", {"title": "Let a lane wait"}, lane="lane-2")
        self.assertEqual(of(document, "APP-4"), [])

    def test_clearing_the_hold_ends_it(self) -> None:
        document = record()
        journal(document, "story.held", "APP-4", {"text": "the budget"})
        journal(document, "story.unheld", "APP-4")
        self.assertEqual(of(document, "APP-4"), [])

    def test_a_held_story_with_an_unlanded_after_key_gives_both_in_the_tables_order(self) -> None:
        document = record()
        journal(document, "story.held", "APP-2", {"text": "the budget"})
        self.assertEqual(shape(of(document, "APP-2")), [("order", "APP-1"), ("held", "lead")])

    def test_the_standing_holds_each_name_their_party_held_cleared_and_held_again(self) -> None:
        """A hold names whom it waits on in `on`; the latest hold of a story is the one that stands, so a story held
        again carries the new hold's party, or none, and a cleared story stands on no hold."""
        document = record()
        journal(document, "story.held", "APP-4", {"text": "the budget", "on": "Legal"})
        journal(document, "story.held", "APP-3", {"text": "the budget", "on": "Legal"})
        journal(document, "story.unheld", "APP-3")
        journal(document, "story.held", "APP-2", {"text": "the budget"})
        again = journal(document, "story.held", "APP-4", {"text": "the budget, again", "on": "Finance"})
        holds = state_tool._holds(document["journal"])
        self.assertEqual({key: hold["data"].get("on") for key, hold in holds.items()}, {"APP-4": "Finance", "APP-2": None})
        self.assertEqual(holds["APP-4"]["id"], again["id"])
        journal(document, "story.held", "APP-4", {"text": "no one named"})
        self.assertNotIn("on", state_tool._holds(document["journal"])["APP-4"]["data"])

    def test_a_hold_naming_its_party_keeps_the_delivery_views_words(self) -> None:
        document = record()
        held = journal(document, "story.held", "APP-4", {"text": "the budget", "on": "Finance"})
        [wait] = of(document, "APP-4")
        self.assertEqual(wait, {"subject": "APP-4", "on": "lead", "cause": "held", "stage": "held", "frees": "assigned",
                                "since": held["at"], "needsSomeone": False, "words": "Held by the lead: the budget"})


class MergeHeldTests(unittest.TestCase):
    """`merge_held(journal)`, a public interface the operator-experience program's merge controls call: always a `set`,
    of the subjects standing merge waits hold."""

    def held(self, *entries: tuple) -> set:
        document = record()
        for kind, subject, data, *answers in entries:
            entry = journal(document, kind, subject, data)
            if answers:
                entry["answers"] = answers[0]
        found = state_tool.merge_held(document["journal"])
        self.assertIs(type(found), set)
        return found

    def test_no_waits_hold_nothing(self) -> None:
        self.assertEqual(self.held(), set())
        self.assertEqual(state_tool.merge_held([]), set())

    def test_a_story_wait_holds_its_story_and_its_clear_releases_it(self) -> None:
        wait = ("wait.named", "APP-2", {"on": "Finance", "text": "the budget", "holds": "merge"})
        self.assertEqual(self.held(wait), {"APP-2"})
        # The fixture numbers entries from 1 after record()'s own: the wait is the last but one.
        document = record()
        named = journal(document, *wait)
        journal(document, "wait.cleared", "APP-2", {"on": "Finance"})["answers"] = [named["id"]]
        self.assertEqual(state_tool.merge_held(document["journal"]), set())
        self.assertEqual(state_tool.standing_waits(document["journal"]), [])

    def test_an_approval_wait_holds_its_stories_or_every_subject_when_it_names_none(self) -> None:
        named = ("wait.named", None, {"on": "Legal", "text": "terms", "holds": "merge", "approval": "a1",
                                      "stories": ["APP-3", "APP-4"]})
        self.assertEqual(self.held(named), {"APP-3", "APP-4"})
        every = ("wait.named", None, {"on": "Legal", "text": "terms", "holds": "merge", "approval": "a1"})
        document = record()
        journal(document, *every)
        subjects = {entry["subject"] for entry in document["journal"] if entry.get("subject")}
        self.assertTrue(subjects, "the fixture's journal names no subject: the case would hold nothing")
        self.assertEqual(state_tool.merge_held(document["journal"]), subjects)
        journal(document, "candidate.handed", "APP-9", {})
        self.assertIn("APP-9", state_tool.merge_held(document["journal"]))
        self.assertTrue(state_tool.merge_holds_every(document["journal"]))
        self.assertFalse(state_tool.merge_holds_every(record()["journal"]))

    def test_a_release_wait_and_a_cleared_wait_hold_nothing(self) -> None:
        self.assertEqual(self.held(("wait.named", None, {"on": "Legal", "text": "terms", "holds": "release"})), set())
        document = record()
        named = journal(document, "wait.named", None, {"on": "Legal", "text": "terms", "holds": "merge", "approval": "a1"})
        journal(document, "wait.cleared", None, {"on": "Legal"})["answers"] = [named["id"]]
        self.assertEqual(state_tool.merge_held(document["journal"]), set())

    def test_an_entry_it_cannot_make_out_holds_nothing_and_never_raises(self) -> None:
        odd = [{"id": 1, "kind": "wait.named", "subject": "APP-2", "data": None},
               {"id": 2, "kind": "wait.named", "subject": 7, "data": {"holds": "merge"}},
               {"id": 3, "kind": "wait.named", "subject": None, "data": {"holds": "merge", "approval": "a", "stories": "APP-5"}},
               {"id": 4, "kind": "wait.cleared", "answers": None}]
        found = state_tool.merge_held(odd)
        self.assertIs(type(found), set)
        self.assertEqual(found, set())
        # An entry that raises as it is read: a clear whose answers aren't a list.
        raising = [{"id": 1, "kind": "wait.named", "subject": "APP-2", "data": {"holds": "merge"}},
                   {"id": 5, "kind": "wait.cleared", "answers": 5}]
        self.assertEqual(state_tool.merge_held(raising), set())
        self.assertIs(state_tool.merge_holds_every(raising), False)


class NeedsSomeoneTests(unittest.TestCase):
    """A wait needs someone only when what frees it does: it is stopped, blocked on the lead, or in "Needs you"."""

    def test_a_wait_on_a_stopped_story_needs_someone(self) -> None:
        document = record()
        queue(document, "APP-1", "stopped")
        self.assertEqual([wait["needsSomeone"] for wait in of(document, "APP-2")], [True])

    def test_a_wait_on_a_story_whose_lane_is_blocked_on_the_lead_needs_someone(self) -> None:
        for fields in ({"state": "blocked"}, {"waitingOn": "lead"}):
            with self.subTest(fields=fields):
                document = record()
                row(document, "lane-2").update(fields)
                self.assertEqual([wait["needsSomeone"] for wait in of(document, "APP-2")], [True])

    def test_a_wait_on_a_story_already_in_needs_you_needs_someone(self) -> None:
        self.assertEqual([wait["needsSomeone"] for wait in of(record(), "APP-2", needing={"APP-1"})], [True])

    def test_a_wait_on_a_moving_story_needs_no_one(self) -> None:
        for stage in ("queued", "checking", "merging"):
            with self.subTest(stage=stage):
                document = record()
                queue(document, "APP-1", stage)
                self.assertEqual([wait["needsSomeone"] for wait in of(document, "APP-2")], [False])


class LaneTests(unittest.TestCase):
    """c4: an idle lane whose next story waits is shown as waiting, for the same reason, not as stalled."""

    def test_an_idle_lane_waits_for_its_next_storys_reason(self) -> None:
        [wait] = of(record(), "lane-1")
        self.assertEqual({key: wait[key] for key in ("on", "cause", "stage", "frees", "needsSomeone")},
                         {"on": "APP-2", "cause": "order", "stage": "planned", "frees": "landed", "needsSomeone": False})
        self.assertEqual(wait["words"], "Lane 1 is next on APP-2, which waits for APP-1 to land.")
        [files] = of(record(), "lane-3")
        self.assertEqual(files["words"], "Lane 3 is next on APP-3, which waits for APP-1 to land. "
                                         "Lane 2 holds skills/render.py for it.")

    def test_an_idle_lanes_wait_names_its_blocker_for_a_card_to_draw(self) -> None:
        # The card groups a lane's waits by its next story: each names the story it waits on, that story's lane, whether the
        # blocker is in the merge queue, its phase in one word from the table, and the files a hold names.
        [order] = of(record(), "lane-1")
        self.assertEqual({key: order.get(key) for key in ("blocker", "onLane", "queued", "phase", "files")},
                         {"blocker": "APP-1", "onLane": "lane-2", "queued": False, "phase": "reviewing", "files": None})
        [files] = of(record(), "lane-3")
        self.assertEqual({key: files.get(key) for key in ("blocker", "onLane", "queued", "phase", "files")},
                         {"blocker": "APP-1", "onLane": "lane-2", "queued": False, "phase": "reviewing",
                          "files": ["skills/render.py"]})
        for stage, fields, queued, phase in (("queued", {}, True, "queued"), ("syncing", {}, True, "syncing"),
                                             ("checking", {}, True, "checking"),
                                             ("queued", {"pending": True}, False, "handed"),
                                             ("stopped", {}, False, "stopped")):
            with self.subTest(stage=stage, fields=fields):
                document = record()
                queue(document, "APP-1", stage, **fields)
                [wait] = of(document, "lane-1")
                self.assertEqual((wait["queued"], wait["phase"]), (queued, phase))
        document = record()
        planned(document, "APP-1")["stage"] = "building"
        [wait] = of(document, "lane-1")
        self.assertEqual(wait["phase"], "building")

    def test_a_lane_standing_handed_over_says_what_its_next_story_waits_on_as_an_idle_one_does(self) -> None:
        # A hand-off leaves the lane handed over until its story merges or the lead accepts it: it is free all the
        # same, and its next story waits for the same reasons.
        document = record()
        row(document, "lane-1")["state"] = "handed"
        [wait] = of(document, "lane-1")
        self.assertEqual((wait["cause"], wait["blocker"], wait["words"]),
                         ("order", "APP-1", "Lane 1 is next on APP-2, which waits for APP-1 to land."))

    def test_a_waiting_lane_with_no_story_of_its_own_left_says_only_what_it_waits_for(self) -> None:
        document = record()
        row(document, "lane-3").update(state="waiting", waitingOn="APP-1")
        merge(document, "APP-1")
        self.assertEqual(of(document, "lane-3"), [], "the landing it waited for is the end of the wait")
        document = record()
        planned(document, "APP-3")["lane"] = "lane-1"
        row(document, "lane-3").update(state="waiting", waitingOn="APP-1")
        [wait] = of(document, "lane-3")
        self.assertEqual((wait["cause"], wait["words"]), ("lane", "Lane 3 waits for APP-1 to land."))

    def test_a_lane_at_work_says_nothing_of_its_next_story(self) -> None:
        document = record()
        row(document, "lane-1")["state"] = "working"
        self.assertEqual(of(document, "lane-1"), [])

    def test_the_lanes_wait_ends_with_its_storys(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertEqual(of(document, "lane-1"), [])
        self.assertEqual(of(document, "lane-3"), [])

    def test_a_lane_whose_next_story_is_held_says_so(self) -> None:
        document = record()
        journal(document, "story.held", "APP-3", {"text": "the budget"})
        self.assertEqual([wait["words"] for wait in of(document, "lane-3")],
                         ["Lane 3 is next on APP-3, which waits for APP-1 to land. Lane 2 holds skills/render.py for it.",
                          "Lane 3 is next on APP-3, which the lead holds: the budget"])


class HoldingTests(unittest.TestCase):
    """On the thing that holds: who waits on it."""

    def test_the_story_others_wait_on_names_them_and_lanes_are_not_counted(self) -> None:
        document = record()
        self.assertEqual(state_tool.waited_on(document, state_tool.waits(document)),
                         [{"subject": "APP-1", "by": ["APP-2", "APP-3"], "words": "Waited on by APP-2 and APP-3."}])

    def test_a_hold_names_no_story_as_holding(self) -> None:
        document = record()
        merge(document, "APP-1")
        journal(document, "story.held", "APP-4", {"text": "the budget"})
        self.assertEqual(state_tool.waited_on(document, state_tool.waits(document)), [])


class FreeToStartTests(unittest.TestCase):
    """A planned story nothing holds any more, on an idle lane, is free to start."""

    def free(self, document: dict) -> list[str]:
        return [item["subject"] for item in state_tool.free_to_start(document, state_tool.waits(document))]

    def test_a_story_with_no_wait_left_on_an_idle_lane_is_free_to_start(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertEqual(state_tool.free_to_start(document, state_tool.waits(document)),
                         [{"subject": "APP-2", "lane": "lane-1", "words": "APP-2 is free to start. Lane 1 is idle."},
                          {"subject": "APP-3", "lane": "lane-3", "words": "APP-3 is free to start. Lane 3 is idle."}])

    def test_it_is_not_free_while_its_lane_is_busy_it_is_held_or_it_still_waits(self) -> None:
        document = record()
        self.assertEqual(self.free(document), [])  # each still waits
        merge(document, "APP-1")
        row(document, "lane-1")["state"] = "working"
        journal(document, "story.held", "APP-3", {"text": "the budget"})
        self.assertEqual(self.free(document), [])

    def test_a_story_whose_blockers_all_merged_is_one_item_until_it_is_assigned(self) -> None:
        # Decision 17: this is the story ready to start, with no item of its own beside it.
        document = record()
        self.assertNotIn("APP-2", self.free(document))  # its blocker hasn't merged
        merge(document, "APP-1")
        self.assertEqual(self.free(document).count("APP-2"), 1)
        row(document, "lane-1").update(state="assigned", focus="assigned APP-2")
        journal(document, "lane.assigned", "APP-2", {"title": "Waits"}, lane="lane-1")
        self.assertNotIn("APP-2", self.free(document))

    def test_the_idle_lane_an_acceptance_left_waiting_on_its_story_still_counts_as_idle(self) -> None:
        document = record()
        merge(document, "APP-1")
        row(document, "lane-1").update(state="idle", waitingOn="APP-9")
        self.assertIn("APP-2", self.free(document))
        planned(document, "APP-2")["after"] = ["APP-4"]
        self.assertNotIn("APP-2", self.free(document))


class NeedsYouTests(unittest.TestCase):
    """The supervisor's "Needs you" list gains a wait only when someone must act, and never holds the close for it."""

    def needs(self, document: dict, items: list[dict]) -> list[dict]:
        """The items as the close and the friction note read them; the facts a row is drawn from are NeedsYouRowTests'."""
        listed = [dict(item) for item in items]
        added = run_delivery.waits_needing(SimpleNamespace(release=PRODUCT_ROOT), document, listed)
        return [{name: item[name] for name in ("holding", "source", "clears", "text")} for item in listed + added]

    def test_a_stopped_blocker_is_one_item_carrying_how_many_wait_on_it_and_holds_nothing(self) -> None:
        document = record()
        queue(document, "APP-1", "stopped")
        self.assertEqual(self.needs(document, []), [
            {"holding": False, "source": "APP-1's waits", "clears": "APP-1 put back, landing or settling",
             "text": "APP-1 was stopped. 2 pieces wait on it."}])

    def test_a_blocker_whose_lane_is_blocked_on_the_lead_gains_the_count_on_the_lanes_item(self) -> None:
        document = record()
        row(document, "lane-2").update(state="blocked", focus="which API")
        lane = {"holding": True, "source": "lane-2's state", "clears": "the lane's state changing",
                "text": "lane-2 is blocked: which API"}
        self.assertEqual(self.needs(document, [lane]), [{**lane, "text": "lane-2 is blocked: which API 2 pieces wait on it."}])

    def test_a_blocker_already_in_needs_you_gains_the_count_on_its_own_item(self) -> None:
        document = record()
        blocker = journal(document, "blocker.recorded", "APP-1", {"text": "the API is down"})
        planned(document, "APP-3")["files"] = ["skills/peers.py"]
        item = {"holding": True, "source": f"journal entry {blocker['id']} (blocker.recorded)", "clears": "x",
                "text": "Blocker 5 (APP-1): the API is down."}
        self.assertEqual(self.needs(document, [item])[0], {**item, "text": "Blocker 5 (APP-1): the API is down. 1 piece waits on it."})
        # APP-3 names no file another lane holds now, so on its idle lane it is free to start.
        self.assertEqual([entry["text"] for entry in self.needs(document, [item])[1:]],
                         ["APP-3 is free to start. Lane 3 is idle."])

    def test_a_wait_on_a_moving_story_adds_nothing(self) -> None:
        self.assertEqual(self.needs(record(), []), [])

    def test_a_free_story_others_wait_on_carries_their_count(self) -> None:
        document = record()
        planned(document, "APP-1")["stage"] = "planned"
        row(document, "lane-2")["state"] = "idle"
        listed = self.needs(document, [])
        self.assertIn(("APP-1 is free to start. Lane 2 is idle. 2 pieces wait on it.", False),
                      [(item["text"], item["holding"]) for item in listed])

    def test_free_to_start_is_listed_and_holds_nothing(self) -> None:
        document = record()
        merge(document, "APP-1")
        listed = self.needs(document, [])
        self.assertEqual([(item["text"], item["holding"]) for item in listed],
                         [("APP-2 is free to start. Lane 1 is idle.", False), ("APP-3 is free to start. Lane 3 is idle.", False)])


class NeedsYouRowTests(unittest.TestCase):
    """Each "Needs you" item carries the facts its row is drawn from, who must act, and its row's words from the table:
    a headline, a why, what clears it and who acts. Its text, which the close and the friction note read, is unchanged."""

    RELEASE = SimpleNamespace(release=PRODUCT_ROOT)

    def said(self, document: dict, items: list[dict]) -> list[dict]:
        return run_delivery.say_needs(self.RELEASE, document, [dict(item) for item in items])

    def test_no_word_a_row_shows_a_person_names_a_command_or_the_supervisor(self) -> None:
        # People never run delivery commands by hand; the lead does. So the words the views draw for a row say what the
        # lead does, or the step that is a person's, and never a command, its flags or the supervisor: those stay in an
        # item's text, which the lead reads.
        table = json.loads(WORDS.read_text(encoding="utf-8"))["needsYou"]["templates"]
        forbidden = re.compile(r"\blead-[a-z]+|--[a-z]|\bsupervisor\b", re.IGNORECASE)
        said = [(field, case, words) for field in ("headline", "why", "clears") for case, words in
                [*table[field].get("cases", {}).items(), ("otherwise", table[field].get("otherwise", ""))]]
        self.assertTrue(said)
        self.assertEqual([(field, case, words) for field, case, words in said if forbidden.search(words)], [])

    def test_a_blocked_lane_names_who_its_question_waits_on_and_the_story_it_is_on(self) -> None:
        document = record()
        row(document, "lane-2").update(state="blocked", focus="which API", waitingOn="lead")
        row(document, "lane-1").update(state="blocked", focus="the copy", waitingOn="operator")
        row(document, "lane-3").update(state="blocked", focus="its schema", waitingOn="lane-2")
        items = {item["lane"]: item for item in run_delivery.lane_needs(document["state"])}
        self.assertEqual({lane: item["who"] for lane, item in items.items()},
                         {"lane-1": "operator", "lane-2": "lead", "lane-3": "lane-2"})
        for name in ("user", "You"):
            row(document, "lane-1")["waitingOn"] = name
            self.assertEqual(run_delivery.lane_needs(document["state"])[0]["who"], "operator", name)
        # A stopped piece is on the lane it was assigned to, whatever lane it now names.
        queue(document, "APP-3", "stopped", lane=None, assignedLane="lane-3")
        self.assertEqual(run_delivery.lane_story(document["state"], "lane-3")["subject"], "APP-3")
        self.assertEqual(items["lane-2"]["subject"], "APP-1")
        self.assertNotIn("subject", items["lane-1"])
        self.assertEqual(items["lane-2"]["text"], "lane-2 is blocked: which API")
        [said] = self.said(document, [items["lane-2"]])
        self.assertEqual(said["said"], {"headline": "Lane 2 is blocked on APP-1", "why": "which API",
                                        "clears": "Clears when Lane 2's state changes.", "who": "The lead"})
        self.assertEqual((said["state"], said["since"]), ("review", "2026-11-17T10:00:00Z"))
        self.assertNotIn("fields", said)
        lane_three = self.said(document, [items["lane-3"]])[0]["said"]
        self.assertEqual(lane_three["who"], "Lane 2")

    def test_a_story_that_waits_carries_its_blocker_with_that_storys_lane_and_state(self) -> None:
        document = record()
        [said] = self.said(document, [{"holding": False, "source": "s", "text": "t", "clears": "c", "kind": "free",
                                       "who": "lead", "subject": "APP-2"}])
        self.assertEqual((said["lane"], said["state"]), ("lane-1", "planned"))
        self.assertEqual(said["blocker"], {"subject": "APP-1", "state": "review", "lane": "lane-2"})

    def test_what_the_record_itself_shows_needs_someone_becomes_items_that_hold_nothing(self) -> None:
        document = record()
        queue(document, "APP-1", "stopped", checks=[{"id": "e2e", "title": "end to end", "state": "failed"}])
        stop = journal(document, "candidate.stopped", "APP-1", lane="lane-2")
        meta = document["state"]["meta"]
        meta["hold"] = {"reason": "the base is broken", "at": "2026-11-17T11:00:00Z"}
        meta["sourceReports"] = [{"subject": "APP-3", "note": "its ticket moved"}]
        meta["sources"] = {"tracker": {"status": "stale", "reason": "it timed out", "lastReadAt": "2026-11-17T11:30:00Z"},
                           "forge": {"status": "fresh"}}
        items = run_delivery.record_needs(document, [])
        self.assertEqual([item["kind"] for item in items], ["paused", "stopped", "report", "stale"])
        self.assertFalse(any(item["holding"] for item in items))
        said = {item["kind"]: item for item in self.said(document, items)}
        self.assertEqual(said["stopped"]["said"]["headline"], "APP-1 was stopped")
        self.assertEqual(said["stopped"]["said"]["why"], "end to end failed")
        self.assertEqual((said["stopped"]["since"], said["stopped"]["source"]), (stop["at"], f"journal entry {stop['id']} (candidate.stopped)"))
        self.assertEqual(said["paused"]["said"]["why"], "the base is broken")
        self.assertEqual(said["report"]["said"]["headline"], "A report for the lead on APP-3")
        self.assertEqual(said["stale"]["said"], {"headline": "The tracker is not answering", "why": "it timed out",
                                                 "clears": "Clears when the tracker answers again.", "who": "The lead"})
        # A stop with no failed check is said in the story's words for its entry.
        planned(document, "APP-4")
        queue(document, "APP-4", "stopped")
        quiet = journal(document, "candidate.stopped", "APP-4", {"reason": "check_failed", "detail": "Its review is for an older head.",
                                                                  "stage": "checking"}, lane="lane-2")
        [item] = [entry for entry in self.said(document, run_delivery.record_needs(document, [])) if entry.get("subject") == "APP-4"]
        self.assertEqual(item["said"]["why"], run_delivery.entry_said(quiet))
        self.assertTrue(item["said"]["why"])
        # The queue's own hold already says serving is paused, so the record's hold adds nothing beside it.
        self.assertNotIn("paused", [item["kind"] for item in run_delivery.record_needs(document, [{"kind": "runnerHold"}])])

    def needs_you(self, document: dict) -> list[dict]:
        """needs_you itself on a record, with nothing outside the record answering: no tracker, no fullHealth run, a
        listener running, and no log or resolution on disk."""
        here = SimpleNamespace(release=PRODUCT_ROOT, state=Path("/nonexistent"), flow_log=Path("/nonexistent"),
                               delivery="APP", forge={})
        with mock.patch.multiple(run_delivery, tracker_conf=lambda c: {}, base_head=lambda c: None,
                                 full_health_running=lambda c: None, read_log=lambda *a, **k: [],
                                 lead_listener=lambda *a, **k: {"pid": 1}, only_full_health_breaks=lambda journal: False), \
                mock.patch.object(run_delivery.tracker_publisher, "needs_you", lambda *a, **k: []):
            return run_delivery.needs_you(here, document)

    def test_needs_you_lists_each_standing_wait_in_the_tables_words(self) -> None:
        document = record()
        queue(document, "APP-1", "queued")
        merge = journal(document, "wait.named", "APP-1", {"on": "Finance", "text": "the budget", "holds": "merge"})
        journal(document, "wait.named", None, {"on": "Legal", "text": "the terms", "holds": "release"})
        listed = [item for item in self.needs_you(document) if item["kind"] == "namedWait"]
        self.assertEqual([(item["holding"], item["who"], item.get("subject"), item["said"]["headline"],
                           item["said"]["why"], item["said"]["clears"]) for item in listed],
                         [(True, "operator", "APP-1", "Waiting on Finance before merging APP-1", "the budget. 2 pieces wait on it.",
                           "Clears when the lead records that Finance has answered."),
                          (False, "operator", None, "Waiting on Legal", "the terms.",
                           "Clears when the lead records that Legal has answered.")])
        journal(document, "wait.cleared", "APP-1", {"on": "Finance"})["answers"] = [merge["id"]]
        self.assertEqual([item["said"]["headline"] for item in self.needs_you(document)
                          if item["kind"] == "namedWait"], ["Waiting on Legal"])

    def test_a_stop_with_no_failed_check_and_a_break_are_said_in_their_entries_story_words_as_written_or_reworded(self) -> None:
        for detail in ("Its review is for an older head.", "Other words."):
            document = record()
            queue(document, "APP-1", "stopped")
            stop = journal(document, "candidate.stopped", "APP-1", {"reason": "check_failed", "detail": detail, "stage": "checking"},
                           lane="lane-2")
            broken = journal(document, "base.broken", None, {"source": "queue", "detail": detail})
            said = {item["kind"]: item["said"]["why"] for item in self.needs_you(document)}
            self.assertEqual((said["stopped"], said["baseBroken"]),
                             (f"{run_delivery.entry_said(stop)} 2 pieces wait on it.", run_delivery.entry_said(broken)[:300]), detail)
            self.assertTrue(detail in said["stopped"] and detail in said["baseBroken"], said)

    def test_a_live_listener_behind_a_stop_past_deaf_seconds_is_one_listener_deaf_row_in_the_pass(self) -> None:
        document = record()
        stop = journal(document, "candidate.stopped", "APP-1", {"reason": "check_failed", "detail": "unit failed."},
                       lane="lane-2")
        written = run_delivery.stamp_seconds(stop["at"])
        here = SimpleNamespace(release=PRODUCT_ROOT, state=Path("/nonexistent"), flow_log=Path("/nonexistent"),
                               delivery="APP", forge={}, flow_raw={})

        def pass_at(ago: float, after: int) -> list[dict]:
            lease = {"pid": 4242, "after": after}
            with mock.patch.multiple(run_delivery, tracker_conf=lambda c: {}, base_head=lambda c: None,
                                     full_health_running=lambda c: None, read_log=lambda *a, **k: [],
                                     lead_listener=lambda *a, **k: lease, only_full_health_breaks=lambda journal: False), \
                    mock.patch.object(run_delivery.tracker_publisher, "needs_you", lambda *a, **k: []), \
                    mock.patch.object(run_delivery.time, "time", lambda: written + ago):
                return [item for item in run_delivery.needs_you(here, document) if item["kind"] == "listenerDeaf"]

        [item] = pass_at(200, stop["id"] - 1)
        self.assertEqual((item["holding"], item["who"], item["since"]), (False, "lead", stop["at"]))
        self.assertEqual(item["said"]["headline"], "The lead's listener hears nothing")
        self.assertEqual(item["said"]["clears"], f"Clears when the listener's wait passes entry {stop['id']}.")
        self.assertIn(f"journal entry {stop['id']} (candidate.stopped)", item["said"]["why"])
        self.assertEqual((pass_at(60, stop["id"] - 1), pass_at(200, stop["id"])), ([], []))

    def test_a_stopped_story_others_wait_on_is_one_item_carrying_their_count_in_its_why(self) -> None:
        document = record()
        queue(document, "APP-1", "stopped")
        items = run_delivery.record_needs(document, [])
        items += run_delivery.waits_needing(self.RELEASE, document, items)
        [said] = self.said(document, items)
        self.assertEqual(said["said"]["why"], "2 pieces wait on it.")
        self.assertNotIn("waiting", said)

    def test_every_kind_needs_you_gives_is_said_by_the_table_with_its_own_headline(self) -> None:
        source = (PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py").read_text(encoding="utf-8")
        body = source[source.index("def tracker_item("):source.index("NEEDS_FILE = ")]
        # The regrant items a landing leaves, which needs_you lists, are made beside the settle that marks them.
        body += source[source.index("def regrant_needs("):source.index("def change_ownership(")]
        # Each kind, with who it names, as needs_you and its helpers write it.
        found = re.findall(r'"kind": "(\w+)"(?: if \w+ else "(\w+)")?,(?:\s*\n\s*)? ?(?:"who": "(\w+)")?', body)
        kinds = {kind for pair in found for kind in pair[:2] if kind}
        table = json.loads(WORDS.read_text(encoding="utf-8"))["needsYou"]["templates"]
        for name in ("headline", "why", "clears"):
            self.assertEqual(kinds - set(table[name]["cases"]), set(), name)
        # A lane quiet by its run is worded by where the run stopped: each such case is in all three.
        by_run = {"laneQuietChecking", "laneQuietPreparing", "laneQuietBetween"}
        self.assertEqual(kinds | by_run, set(table["headline"]["cases"]))
        for name in ("why", "clears"):
            self.assertEqual(by_run - set(table[name]["cases"]), set(), name)
        self.assertEqual({pair[0]: pair[2] for pair in found if pair[2] and pair[0] == "drafts"}, {"drafts": "operator"})
        # The items about one story name it, so their rows draw its stop: the merge not accepted, and a blocker on a story.
        self.assertRegex(body, r'"kind": "unaccepted",\s*"who": "lead", "subject": item\["subject"\]')
        self.assertRegex(body, r'"kind": "runnerHold" if runners else "blocker", "who": "lead"[^\n]*\n\s*\*\*\(\{"subject": entry\["subject"\]\} if entry\.get\("subject"\) else \{\}\)')
        # Each kind's headline, from the facts its producer gives it.
        document = record()
        given = {
            "trackerLag": ({"detail": "The tracker publisher hasn't posted journal entries 4"}, {}, "The tracker is behind the record"),
            "trackerLedger": ({"detail": "APP-1: the move isn't offered"}, {}, "A tracker update needs a hand"),
            "trackerHeld": ({"detail": "the follow-up APP-1-F1 (journal entry 4) wasn't filed: Jira requires Components"},
                            {}, "A follow-up the tracker refused is held"),
            "messagingLedger": ({"detail": "journal entry 4: it holds a configured secret's value"}, {},
                                "A post to the messaging channel needs a hand"),
            "healthRunning": ({"head": "a" * 40}, {}, "The full health run is under way at aaaaaaa"),
            "suiteRunning": ({"head": "d" * 40}, {}, "The lead's suite run is under way at ddddddd"),
            "parked": ({"seconds": 1800}, {}, "The delivery is parked"),
            "healthFailed": ({"head": "b" * 40, "detail": "1 failed"}, {}, "The full health run failed at bbbbbbb"),
            "healthFlaky": ({"head": "c" * 40, "tests": ["t.T.test_a"]}, {}, "Flaky tests failed the full health run at ccccccc"),
            "baseBroken": ({"detail": "Main is red"}, {}, "The main line is broken"),
            "baseHealth": ({"detail": "Main is red"}, {}, "The main line is broken"),
            "baseFocused": ({"detail": "Main is red", "source": "main"}, {}, "The main line is broken, under the focused posture"),
            "unaccepted": ({}, {"subject": "APP-1"}, "APP-1 merged before it was accepted"),
            "runnerHold": ({"entry": 7, "detail": "a break"}, {}, "The queue holds serving"),
            "blocker": ({"entry": 7, "detail": "the API"}, {"subject": "APP-1"}, "Blocker 7 on APP-1"),
            "listener": ({"detail": "Lane 1 can't reach the lead.", "head": "The lead isn't listening",
                          "until": "the lead is watching again"}, {}, "The lead isn't listening"),
            "listenerDeaf": ({"entry": 11, "pid": 4242, "detail": "lead-wait pid 4242 hasn't woken for journal entry 11"},
                             {}, "The lead's listener hears nothing"),
            "flapping": ({"name": "publisher", "log": "p.log"}, {}, "Updates keep stopping"),
            "drafts": ({"subjects": ["APP-1", "APP-2"]}, {}, "APP-1 and APP-2 wait to be marked ready"),
            "laneBlocked": ({"focus": "which API"}, {"lane": "lane-2", "subject": "APP-1"}, "Lane 2 is blocked on APP-1"),
            "laneAsks": ({"focus": "which API"}, {"lane": "lane-2"}, "Lane 2 waits on the lead"),
            "laneQuiet": ({"focus": "on the API", "minutes": 61}, {"lane": "lane-2"}, "Lane 2 has gone quiet"),
            "hostedStopped": ({"state": "failed", "code": "resume_required", "command": "run_delivery.py hosted-retry --resume",
                               "detail": "The hosted publisher is failed (resume_required)"}, {},
                              "The hosted page stopped updating"),
            "regrant": ({"path": "src/a.py", "detail": "a landed hunk crosses the span's edge"}, {"lane": "lane-2"},
                        "Lane 2's lines in src/a.py need a regrant"),
            "laneOutside": ({"path": "src/a.py", "detail": "It changed lines 5-7, outside its span."}, {"lane": "lane-2"},
                            "Lane 2 changed src/a.py outside what it holds"),
            "laneUnreadable": ({"branch": "claude/APP-2", "detail": "no common history"}, {"lane": "lane-2"},
                               "Lane 2's branch claude/APP-2 can't be read"),
            "startUnrecorded": ({"path": "/w/APP-2", "command": "run_delivery.py lane-start APP-2 --base main"},
                                {"subject": "APP-2", "lane": "lane-2"}, "APP-2's start isn't recorded"),
            "stopped": ({"detail": "e2e failed"}, {"subject": "APP-1"}, "APP-1 was stopped"),
            "free": ({}, {"subject": "APP-2", "lane": "lane-1"}, "APP-2 is free to start"),
            "assignmentStranded": ({"on": "APP-1"}, {"subject": "APP-2", "lane": "lane-1"},
                                   "APP-2 was to start on Lane 1 when APP-1 merged"),
            "sibling": ({"on": "ZZZ-1"}, {"subject": "APP-4"}, "APP-4 comes after ZZZ-1, which no sibling lists"),
            "paused": ({"reason": "a break"}, {}, "Serving is paused"),
            "report": ({"about": "APP-3", "detail": "moved"}, {}, "A report for the lead on APP-3"),
            "stale": ({"name": "tracker", "reason": "timed out"}, {}, "The tracker is not answering"),
            "compounding": ({"stub": "flow-log/APP.friction.md"}, {}, "The compound-learning decision is not recorded"),
            "docsResponse": ({}, {}, "The docs response is not recorded"),
            "feedback": ({"entry": 9, "anchor": "## Decisions", "detail": "Not yet."}, {}, "Feedback on ## Decisions stops approval"),
            "feedbackOpen": ({"entry": 9, "anchor": "## Decisions", "detail": "A thought."}, {}, "Feedback on ## Decisions is open"),
            "planChanged": ({"seen": "1" * 40, "now": "3" * 40, "commits": ["2" * 40, "3" * 40], "settled": [],
                             "command": "run_delivery.py collab join --key APP"}, {},
                            "The plan changed since this seat read it at 1111111"),
            "peerHeld": ({"peer": "Ben"}, {}, "Ben's updates are held"),
            "generationDiffers": ({"peer": "Ben"}, {}, "Ben writes with another release"),
            "seatSplit": ({}, {}, "This checkout's seat split"),
            "seatRequest": ({"peer": "Cy"}, {}, "Cy asks to join"),
            "scopeRequest": ({"peer": "Ben", "scope": "queue", "reason": "Tonight."}, {}, "Ben asks for queue"),
            "question": ({"entry": 7, "detail": "Ship it?", "recommendation": "Ship."}, {"subject": "APP-1"},
                         "Question 7 for the operator on APP-1"),
            "unansweredMessage": ({"entry": 8, "sender": "ama", "question": 7, "detail": "Go."}, {},
                                  "A message from ama about question 7"),
            "namedWait": ({"entry": 12, "on": "Finance", "holds": "merge", "detail": "the budget"}, {"subject": "APP-1"},
                          "Waiting on Finance before merging APP-1"),
            "programMembership": ({"program": "docs/plans/hub/plan.md", "detail": "row 2 names APP but links no plan"},
                                  {}, "docs/plans/hub/plan.md's hub can't place this delivery"),
        }
        self.assertEqual(set(given), kinds)
        items = [{"holding": False, "source": "s", "text": "t", "clears": "c", "kind": kind, "who": "lead", "fields": fields, **facts}
                 for kind, (fields, facts, _) in given.items()]
        said = self.said(document, items)
        self.assertEqual({item["kind"]: item["said"]["headline"] for item in said}, {kind: words for kind, (_, _, words) in given.items()})
        self.assertTrue(all(item["said"]["clears"] for item in said))

    def test_the_list_opens_with_one_sentence_counting_whom_its_items_wait_on_and_what_holds_the_finish(self) -> None:
        summary = lambda *items: run_delivery.needs_summary(self.RELEASE, [{"holding": held, "who": who} for held, who in items])
        self.assertEqual(summary(), "Nothing needs anyone, and nothing is holding up the finish.")
        self.assertEqual(summary((True, "lead")), "1 thing needs the lead, and it's holding up the finish.")
        self.assertEqual(summary((False, "lead"), (False, "lead")), "2 things need the lead. Nothing is holding up the finish.")
        self.assertEqual(summary((True, "lead"), (False, "operator"), (True, "lane-2")),
                         "1 thing needs you, 1 thing needs the lead and 1 thing needs Lane 2, and 2 of them are holding up the finish.")
        self.assertEqual(summary((True, "lead"), (False, "lead")), "2 things need the lead, and 1 of them is holding up the finish.")
        self.assertEqual(summary((True, "lead"), (True, "operator")),
                         "1 thing needs you and 1 thing needs the lead, and all of them are holding up the finish.")
        self.assertEqual(run_delivery.needs_words(self.RELEASE),
                         {"heading": "Waiting on someone", "holding": "Holding up the finish", "age": "for {age}"})


# Two seats on one shared record: a (Ama) holds delivery and lane 2 and 3; b (Ben) holds the queue and lane 1.
SEAT_A, SEAT_B = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb"


def shared(document: dict, gives: tuple = (("queue", SEAT_B), ("lane:lane-1", SEAT_B)), started: bool = True) -> dict:
    """``document`` made a shared record: every entry written by a, both seats admitted, and each scope in ``gives``
    passed on by a. Without ``started`` no entry says which seat began the record, so no scope's holder is known."""
    seqs = {SEAT_A: 0, SEAT_B: 0}

    def origin(seat: str) -> dict:
        seqs[seat] += 1
        return {"seat": seat, "seq": seqs[seat], "seen": {}}
    for entry in document["journal"]:
        entry["origin"] = origin(SEAT_A)
    if not started:
        document["journal"] = [entry for entry in document["journal"] if entry["kind"] != "record.started"]
    document["origin"] = origin
    for kind, seat, data in (("seat.requested", SEAT_A, {"seat": SEAT_A, "label": "Ama"}),
                             ("seat.admitted", SEAT_A, {"seat": SEAT_A, "label": "Ama", "approver": True}),
                             ("seat.requested", SEAT_B, {"seat": SEAT_B, "label": "Ben"}),
                             ("seat.admitted", SEAT_A, {"seat": SEAT_B, "label": "Ben", "approver": True}),
                             *(("scope.transferred", SEAT_A, {"scope": scope, "from": SEAT_A, "to": to})
                               for scope, to in gives)):
        written(document, kind, seat, data)
    document["state"]["meta"]["collab"] = {"key": "APP", "seats": {SEAT_A: {"label": "Ama"}, SEAT_B: {"label": "Ben"}}}
    return document


def written(document: dict, kind: str, seat: str, data: dict, subject: str | None = None,
            lane: str | None = None) -> dict:
    """An entry ``seat`` journalled on the shared record, with its origin."""
    entry = journal(document, kind, subject, data, lane=lane)
    entry["origin"] = document["origin"](seat)
    return entry


def item(kind: str, who: str = "lead", **facts) -> dict:
    return {"holding": True, "source": "s", "text": "t", "clears": "c", "kind": kind, "who": who, **facts}


# What each kind of item carried on an unshared record before seats were stamped, by kind: the pin that an unshared
# list is unchanged.
UNSHARED_KEYS = {
    "paused": {"holding", "source", "text", "clears", "kind", "who", "since", "said"},
    "drafts": {"holding", "source", "text", "clears", "kind", "who", "said"},
    # The fixture's lead items stood since November: each one that ages carries how long it is overdue.
    "laneAsks": {"holding", "source", "text", "clears", "kind", "who", "lane", "since", "subject", "state", "said",
                 "overdue"},
    "flapping": {"holding", "source", "text", "clears", "kind", "who", "said"},
    "blocker": {"holding", "source", "text", "clears", "kind", "who", "since", "subject", "lane", "state", "said",
                "overdue"},
    "stopped": {"holding", "source", "text", "clears", "kind", "who", "subject", "lane", "state", "said"},
}


class SeatStampTests(unittest.TestCase):
    """On a shared record each "Needs you" item names the scope whose call it is and the seat holding it, and is worded
    for the seat writing the list, for a reader with no seat, and by role. An unshared list is as it was."""

    def setUp(self) -> None:
        # run_delivery reaches the state tool by name, so the patched module must be the one that name resolves to,
        # whichever test module was imported last.
        for patcher in (mock.patch.dict(sys.modules, {"delivery_state": state_tool}),
                        mock.patch.object(state_tool, "local_seat", lambda directory, key: self.writer)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.writer = SEAT_A
        self.release = SimpleNamespace(release=PRODUCT_ROOT, state=Path("/nonexistent"))

    def said(self, document: dict, items: list[dict], writer: str | None = SEAT_A) -> list[dict]:
        self.writer = writer
        return run_delivery.say_needs(self.release, document, [dict(entry) for entry in items])

    def stamps(self, document: dict, items: list[dict]) -> list[tuple]:
        return [(entry["kind"], entry.get("scope"), entry.get("seat")) for entry in self.said(document, items)]

    def needs_you(self, document: dict, flapping: tuple[str, ...] = ()) -> list[dict]:
        """needs_you itself, as NeedsYouRowTests runs it, with the merge step refusing drafts."""
        here = SimpleNamespace(release=PRODUCT_ROOT, state=Path("/nonexistent"), flow_log=Path("/nonexistent"),
                               delivery="APP", forge={"mergeNeedsReady": True}, root=getattr(self, "root", None))
        with mock.patch.multiple(run_delivery, tracker_conf=lambda c: {}, base_head=lambda c: None,
                                 full_health_running=lambda c: None, read_log=lambda *a, **k: [],
                                 lead_listener=lambda *a, **k: {"pid": 1}, only_full_health_breaks=lambda journal: False,
                                 authority=lambda: {}, decision_owed=lambda c, doc: False,
                                 lane_change_needs=lambda c, state: []), \
                mock.patch.object(run_delivery.tracker_publisher, "needs_you", lambda *a, **k: []):
            return run_delivery.needs_you(here, document, flapping)

    def every_form(self, document: dict) -> dict:
        """A record whose list holds an item of every owner form: the delivery's, the queue's, a lane's, a machine's own,
        and blockers."""
        document["state"]["meta"]["hold"] = {"reason": "a break", "at": "2026-11-17T11:00:00Z"}
        queue(document, "APP-2", "queued")
        row(document, "lane-2").update(state="working", focus="which API", waitingOn="lead")
        journal(document, "blocker.recorded", "APP-1", {"text": "the API is down"})
        planned(document, "APP-3")["lane"] = None
        queue(document, "APP-3", "stopped")
        return document

    def test_an_unshared_list_carries_exactly_what_it_did_and_no_summary_for_a_reader_with_no_seat(self) -> None:
        listed = self.needs_you(self.every_form(record()), flapping=("publisher",))
        self.assertEqual({entry["kind"]: set(entry) for entry in listed if entry["kind"] in UNSHARED_KEYS}, UNSHARED_KEYS)
        self.assertEqual({key for entry in listed for key in entry} & {"scope", "seat", "saidAll", "saidRole"}, set())
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(run_delivery, "supervisor_pass_seconds", lambda c: 60):
            c = SimpleNamespace(release=PRODUCT_ROOT, state=Path(folder))
            run_delivery.write_needs(c, listed, 1, time.monotonic(), {"state": record()["state"], "journal": []})
            written = json.loads((Path(folder) / "needs-you.json").read_text(encoding="utf-8"))
        self.assertEqual(set(written), {"spec", "running", "pass", "at", "items", "summary", "words", "staleAfter"})
        # The same record shared stamps each of them.
        listed = self.needs_you(shared(self.every_form(record())), flapping=("publisher",))
        self.assertTrue(all("scope" in entry and "saidAll" in entry and "saidRole" in entry for entry in listed))

    def test_the_owner_of_each_kind_is_one_table(self) -> None:
        self.assertEqual(run_delivery.NEED_SCOPES, {
            "trackerLedger": "delivery", "trackerLag": "delivery", "trackerHeld": "delivery", "messagingLedger": "delivery",
            "compounding": "delivery", "docsResponse": "delivery", "regrant": "delivery",
            "laneOutside": "delivery", "sibling": "delivery", "free": "delivery", "paused": "delivery",
            "assignmentStranded": "delivery",
            "healthRunning": "queue", "healthFailed": "queue", "healthFlaky": "queue", "baseHealth": "queue",
            "baseBroken": "queue", "baseFocused": "queue", "runnerHold": "queue", "drafts": "queue", "report": "queue",
            "stale": "queue", "suiteRunning": "queue", "parked": "delivery",
            "unaccepted": "lane:<lane>", "stopped": "lane:<lane>", "laneBlocked": "lane:<lane>", "laneAsks": "lane:<lane>",
            "laneQuiet": "lane:<lane>", "hostedStopped": "delivery",
            "feedback": "plan:<anchor>", "feedbackOpen": "plan:<anchor>",
            "flapping": "seat:<writer>", "listener": "seat:<writer>", "listenerDeaf": "seat:<writer>",
            "laneUnreadable": "seat:<writer>", "startUnrecorded": "seat:<writer>", "planChanged": "seat:<writer>",
            "blocker": "lane:<lane>|seat:<origin.seat>",
            "peerHeld": "seat:<writer>", "generationDiffers": "seat:<writer>", "seatSplit": "seat:<writer>",
            "seatRequest": "delivery", "scopeRequest": "<scope>",
            "question": "delivery", "unansweredMessage": "delivery", "namedWait": "delivery",
            "programMembership": "delivery"})

    def test_every_kind_either_producer_gives_has_an_owner(self) -> None:
        source = (PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py").read_text(encoding="utf-8")
        body = source[source.index("def tracker_item("):source.index("NEEDS_FILE = ")]
        body += source[source.index("def regrant_needs("):source.index("def change_ownership(")]
        publisher = (PRODUCT_ROOT / "skills/run-delivery/scripts/tracker_publisher.py").read_text(encoding="utf-8")
        body += publisher[publisher.index("def needs_you("):publisher.index("def main(")]
        found = re.findall(r'"kind": "(\w+)"(?: if \w+ else "(\w+)")?', body)
        kinds = {kind for pair in found for kind in pair if kind}
        self.assertGreater(len(kinds), 20)
        self.assertEqual(kinds, set(run_delivery.NEED_SCOPES))

    def test_a_blocker_is_its_lanes_else_its_storys_lanes_else_the_seat_that_journalled_it(self) -> None:
        document = shared(record())
        on_lane = journal(document, "blocker.recorded", None, {"text": "a"}, lane="lane-1")
        on_story = journal(document, "blocker.recorded", "APP-1", {"text": "b"})
        on_b = written(document, "blocker.recorded", SEAT_B, {"text": "c"})
        items = [item("blocker", fields={"entry": entry["id"], "detail": entry["data"]["text"]},
                      **{name: entry[name] for name in ("lane", "subject") if entry.get(name)})
                 for entry in (on_lane, on_story, on_b)]
        self.assertEqual(self.stamps(document, items), [("blocker", "lane:lane-1", SEAT_B),
                                                        ("blocker", "lane:lane-2", SEAT_A),
                                                        ("blocker", f"seat:{SEAT_B}", SEAT_B)])
        # b's own blocker, said as b writes it, is the lead's: b's lead, which b reads as "The lead".
        [said] = self.said(document, items[2:], writer=SEAT_B)
        self.assertEqual((said["said"]["who"], said["saidAll"]["who"]), ("The lead", "Ben's lead"))

    def test_a_stopped_piece_on_no_lane_is_the_deliverys(self) -> None:
        document = shared(record())
        planned(document, "APP-3")["lane"] = None
        queue(document, "APP-3", "stopped")
        self.assertEqual(self.stamps(document, [item("stopped", subject="APP-3")]), [("stopped", "delivery", SEAT_A)])
        # Moved to lane 1, it is b's.
        self.assertEqual(self.stamps(document, [item("stopped", subject="APP-2")]), [("stopped", "lane:lane-1", SEAT_B)])

    def test_feedback_on_a_section_nobody_holds_is_the_delivery_holders(self) -> None:
        document = shared(record(), gives=(("queue", SEAT_B), ("lane:lane-1", SEAT_B), ("delivery", SEAT_B)))
        # b, now holding every section nobody holds, passes one back to a.
        written(document, "scope.transferred", SEAT_B, {"scope": "plan:## Goal", "from": SEAT_B, "to": SEAT_A})
        feedback = lambda anchor: item("feedback", fields={"entry": 9, "anchor": anchor, "detail": "Not yet."})
        self.assertEqual(self.stamps(document, [feedback("## Decisions"), feedback("## Goal")]),
                         [("feedback", "plan:## Decisions", SEAT_B), ("feedback", "plan:## Goal", SEAT_A)])

    def needs_you_as(self, document: dict, writer: str | None) -> list[dict]:
        self.writer = writer
        return self.needs_you(document)

    def test_feedback_that_doesnt_stop_approval_is_listed_for_its_holder_holding_nothing_until_settled(self) -> None:
        document = shared(record())
        stopping = written(document, "feedback.raised", SEAT_B, {"anchor": "## Decisions", "text": "Not yet.",
                                                                 "blocking": True})
        thought = written(document, "feedback.raised", SEAT_B, {"anchor": "## Decisions", "text": "A thought.",
                                                                "blocking": False})
        feedback = lambda listed: [(entry["kind"], entry["holding"], entry["scope"], entry["seat"],
                                    int(entry["source"].split()[2])) for entry in listed
                                   if entry["kind"] in ("feedback", "feedbackOpen")]
        # Raised back to back, both are the section holder's, a's; only the blocking one holds.
        listed = self.needs_you_as(document, SEAT_A)
        self.assertEqual(feedback(listed), [("feedback", True, "plan:## Decisions", SEAT_A, stopping["id"]),
                                            ("feedbackOpen", False, "plan:## Decisions", SEAT_A, thought["id"])])
        [said] = [entry["said"] for entry in listed if entry["kind"] == "feedbackOpen"]
        self.assertEqual(said["headline"], "Feedback on ## Decisions is open")
        self.assertEqual(said["why"], "A thought.")
        self.assertEqual(said["clears"], f"Clears when the holder of ## Decisions settles feedback {thought['id']}.")
        # The blocking one is said as it always was.
        [said] = [entry["said"] for entry in listed if entry["kind"] == "feedback"]
        self.assertEqual(said["headline"], "Feedback on ## Decisions stops approval")
        # b, holding no section, reads both as a's.
        self.assertEqual([(kind, seat) for kind, _, _, seat, _ in feedback(self.needs_you_as(document, SEAT_B))],
                         [("feedback", SEAT_A), ("feedbackOpen", SEAT_A)])
        # Settled, the open one leaves the list, and the blocking one stays until it is settled too.
        written(document, "feedback.resolved", SEAT_A, {"outcome": "answered", "reason": "Noted."})["answers"] = \
            [thought["id"]]
        self.assertEqual(feedback(self.needs_you_as(document, SEAT_A)),
                         [("feedback", True, "plan:## Decisions", SEAT_A, stopping["id"])])
        written(document, "feedback.resolved", SEAT_A, {"outcome": "accepted", "reason": "Done."})["answers"] = \
            [stopping["id"]]
        self.assertEqual(feedback(self.needs_you_as(document, SEAT_A)), [])

    def test_a_plan_read_elsewhere_since_this_seat_read_it_is_this_seats_until_it_reads_it_again(self) -> None:
        document = shared(record())
        first, second, third = "1" * 40, "2" * 40, "3" * 40
        changed = lambda writer: [entry for entry in self.needs_you_as(document, writer) if entry["kind"] == "planChanged"]
        # Before any seat reads the plan, and once both have read the same commit, nothing is new to either.
        self.assertEqual(changed(SEAT_B), [])
        written(document, "plan.seen", SEAT_B, {"commit": first})
        written(document, "plan.seen", SEAT_A, {"commit": first})
        self.assertEqual((changed(SEAT_A), changed(SEAT_B)), ([], []))
        # a pushes two plan commits, each read as it pushes it, and settles feedback between them.
        written(document, "plan.seen", SEAT_A, {"commit": second})
        raised = written(document, "feedback.raised", SEAT_B, {"anchor": "## Goal", "text": "Why?", "blocking": False})
        written(document, "feedback.resolved", SEAT_A, {"outcome": "answered", "reason": "Because."})["answers"] = \
            [raised["id"]]
        pushed = written(document, "plan.seen", SEAT_A, {"commit": third})
        [item] = changed(SEAT_B)
        self.assertEqual((item["holding"], item["scope"], item["seat"]), (False, f"seat:{SEAT_B}", SEAT_B))
        self.assertTrue(item["clears"].endswith("collab join --key APP"), item)
        self.assertEqual((item["source"], item["since"]), (f"journal entry {pushed['id']} (plan.seen)", pushed["at"]))
        self.assertIn(f"read it at {first[:12]}; it is at {third[:12]} now", item["text"])
        self.assertEqual(item["said"]["headline"], "The plan changed since this seat read it at 1111111")
        self.assertEqual(item["said"]["why"], "It is at 3333333 now: 2 commits since, and 1 feedback item settled.")
        self.assertEqual(item["said"]["clears"], f"Clears when this seat reads it with {item['clears']}.")
        # Only for b: a read what it pushed.
        self.assertEqual(changed(SEAT_A), [])
        # b reads the plan as it stands, and the item clears.
        written(document, "plan.seen", SEAT_B, {"commit": third})
        self.assertEqual(changed(SEAT_B), [])
        # Read again by a at the commit b read, nothing is new to b.
        written(document, "plan.seen", SEAT_A, {"commit": third})
        self.assertEqual(changed(SEAT_B), [])
        # One commit since, and nothing settled, says so.
        written(document, "plan.seen", SEAT_A, {"commit": "4" * 40})
        [item] = changed(SEAT_B)
        self.assertEqual(item["said"]["why"], "It is at 4444444 now: 1 commit since.")
        # A seat not admitted, even one with a reading, and a checkout with no seat, have none.
        cy = "s-cccccccccccc"
        for seq, (kind, data) in enumerate((("seat.requested", {"seat": cy, "label": "Cy"}),
                                            ("plan.seen", {"commit": first})), start=1):
            journal(document, kind, None, data)["origin"] = {"seat": cy, "seq": seq, "seen": {}}
        written(document, "plan.seen", SEAT_A, {"commit": "5" * 40})
        self.assertEqual((changed(cy), changed(None)), ([], []))

    def test_a_peer_reading_ingested_late_that_names_a_commit_this_seat_holds_raises_nothing(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        git = lambda *argv: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *argv], cwd=self.root,
                                           check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        quieten(self.root)
        made = []
        for n in range(4):
            git("commit", "-q", "--allow-empty", "-m", f"plan {n}")
            made.append(git("rev-parse", "HEAD"))
        first, second, third, fourth = made
        document = shared(record())
        changed = lambda: [entry for entry in self.needs_you_as(document, SEAT_B) if entry["kind"] == "planChanged"]
        written(document, "plan.seen", SEAT_B, {"commit": first})
        written(document, "plan.seen", SEAT_A, {"commit": first})
        # b syncs on top of a's push before a's reading of it is ingested: b's own reading holds a's commit.
        written(document, "plan.seen", SEAT_B, {"commit": third})
        written(document, "plan.seen", SEAT_A, {"commit": second})
        self.assertEqual(changed(), [])
        # A commit past b's reading is still new, and so is one this clone has never fetched.
        written(document, "plan.seen", SEAT_A, {"commit": fourth})
        [item] = changed()
        self.assertIn(f"it is at {fourth[:12]} now", item["text"])
        self.assertEqual(item["said"]["why"], f"It is at {fourth[:7]} now: 1 commit since.")
        written(document, "plan.seen", SEAT_A, {"commit": "f" * 40})
        [item] = changed()
        self.assertEqual(item["said"]["why"], "It is at fffffff now: 2 commits since.")

    def test_a_machines_own_item_is_the_writing_seats_and_unresolved_with_no_seat(self) -> None:
        document = shared(record())
        flapping = item("flapping", fields={"name": "publisher", "log": "p.log"})
        self.writer = SEAT_B
        self.assertEqual([(entry["scope"], entry["seat"]) for entry in self.said(document, [flapping], writer=SEAT_B)],
                         [(f"seat:{SEAT_B}", SEAT_B)])
        [said] = self.said(document, [flapping], writer=None)
        self.assertNotIn("scope", said)
        self.assertNotIn("seat", said)
        self.assertEqual([said[name]["who"] for name in ("said", "saidAll", "saidRole")], ["The lead"] * 3)

    def test_an_unrecorded_start_is_the_seat_holding_its_checkouts_never_the_delivery_holders(self) -> None:
        # a holds delivery; b's pass sees b's own prepared checkout under a planned story.
        document = shared(record())
        start = item("startUnrecorded", subject="APP-2", lane="lane-2",
                     fields={"path": "/w/APP-2", "command": "run_delivery.py lane-start APP-2 --base main"})
        [on_b] = self.said(document, [start], writer=SEAT_B)
        self.assertEqual((on_b["scope"], on_b["seat"]), (f"seat:{SEAT_B}", SEAT_B))
        # b's lead runs the lane-start again; anyone else reads it as Ben's, never as a's, which holds delivery.
        self.assertEqual((on_b["said"]["who"], on_b["saidAll"]["who"]), ("The lead", "Ben's lead"))
        self.assertEqual(on_b["said"]["clears"], "Clears when run_delivery.py lane-start APP-2 --base main records the start.")

    def test_a_draft_is_the_queue_holders_call_you_to_them_and_their_label_to_anyone_else(self) -> None:
        document = shared(record())
        drafts = item("drafts", "operator", fields={"subjects": ["APP-1"]})
        on_a, on_b = self.said(document, [drafts], writer=SEAT_A)[0], self.said(document, [drafts], writer=SEAT_B)[0]
        for said in (on_a, on_b):
            self.assertEqual((said["scope"], said["seat"]), ("queue", SEAT_B))
            self.assertEqual(said["saidAll"]["who"], "Ben")
            self.assertEqual(said["saidRole"]["who"], "Someone")
            self.assertEqual(said["saidAll"]["headline"], "APP-1 wait to be marked ready")
        self.assertEqual((on_b["said"]["who"], on_a["said"]["who"]), ("You", "Ben"))

    def test_a_lanes_question_to_its_lead_names_the_lead_only_to_the_seat_that_holds_the_lane(self) -> None:
        document = shared(record())
        row(document, "lane-2").update(state="working", focus="which API", waitingOn="lead")
        [asks] = [entry for entry in run_delivery.lane_needs(document["state"]) if entry["kind"] == "laneAsks"]
        on_a, on_b = self.said(document, [asks], writer=SEAT_A)[0], self.said(document, [asks], writer=SEAT_B)[0]
        self.assertEqual((on_a["said"]["headline"], on_a["said"]["who"]), ("Lane 2 waits on the lead about APP-1", "The lead"))
        self.assertEqual((on_b["said"]["headline"], on_b["said"]["who"]), ("Lane 2 waits on Ama's lead about APP-1", "Ama's lead"))
        self.assertEqual(on_b["said"]["clears"], "Clears when Lane 2 no longer waits on Ama's lead.")
        for said in (on_a, on_b):
            self.assertEqual(said["saidAll"]["headline"], "Lane 2 waits on Ama's lead about APP-1")
            self.assertEqual(said["saidRole"]["headline"], "Lane 2 waits on the lead about APP-1")
            self.assertNotIn("you", " ".join(said[name][field] for name in ("said", "saidAll", "saidRole")
                                             for field in ("headline", "who")).lower().split())

    def test_with_no_seat_to_name_a_persons_call_is_someones_on_every_reading(self) -> None:
        document = shared(record(), started=False)
        [said] = self.said(document, [item("drafts", "operator", fields={"subjects": ["APP-1"]})])
        self.assertEqual(said["scope"], "queue")
        self.assertNotIn("seat", said)
        self.assertEqual([said[name]["who"] for name in ("said", "saidAll", "saidRole")], ["Someone"] * 3)

    def test_the_summary_leads_with_the_readers_own_calls_and_counts_each_others_as_more(self) -> None:
        document = shared(record())
        row(document, "lane-2").update(state="blocked", focus="the copy", waitingOn="operator")
        items = [*run_delivery.lane_needs(document["state"]), item("drafts", "operator", fields={"subjects": ["APP-1"]})]
        listed = self.said(document, items)
        seats = run_delivery.need_seats(self.release, document)
        summary = lambda viewer: run_delivery.needs_summary(self.release, listed, seats, viewer)
        self.assertEqual(summary(SEAT_A), "1 thing needs you; 1 more needs Ben, and all of them are holding up the finish.")
        self.assertEqual(summary(SEAT_B), "1 thing needs you; 1 more needs Ama, and all of them are holding up the finish.")
        self.assertEqual(summary(None), "1 thing needs Ama; 1 more needs Ben, and all of them are holding up the finish.")
        # Written by a, the list's summary is a's and summaryAll a reader's with no seat.
        self.writer = SEAT_A
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(run_delivery, "supervisor_pass_seconds", lambda c: 60):
            c = SimpleNamespace(release=PRODUCT_ROOT, state=Path(folder))
            run_delivery.write_needs(c, listed, 1, time.monotonic(), document)
            written = json.loads((Path(folder) / "needs-you.json").read_text(encoding="utf-8"))
        self.assertEqual((written["summary"], written["summaryAll"]), (summary(SEAT_A), summary(None)))
        # A third owner is counted too, each after the reader's own.
        row(document, "lane-3").update(state="working", focus="its schema", waitingOn="lead")
        listed = self.said(document, [*run_delivery.lane_needs(document["state"]),
                                      item("drafts", "operator", fields={"subjects": ["APP-1"]})])
        self.assertEqual(summary(SEAT_A), "1 thing needs you; 1 more needs the lead and 1 more needs Ben, and all of "
                                          "them are holding up the finish.")
        self.assertEqual(summary(None), "1 thing needs Ama; 1 more needs Ben and 1 more needs Ama's lead, and all of "
                                        "them are holding up the finish.")

    def test_the_summary_leads_with_the_readers_own_call_even_when_it_is_the_leads(self) -> None:
        document = shared(record())
        listed = self.said(document, [item("drafts", "operator", fields={"subjects": ["APP-1"]}),
                                      item("paused", fields={"reason": "a break"})])
        seats = run_delivery.need_seats(self.release, document)
        self.assertEqual(run_delivery.needs_summary(self.release, listed, seats, SEAT_A),
                         "1 thing needs the lead; 1 more needs Ben, and all of them are holding up the finish.")
        self.assertEqual(run_delivery.needs_summary(self.release, listed, seats, SEAT_B),
                         "1 thing needs you; 1 more needs Ama's lead, and all of them are holding up the finish.")

    def test_with_no_viewer_an_item_with_no_seat_keeps_its_place_behind_the_persons_calls(self) -> None:
        seats = run_delivery.need_seats(self.release, shared(record()))
        listed = [{"holding": True, "who": "operator", "seat": SEAT_B}, {"holding": True, "who": "lead"}]
        self.assertEqual(run_delivery.needs_summary(self.release, listed, seats),
                         "1 thing needs Ben; 1 more needs the lead, and all of them are holding up the finish.")

    def test_a_count_of_the_pieces_waiting_reaches_every_reading(self) -> None:
        document = shared(record())
        queue(document, "APP-1", "stopped")
        items = run_delivery.record_needs(document, [])
        items += run_delivery.waits_needing(self.release, document, items)
        [said] = self.said(document, items)
        self.assertEqual([said[name]["why"] for name in ("said", "saidAll", "saidRole")], ["2 pieces wait on it."] * 3)

    def test_the_supervisor_writes_the_list_from_the_record_its_pass_read(self) -> None:
        # The summary's seats come from the same read as the items' stamps: write_needs takes that read.
        self.assertEqual(list(inspect.signature(run_delivery.write_needs).parameters)[-1], "doc")
        self.assertIs(inspect.signature(run_delivery.write_needs).parameters["doc"].default, inspect.Parameter.empty)
        source = inspect.getsource(run_delivery.Supervisor.one_pass)
        self.assertIn('write_needs(c, derived["needs"], number, started, derived["doc"])', source)


class ListeningTests(unittest.TestCase):
    """While no lead-wait runs, "Needs you" says who can't reach the lead, from the table, with no command in it."""

    def said(self, lanes: list[tuple[str, str]], queue: list[dict] | None = None) -> dict:
        state = {"lanes": [{"id": lane, "state": state} for lane, state in lanes], "queue": queue or []}
        return run_delivery.listening_words(SimpleNamespace(release=PRODUCT_ROOT), state)

    def test_one_lane_and_several_lanes_cant_reach_the_lead(self) -> None:
        self.assertEqual(self.said([("lane-1", "idle"), ("lane-2", "working")]),
                         {"text": "Lane 2 can't reach the lead. A hand-off or question from it will wait unseen until the "
                                  "lead is watching again.", "clears": "the lead is watching again"})
        self.assertEqual(self.said([("lane-1", "working"), ("lane-2", "reviewing")])["text"],
                         "Lane 1 and lane 2 can't reach the lead. A hand-off or question from them will wait unseen "
                         "until the lead is watching again.")
        self.assertTrue(self.said([("lane-1", "working"), ("lane-2", "reviewing"), ("lane-3", "blocked")])["text"]
                        .startswith("Lane 1, lane 2 and lane 3 can't reach the lead."))

    def test_a_lane_with_a_name_is_called_by_it_and_with_no_lane_at_work_it_names_the_queued_piece(self) -> None:
        self.assertTrue(self.said([("api", "working")])["text"].startswith("Api can't reach the lead."))

    def test_each_listener_item_is_headed_and_cleared_by_its_own_words(self) -> None:
        # The listener item while nobody listens, and the one while a wake is unread, share a kind: each row reads its
        # headline and what clears it from the item's own fields, so an unread wake is never headed "isn't listening".
        release = SimpleNamespace(release=PRODUCT_ROOT)
        heads = {name: run_delivery.listening_said(release, name) for name in ("head", "unreadHead")}
        self.assertEqual(heads, {"head": "The lead isn't listening", "unreadHead": "The lead hasn't read its wakes"})
        unread = run_delivery.unread_listening(release, [{"wake": 1, "woke": "event"}])
        items = [{"holding": False, "source": "s", "text": unread["text"], "clears": unread["clears"], "kind": "listener",
                  "who": "lead", "fields": {"detail": unread["text"], "head": heads["unreadHead"], "until": unread["clears"]}}]
        [said] = run_delivery.say_needs(release, record(), items)
        self.assertEqual((said["said"]["headline"], said["said"]["clears"]),
                         ("The lead hasn't read its wakes", "Clears when the lead has read its wakes."))

    def test_an_unread_wake_counts_the_wakes_and_names_the_latest_and_what_woke_it(self) -> None:
        unread = lambda *wakes: run_delivery.unread_listening(SimpleNamespace(release=PRODUCT_ROOT), list(wakes))
        self.assertEqual(unread({"wake": 3, "ok": True, "woke": "event"}),
                         {"text": "The lead hasn't read wake 3 of its wait (event). What woke it may need the lead.",
                          "clears": "the lead has read its wakes"})
        self.assertEqual(unread({"wake": 3, "woke": "event"}, {"wake": 4, "ok": False, "code": "wait_unreadable"})["text"],
                         "The lead hasn't read 2 wakes of its wait, the latest wake 4 (a failed wait). What woke them may "
                         "need the lead.")
        self.assertEqual(self.said([("lane-1", "idle")], [{"subject": "APP-1", "stage": "queued"}])["text"],
                         "A piece in the queue can't reach the lead. If it lands or stops, nothing will tell the lead "
                         "until it is watching again.")

    def test_the_item_names_no_command(self) -> None:
        said = self.said([("lane-1", "working")])
        for words in ("lead-wait", "run_delivery", "python"):
            self.assertNotIn(words, said["text"] + said["clears"])


class NextTests(unittest.TestCase):
    """`next` calls a story blocked for the same cause and on that `waits` gives it."""

    def ranked(self, document: dict, lane: str, snapshot: dict | None = None) -> dict:
        return {entry["subject"]: entry for entry in state_tool.next_for_lane(document["state"], lane, snapshot, None)}

    def test_with_no_snapshot_an_order_wait_and_a_files_wait_each_block_and_no_wait_does_not(self) -> None:
        document = record()
        for subject in ("APP-2", "APP-3", "APP-4"):
            planned(document, subject)["lane"] = None
        ranked = self.ranked(document, "lane-1")
        derived = {wait["subject"]: shape([wait]) for wait in state_tool.waits(document) if wait["subject"].startswith("APP")}
        for subject in ("APP-2", "APP-3"):
            self.assertEqual((ranked[subject]["blocked"], shape(ranked[subject]["waits"])), (True, derived[subject]))
        self.assertEqual(derived, {"APP-2": [("order", "APP-1")], "APP-3": [("files", "APP-1")]})
        self.assertEqual((ranked["APP-4"]["blocked"], ranked["APP-4"]["waits"]), (False, []))
        self.assertTrue(ranked["APP-4"]["listed"])

    def test_a_wait_the_record_holds_stays_a_blocker_when_the_tracker_calls_its_target_completed(self) -> None:
        document = record()
        planned(document, "APP-2")["lane"] = None
        snapshot = {"items": [{"subject": "APP-1", "state": "completed"}, {"subject": "APP-2", "state": "backlog"}]}
        entry = self.ranked(document, "lane-1", snapshot)["APP-2"]
        self.assertEqual((entry["blocked"], shape(entry["waits"])), (True, [("order", "APP-1")]))
        self.assertIn("blocked by APP-1", entry["reason"])

    def test_with_a_snapshot_it_still_adds_the_trackers_blocked_by(self) -> None:
        document = record()
        planned(document, "APP-4")["lane"] = None
        snapshot = {"items": [{"subject": "APP-4", "state": "backlog", "blockedBy": ["APP-9"]},
                              {"subject": "APP-9", "state": "started"}]}
        entry = self.ranked(document, "lane-1", snapshot)["APP-4"]
        self.assertTrue(entry["blocked"])
        self.assertIn("blocked by APP-9", entry["reason"])


class SiblingWaitTests(unittest.TestCase):
    """An `after` key that names another repository's story: a sibling delivery's, or, in a record with no siblings,
    nothing this record can see."""

    def ranked(self, document: dict, lane: str, snapshot: dict | None = None) -> dict:
        return {entry["subject"]: entry for entry in state_tool.next_for_lane(document["state"], lane, snapshot, None)}

    def test_without_siblings_an_after_key_outside_the_record_raises_no_wait_and_next_offers_the_story(self) -> None:
        """Scenario 18, pinned before any change: today's behaviour for every record without siblings."""
        document = record()
        planned(document, "APP-4")["lane"] = None
        planned(document, "APP-4")["after"] = ["MOB-7"]
        self.assertNotIn("siblings", document["state"])
        self.assertEqual(of(document, "APP-4"), [])
        entry = self.ranked(document, "lane-1")["APP-4"]
        self.assertEqual((entry["blocked"], entry["waits"]), (False, []))
        # A record whose last sibling was removed keeps an empty list, and behaves as one that never had any.
        document["state"]["siblings"] = []
        self.assertEqual(state_tool.state_errors(document["state"]), [])
        self.assertEqual(of(document, "APP-4"), [])
        self.assertFalse(self.ranked(document, "lane-1")["APP-4"]["blocked"])

    # -- a record with siblings ------------------------------------------------------------------------------------

    LINK = "https://views.example.com/d/" + "a" * 64
    READ_AT = "2026-11-18T10:05:00Z"

    def sibling(self, name: str = "mobile", outcome: str | None = "read", stage: str = "building",
                subject: str = "MOB-7") -> dict:
        row = {"name": name, "link": f"https://{name}.example.com/d/{'a' * 64}", "addedAt": "2026-11-18T10:00:00Z"}
        if outcome is not None:
            row.update(lastOutcome=outcome, lastAttemptAt="2026-11-18T10:20:00Z", readAt=self.READ_AT,
                       stories=[{"subject": subject, "title": "The mobile story", "stage": stage}])
        return row

    def after_sibling(self, *rows: dict, key: str = "MOB-7") -> dict:
        """The fixture record with APP-4, unassigned, after ``key``, and these siblings."""
        document = record()
        planned(document, "APP-4")["lane"] = None
        planned(document, "APP-4")["after"] = [key]
        document["state"]["meta"]["trackerParent"] = "EPIC-1"
        document["state"]["siblings"] = list(rows)
        self.assertEqual(state_tool.state_errors(document["state"]), [])
        return document

    def needs(self, document: dict) -> list[dict]:
        return run_delivery.waits_needing(SimpleNamespace(release=PRODUCT_ROOT), document, [])

    def test_a_story_after_a_siblings_unlanded_story_waits_and_next_doesnt_offer_it(self) -> None:
        """Scenario 19."""
        [wait] = of(self.after_sibling(self.sibling()), "APP-4")
        self.assertEqual({key: wait[key] for key in ("on", "cause", "stage", "frees", "needsSomeone", "words")},
                         {"on": "MOB-7", "cause": "sibling", "stage": "building", "frees": "landed",
                          "needsSomeone": False, "words": "Waits for MOB-7 to land in mobile. Building."})
        entry = self.ranked(self.after_sibling(self.sibling()), "lane-1")["APP-4"]
        self.assertEqual((entry["blocked"], shape(entry["waits"])), (True, [("sibling", "MOB-7")]))
        self.assertIn("blocked by MOB-7", entry["reason"])
        self.assertEqual(self.needs(self.after_sibling(self.sibling())), [])

    def test_a_fresh_read_showing_it_landed_frees_the_story_and_wakes_the_lead_with_no_lead_command(self) -> None:
        """Scenarios 20 and 21, through reconcile on a record on disk: two stale reads keep the wait, saying when the
        sibling was last read; a fresh read lands it, and the lead's wait returns on sibling.landed."""
        with tempfile.TemporaryDirectory(prefix="sibling-wait-") as folder:
            directory = Path(folder) / "record"
            document = self.after_sibling()
            directory.mkdir()
            (directory / "state.json").write_text(json.dumps(document["state"]))
            # The fixture's journal is a reader's sketch, not a writer's: the record on disk starts with none.
            (directory / "journal.jsonl").write_text("")
            state_tool.set_sibling(directory, name="mobile", link=self.LINK)

            def apply(stage: str, outcome: str = "read", age: float = 0) -> None:
                read_at = (datetime.datetime.now(datetime.timezone.utc)
                           - datetime.timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
                entry = {"name": "mobile", "link": self.LINK, "readAt": read_at, "outcome": outcome,
                         "trackerParent": "EPIC-1", "stale": outcome == "stale", "terminal": False,
                         "stories": [{"subject": "MOB-7", "title": "The mobile story", "stage": stage}]}
                path = Path(folder) / "siblings.json"
                path.write_text(json.dumps({"schemaVersion": "sibling-snapshot/1", "takenAt": read_at, "siblings": [entry]}))
                state_tool.reconcile(directory, [path])

            def shown() -> dict:
                return {"state": state_tool.read_state(directory), "journal": state_tool.read_journal(directory)}

            apply("building")
            for stale in (dict(outcome="stale"), dict(age=2000)):
                with self.subTest(stale=stale):
                    apply("merged", **stale)
                    began = shown()["state"]["siblings"][0]["lastAttemptAt"]
                    [wait] = of(shown(), "APP-4")
                    self.assertEqual(wait["words"], f"Waits for MOB-7 to land in mobile. Stale since {began}.")
                    self.assertTrue(self.ranked(shown(), "lane-1")["APP-4"]["blocked"])
            after = shown()["journal"][-1]["id"]
            apply("merged")
            self.assertEqual(of(shown(), "APP-4"), [])
            entry = self.ranked(shown(), "lane-1")["APP-4"]
            self.assertEqual((entry["blocked"], entry["waits"]), (False, []))
            code, woke = state_tool.wait_for_lead(directory, after=after, timeout=5, poll=0.01,
                                                   read_machine=lambda _: {"cores": 16, "load5": 1.0, "diskFreeBytes": 500 * 2**30, "swapUsedBytes": 2**30},
                                                   sleep=lambda _: None)
            self.assertEqual(code, 0, woke)
            self.assertIn("sibling.landed", [event["kind"] for event in woke["events"]])
            # No lead command ran: the journal holds no entry of the lead's since the sibling was named.
            self.assertEqual([entry["kind"] for entry in shown()["journal"][-1:]], ["sibling.landed"])

    def test_a_key_no_sibling_holds_needs_the_lead_only_when_every_same_epic_sibling_is_read(self) -> None:
        """Scenario 22."""
        cases = {
            "read": ((self.sibling(),), True, "Waits for ZZZ-1, which no story here or sibling lists: add the sibling, "
                                              "or fix the key."),
            "unavailable": ((self.sibling(outcome="unavailable"),), False,
                            "Waits for ZZZ-1, which no story here holds; mobile hasn't been read yet."),
            "never read": ((self.sibling(outcome=None),), False,
                           "Waits for ZZZ-1, which no story here holds; mobile hasn't been read yet."),
            "read, beside one not fresh": ((self.sibling(), self.sibling("web", outcome="unavailable", subject="WEB-1")),
                                           False, "Waits for ZZZ-1, which no story here holds; web hasn't been read yet."),
            "read, beside another epic's": ((self.sibling(), self.sibling("web", outcome="other-epic", subject="ZZZ-1")),
                                            True, "Waits for ZZZ-1, which no story here or sibling lists: add the "
                                                  "sibling, or fix the key."),
        }
        for name, (rows, needed, words) in cases.items():
            with self.subTest(case=name):
                document = self.after_sibling(*rows, key="ZZZ-1")
                [wait] = of(document, "APP-4")
                self.assertEqual((wait["cause"], wait["on"], wait["needsSomeone"], wait["words"]),
                                 ("sibling", "ZZZ-1", needed, words))
                self.assertTrue(self.ranked(document, "lane-1")["APP-4"]["blocked"])
                listed = [item for item in self.needs(document) if item.get("kind") == "sibling"]
                self.assertEqual([(item["subject"], item["text"]) for item in listed],
                                 [("APP-4", words)] if needed else [])
        said = run_delivery.say_needs(SimpleNamespace(release=PRODUCT_ROOT), self.after_sibling(self.sibling(), key="ZZZ-1"),
                                      [item for item in self.needs(self.after_sibling(self.sibling(), key="ZZZ-1"))
                                       if item.get("kind") == "sibling"])
        self.assertEqual(said[0]["said"]["headline"], "APP-4 comes after ZZZ-1, which no sibling lists")

    def test_the_trackers_blocker_and_the_siblings_read_must_both_say_done(self) -> None:
        """Scenario 23."""
        for stage in ("merged", "settled"):
            with self.subTest(stage=stage):
                done = self.after_sibling(self.sibling(stage=stage))
                self.assertEqual(of(done, "APP-4"), [])
                self.assertFalse(self.ranked(done, "lane-1")["APP-4"]["blocked"])
        landed = self.after_sibling(self.sibling(stage="merged"))
        snapshot = {"items": [{"subject": "APP-4", "state": "backlog", "blockedBy": ["MOB-7"]},
                              {"subject": "MOB-7", "state": "started"}]}
        self.assertTrue(self.ranked(landed, "lane-1", snapshot)["APP-4"]["blocked"])
        snapshot["items"][1]["state"] = "completed"
        self.assertFalse(self.ranked(landed, "lane-1", snapshot)["APP-4"]["blocked"])
        # The tracker done, the sibling not: still blocked.
        self.assertTrue(self.ranked(self.after_sibling(self.sibling()), "lane-1", snapshot)["APP-4"]["blocked"])

    def test_the_plans_order_in_the_hints_is_met_once_the_siblings_story_reads_landed(self) -> None:
        """Scenario 20 with lead-hints' shape: the hints name every after key as a blocker."""
        hints = {"items": {"APP-4": {"blockers": ["MOB-7"]}}}
        ranked = lambda document, snapshot: {entry["subject"]: entry for entry in
                                             state_tool.next_for_lane(document["state"], "lane-1", snapshot, hints)}
        landed, building = self.after_sibling(self.sibling(stage="merged")), self.after_sibling(self.sibling())
        for stage in ("merged", "settled"):
            done = self.after_sibling(self.sibling(stage=stage))
            for snapshot in (None, {"items": [{"subject": "APP-4", "state": "backlog"}]},
                             {"items": [{"subject": "APP-4", "state": "backlog"}, {"subject": "MOB-7", "state": "started"}]}):
                with self.subTest(stage=stage, snapshot=snapshot):
                    self.assertFalse(ranked(done, snapshot)["APP-4"]["blocked"], ranked(done, snapshot)["APP-4"]["reason"])
                    self.assertTrue(ranked(building, snapshot)["APP-4"]["blocked"])
        # The tracker's blockedBy still has to say done itself (Decision 13).
        blocked_by = {"items": [{"subject": "APP-4", "state": "backlog", "blockedBy": ["MOB-7"]},
                                {"subject": "MOB-7", "state": "started"}]}
        self.assertTrue(ranked(landed, blocked_by)["APP-4"]["blocked"])
        # Another epic's sibling frees nothing, though it shows the story landed: here the unlisted wait holds it.
        self.assertTrue(ranked(self.after_sibling(dict(self.sibling(stage="merged"), lastOutcome="other-epic")),
                               None)["APP-4"]["blocked"])

    def test_a_hints_blocker_only_another_epics_sibling_shows_landed_stays_open(self) -> None:
        """No after key names it, so no wait does: next alone decides, and another epic's read frees nothing."""
        document = self.after_sibling(dict(self.sibling(stage="merged"), lastOutcome="other-epic"))
        planned(document, "APP-4").pop("after")
        self.assertEqual(of(document, "APP-4"), [])
        [entry] = [entry for entry in state_tool.next_for_lane(document["state"], "lane-1", None,
                                                              {"items": {"APP-4": {"blockers": ["MOB-7"]}}})
                   if entry["subject"] == "APP-4"]
        self.assertTrue(entry["blocked"], entry["reason"])

    def test_a_wait_on_a_sibling_not_fresh_says_since_when_its_outcome_began(self) -> None:
        """Read fresh and unchanged for two hours, then unavailable: the wait gives the time it turned unavailable,
        never the time of the last read that changed it. A wait on a fresh sibling says nothing about time."""
        row = self.sibling()
        row.update(readAt="2026-11-18T10:05:00Z", lastOutcome="unavailable", lastAttemptAt="2026-11-18T12:05:00Z")
        [wait] = of(self.after_sibling(row), "APP-4")
        self.assertEqual(wait["words"], "Waits for MOB-7 to land in mobile. Couldn't be read since 2026-11-18T12:05:00Z.")
        self.assertNotIn("10:05", wait["words"])
        for outcome, said in (("stale", "Stale since"), ("incompatible", "Needs a compatible snapshot since")):
            with self.subTest(outcome=outcome):
                [wait] = of(self.after_sibling(dict(row, lastOutcome=outcome)), "APP-4")
                self.assertEqual(wait["words"], f"Waits for MOB-7 to land in mobile. {said} 2026-11-18T12:05:00Z.")
        # A row edited by hand, with stories but no outcome or attempt: the sentence falls back to readAt.
        bare = self.sibling()
        del bare["lastOutcome"], bare["lastAttemptAt"]
        [wait] = of(self.after_sibling(bare), "APP-4")
        self.assertEqual(wait["words"], f"Waits for MOB-7 to land in mobile. Not read fresh since {self.READ_AT}.")
        [fresh] = of(self.after_sibling(self.sibling()), "APP-4")
        self.assertEqual(fresh["words"], "Waits for MOB-7 to land in mobile. Building.")
        self.assertNotRegex(fresh["words"], r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

    def test_an_idle_lane_next_on_the_story_says_it_waits_on_the_sibling(self) -> None:
        document = self.after_sibling(self.sibling())
        planned(document, "APP-4")["lane"] = "lane-1"
        planned(document, "APP-2")["lane"] = "lane-3"
        lane = [wait for wait in state_tool.waits(document) if wait["subject"] == "lane-1"]
        self.assertEqual([(wait["cause"], wait["words"]) for wait in lane],
                         [("sibling", "Lane 1 is next on APP-4, which waits for MOB-7 to land in mobile.")])


class PurityTests(unittest.TestCase):
    """The same record and table always give the same waits: no clock, no network, no other file."""

    def test_with_the_clock_the_network_and_every_other_open_raising_the_same_record_gives_the_same_waits_twice(self):
        document = record()
        journal(document, "story.held", "APP-4", {"text": "the budget"})
        table = str(state_tool.WAIT_WORDS_FILE)
        real_open, real_io_open = builtins.open, io.open

        def guarded(opener):
            def opened(file, *args, **kwargs):
                if str(file) != table:
                    raise AssertionError(f"waits opened {file}")
                return opener(file, *args, **kwargs)
            return opened

        def refused(*args, **kwargs):
            raise AssertionError("waits read the clock or the network")

        expected = state_tool.waits(record() | {"journal": document["journal"]})
        with mock.patch.object(builtins, "open", guarded(real_open)), mock.patch.object(io, "open", guarded(real_io_open)), \
                mock.patch.object(os, "open", refused), mock.patch.object(time, "time", refused), \
                mock.patch.object(time, "monotonic", refused), mock.patch.object(socket, "socket", refused), \
                mock.patch.object(state_tool, "now", refused), \
                mock.patch.object(state_tool.datetime, "datetime", SimpleNamespace(now=refused, utcnow=refused,
                                                                                    fromisoformat=refused)):
            first = state_tool.waits(document)
            second = state_tool.waits(document)
        self.assertEqual(first, second)
        self.assertEqual(first, expected)
        self.assertTrue(first)


class TableTests(unittest.TestCase):
    """Every sentence comes from one table, and every view prints it as it is."""

    def test_the_table_is_canonical_json_and_every_template_fills(self) -> None:
        raw = WORDS.read_text(encoding="utf-8")
        table = json.loads(raw)
        self.assertEqual(json.dumps(table, indent=2, ensure_ascii=False) + "\n", raw)
        self.assertEqual(table["schemaVersion"], "wait-words/1")
        for group in ("stages", "waits", "lanes", "holding", "needsYou", "listening"):
            self.assertIn("templates", table[group])
        self.assertEqual(set(table["listening"]["templates"]), {"text", "clears", "head", "unread", "unreadClears",
                                                                "unreadHead"})
        self.assertEqual(set(table["waits"]["templates"]), {"order", "queued", "sibling", "files", "claim", "slot", "review",
                                                             "held"})
        self.assertEqual(set(table["lanes"]["templates"]), {"order", "queued", "sibling", "files", "claim", "held",
                                                             "waiting"})
        self.assertEqual(set(table["needsYou"]["templates"]), {"count", "free", "stopped", "headline", "why", "clears", "who",
                                                               "whom", "part", "more", "shared", "summary", "heading",
                                                               "holding", "age", "overdue", "leadOverdue", "leftOpen"})
        self.assertEqual(state_tool.wait_said(table, "needsYou", "leadOverdue",
                                              {"since": "2026-12-03T08:00:00Z", "headline": "FX-2 was stopped"}),
                         "The lead hasn't acted on this since 2026-12-03T08:00:00Z: FX-2 was stopped")
        self.assertEqual(state_tool.wait_said(table, "needsYou", "count", {"count": 1}), "1 piece waits on it.")
        self.assertEqual(state_tool.wait_said(table, "needsYou", "count", {"count": 3}), "3 pieces wait on it.")

    def test_every_cause_a_wait_gives_is_one_the_table_orders(self) -> None:
        self.assertEqual(state_tool.WAIT_CAUSES,
                         ("order", "queued", "sibling", "files", "lane", "claim", "slot", "review", "held"))


def marked(table: dict) -> dict:
    """The table with every template string carrying its own marker, ⟦group.name[.case]⟧, ahead of its words."""
    copied = copy.deepcopy(table)
    for group, value in copied.items():
        if not isinstance(value, dict) or "templates" not in value:
            continue
        for name, template in value["templates"].items():
            if isinstance(template, dict):
                template["cases"] = {case: f"⟦{group}.{name}.{case}⟧ {words}" for case, words in template["cases"].items()}
                template["otherwise"] = f"⟦{group}.{name}⟧ {template['otherwise']}"
            else:
                value["templates"][name] = f"⟦{group}.{name}⟧ {template}"
    return copied


# The fixed words of the real templates, each of which a view may show only inside a marked sentence.
FIXED = ("Waits for", "Starts on", "starts on it when", "before it finishes", "Held by the lead", "is next on", "Waited on by", "free to start", "pieces wait on it",
         "piece waits on it", "was stopped.", "can't reach the lead", "watching again")
MARK = re.compile(r"⟦([a-zA-Z]+\.[a-zA-Z]+(?:\.[a-zA-Z0-9]+)?)⟧")


class MarkerTests(unittest.TestCase):
    """With each template marked, every wait sentence on a view carries its template's marker, and no view shows one
    without: the views print the derivation's words and build no sentence of their own."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.copy = Path(folder.name) / "wait-words.json"
        self.copy.write_text(json.dumps(marked(json.loads(WORDS.read_text(encoding="utf-8"))), ensure_ascii=False),
                             encoding="utf-8")
        # Every loaded copy of the state tool, so a module another test loaded first reads the marked table too.
        copies = {id(module): module for module in (state_tool, views.review_state, *list(sys.modules.values()))
                  if getattr(module, "WAIT_WORDS_FILE", None) is not None and hasattr(module, "load_wait_words")}
        for module in copies.values():
            patcher = mock.patch.object(module, "WAIT_WORDS_FILE", self.copy)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.document = record()
        journal(self.document, "story.held", "APP-4", {"text": "the budget"})
        row(self.document, "lane-2")["state"] = "idle"
        # A lane waiting on a story before it finishes its own.
        self.document["state"]["lanes"].append({"id": "lane-4", "title": "Spare", "focus": "", "state": "waiting",
                                                "waitingOn": "APP-1", "since": "2026-11-17T10:00:00Z",
                                                "waitingFrom": {"state": "working", "at": "2026-11-17T11:00:00Z"}})
        self.document["state"]["planned"].append({"subject": "APP-5", "title": "Spare work", "lane": "lane-4",
                                                  "stage": "building"})

    def check(self, shown: str, sentences: list[str]) -> None:
        """Every sentence is shown whole, carrying its marker; what is left once they are taken out holds no wait words."""
        rest = shown
        for sentence in sentences:
            self.assertRegex(sentence, MARK)
            self.assertIn(sentence, shown)
            rest = rest.replace(sentence, "")
        for words in FIXED:
            self.assertNotIn(words, rest)

    def sentences(self, document: dict) -> list[str]:
        return [wait["words"] for name in ("waits", "waitedOn") for wait in document[name]]

    def test_every_template_this_record_reaches_carries_its_own_marker(self) -> None:
        document = render_state.with_waits(self.document)
        reached = {MARK.search(words).group(1) for words in self.sentences(document)}
        self.assertEqual(reached, {"waits.order", "waits.files", "waits.held", "lanes.order", "lanes.files", "lanes.held",
                                   "lanes.waiting", "holding.story"})
        stage = next(wait["words"] for wait in document["waits"] if wait["cause"] == "order" and wait["subject"] == "APP-2")
        self.assertIn("⟦stages.where.review⟧", stage)

    def test_the_markdown_view_shows_every_wait_sentence_with_its_marker_and_words_none_itself(self) -> None:
        document = render_state.with_waits(self.document)
        self.check(render_state.render_markdown(self.document), self.sentences(document))

    def test_the_built_in_page_carries_every_wait_sentence_with_its_marker(self) -> None:
        document = render_state.with_waits(self.document)
        page = render_state.render_static_page(self.document)
        embedded = re.search(r'<script type="application/json" id="delivery-state">(.*?)</script>', page, re.S).group(1)
        shown = json.loads(embedded)
        self.assertEqual(shown["waits"], document["waits"])
        self.assertEqual(shown["waitedOn"], document["waitedOn"])
        # The page's own script holds no wait sentence: it prints the embedded words.
        script = page[page.index("<script>"):] if "<script>" in page else page
        for words in FIXED:
            self.assertNotIn(words, script.replace(embedded, ""))

    def test_the_live_page_carries_every_wait_sentence_with_its_marker(self) -> None:
        data = views.line_map_data(self.document, {}, config(), theme_key="t", history=None)
        self.assertEqual(self.sentences(data["document"]), self.sentences(render_state.with_waits(self.document)))
        script = (PRODUCT_ROOT / "skills/delivery-views/assets/line-map.js").read_text(encoding="utf-8")
        for words in FIXED:
            self.assertNotIn(words, script)

    def test_needs_you_says_its_forms_from_the_table(self) -> None:
        document = self.document
        merge(document, "APP-1")
        planned(document, "APP-4")["after"] = []
        row(document, "lane-2")["state"] = "working"
        added = run_delivery.waits_needing(SimpleNamespace(release=PRODUCT_ROOT), document, [])
        self.assertTrue(added)
        for item in added:
            self.assertRegex(item["text"], r"⟦needsYou\.free⟧")
        for count, marker in ((1, "listening.unread.1"), (2, "listening.unread")):
            said = run_delivery.unread_listening(SimpleNamespace(release=PRODUCT_ROOT),
                                                 [{"wake": n, "woke": "event"} for n in range(1, count + 1)])
            self.assertRegex(said["text"], rf"^⟦{re.escape(marker)}⟧ ")
            self.assertRegex(said["clears"], r"^⟦listening\.unreadClears⟧ ")
        for lanes, queued, marker in (([("lane-1", "working")], [], "listening.text.1"),
                                      ([("lane-1", "working"), ("lane-2", "working")], [], "listening.text"),
                                      ([], [{"subject": "APP-1", "stage": "queued"}], "listening.text.0")):
            listening = run_delivery.listening_words(SimpleNamespace(release=PRODUCT_ROOT), {
                "lanes": [{"id": lane, "state": state} for lane, state in lanes], "queue": queued})
            self.assertRegex(listening["text"], rf"^⟦{re.escape(marker)}⟧ ")
            self.assertRegex(listening["clears"], r"^⟦listening\.clears⟧ ")
        stopped = record()
        queue(stopped, "APP-1", "stopped")
        [item] = run_delivery.waits_needing(SimpleNamespace(release=PRODUCT_ROOT), stopped, [])
        self.assertRegex(item["text"], r"^⟦needsYou\.stopped⟧ APP-1 was stopped\. ⟦needsYou\.count⟧ 2 pieces wait on it\.$")

    def test_every_word_of_a_needs_you_row_and_of_the_list_is_the_tables(self) -> None:
        document = self.document
        queue(document, "APP-1", "stopped")
        row(document, "lane-3").update(state="blocked", focus="its schema", waitingOn="operator")
        release = SimpleNamespace(release=PRODUCT_ROOT)
        items = run_delivery.lane_needs(document["state"]) + run_delivery.record_needs(document, [])
        said = run_delivery.say_needs(release, document, items + run_delivery.waits_needing(release, document, items))
        self.assertEqual({item["kind"] for item in said}, {"laneBlocked", "stopped"})
        for item in said:
            for name, words in item["said"].items():
                self.assertRegex(words, rf"^⟦needsYou\.{name}(\.[a-zA-Z0-9]+)?⟧", (item["kind"], name))
        self.assertRegex(run_delivery.needs_summary(release, said), r"^⟦needsYou\.summary\.one⟧ ⟦needsYou\.part\.1⟧ 1 thing needs ⟦needsYou\.whom\.operator⟧ you")
        self.assertEqual(run_delivery.needs_words(release), {"heading": "⟦needsYou.heading⟧ Waiting on someone",
                                                             "holding": "⟦needsYou.holding⟧ Holding up the finish",
                                                             "age": "⟦needsYou.age⟧ for {age}"})


class WrapperTests(unittest.TestCase):
    """The wrapper every view and the live stream read carries the waits beside the story."""

    def test_the_wrapper_adds_the_waits_and_who_waits_on_what(self) -> None:
        document = render_state.with_waits(record())
        self.assertEqual(document["waits"], state_tool.waits(record()))
        self.assertEqual(document["waitedOn"], state_tool.waited_on(record(), document["waits"]))

    def test_a_record_that_waits_on_nothing_reads_as_it_did(self) -> None:
        document = record()
        merge(document, "APP-1")
        self.assertEqual(render_state.with_waits(document), document)
        self.assertEqual(views.with_waits(document), document)

    def test_a_wait_is_gone_from_every_view_once_what_frees_it_happens(self) -> None:
        document = record()
        before = render_state.render_markdown(document)
        self.assertIn("Waits for APP-1 to land. It is in review, round 2.", before)
        self.assertIn("Lane 1 is next on APP-2", before)
        merge(document, "APP-1")
        after = render_state.render_markdown(document)
        for words in FIXED:
            self.assertNotIn(words, after)


if __name__ == "__main__":
    unittest.main()
