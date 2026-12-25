"""The machine ledger: claims, admission, measured costs and capacity, shared by every repository on a machine."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/orchestrate-work/scripts"
MACHINE = SCRIPTS / "machine.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests  # noqa: E402

if os.name != "nt":
    import fcntl


def _load(name: str, path: Path):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path.parent))


machine = _load("machine", MACHINE)
state_tool = sys.modules["delivery_state"]


class FakeClock:
    def __init__(self) -> None:
        self.moment = 1_800_000_000.0

    def __call__(self) -> float:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += seconds


def run(seconds: float, cpu: float | None, result: str = "passed"):
    return machine.Measured(0 if result == "passed" else 1, seconds, cpu, result)


class LedgerCase(unittest.TestCase):
    """Each test has its own machine directory, with capacity written explicitly, and an injected clock and sleep."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "machine"
        patched = mock.patch.dict(os.environ, {machine.DIRECTORY_VARIABLE: str(self.directory)})
        patched.start()
        self.addCleanup(patched.stop)
        os.environ.pop(machine.CLAIM_VARIABLE, None)
        self.clock = FakeClock()
        self.err = io.StringIO()
        self.ledger = machine.Ledger(self.directory, clock=self.clock, sleep=self.clock.sleep, stderr=self.err)
        self.set_capacity(4)

    def set_capacity(self, slots: int) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "capacity.json").write_text(json.dumps(
            {"schemaVersion": "machine-capacity/1", "slots": slots, "setAt": "2026-11-20T00:00:00Z",
             "why": "the test's own capacity"}, indent=2) + "\n", encoding="utf-8")

    def request(self, slots: int, label: str, **options: object):
        self.clock.sleep(1)
        claim = self.ledger.request(options.pop("kind", "run"), options.pop("subject", label), label=label,
                                    slots=slots, **options)
        self.addCleanup(claim.release)
        return claim

    def files(self) -> list[str]:
        return sorted(path.stem for path in (self.directory / "claims").glob("*.json"))

    def hold(self, path: Path) -> None:
        """Hold ``path``'s lock from another open file description, as another process would."""
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def history(self) -> list[dict]:
        return self.ledger.read_history()

    def assertShapes(self) -> None:
        def check(value: object, name: str) -> None:
            self.assertEqual(state_tool.validate(value, state_tool.load_schema(name)), [], name)

        for path in (self.directory / "claims").glob("*.json"):
            check(json.loads(path.read_text(encoding="utf-8")), "machine-claim/1")
        for name, schema in (("capacity.json", "machine-capacity/1"), ("costs.json", "machine-costs/1")):
            if (self.directory / name).exists():
                check(json.loads((self.directory / name).read_text(encoding="utf-8")), schema)
        for entry in self.history():
            check(entry, "machine-history/1")


@unittest.skipIf(os.name == "nt", "Windows is not validated")
class ClaimNamesTests(LedgerCase):
    """A claim names whose it is, and its holder hears of it before it waits."""

    def test_a_turns_claim_names_every_story_and_any_other_has_no_such_field(self) -> None:
        turn = self.request(1, "turn", kind="check", delivery="D", stories=["A-1", "A-2"])
        plain = self.request(1, "plain", kind="check", delivery="D", story="A-3")
        claims = {claim["id"]: claim for claim in self.ledger.reading()["running"]}
        self.assertEqual(claims[turn.id]["stories"], ["A-1", "A-2"])
        self.assertNotIn("stories", claims[plain.id])
        self.assertEqual((claims[plain.id]["delivery"], claims[plain.id]["story"]), ("D", "A-3"))
        self.assertShapes()

    def test_acquire_tells_of_the_claim_before_it_waits_and_gives_up_the_claim_when_the_telling_fails(self) -> None:
        holder = self.request(4, "holder")
        told: list = []

        def enqueued(claim) -> None:
            told.append((claim.admitted, claim.record["state"]))
            holder.release()

        with self.ledger.acquire("run", "later", slots=1, wait_seconds=20, enqueued=enqueued) as claim:
            self.assertTrue(claim.admitted)
        self.assertEqual(told, [(False, "waiting")])
        with self.assertRaises(RuntimeError):
            self.ledger.acquire("run", "broken", slots=1, enqueued=mock.Mock(side_effect=RuntimeError))
        self.assertEqual(self.files(), [])


@unittest.skipIf(os.name == "nt", "Windows is not validated")
class AdmissionTests(LedgerCase):
    def test_a_full_machine_makes_a_claim_wait_and_names_the_holder(self) -> None:
        self.ledger.record_cost(None, "run", "suite", run(600, 2400))
        holder = self.request(4, "suite", delivery="V26-1")
        self.assertTrue(holder.admitted)
        self.assertIsNotNone(holder.record["expectedEnd"])
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        self.assertFalse(late.poll())
        lines = self.err.getvalue().splitlines()
        self.assertEqual(len(lines), 1, "one line when it starts waiting, and none while nothing changes")
        self.assertIn(f"suite (delivery V26-1, 4 slots, expected end {holder.record['expectedEnd']})", lines[0])
        self.assertIn("4 of 4 in use", lines[0])
        self.assertIn("0 slots are free now.", lines[0])
        self.assertEqual(late.record["state"], "waiting")
        self.assertIsNone(late.record["admittedBy"])
        self.assertEqual(self.files(), sorted([holder.id, late.id]))
        self.assertShapes()

    def test_waiters_are_served_first_come_first_served_and_an_unmeasured_one_never_backfills(self) -> None:
        self.request(2, "first")
        large = self.request(3, "large")
        small = self.request(1, "small")
        self.assertFalse(large.poll())
        self.assertIn("2 slots are free now; a run of at most 2 would start at once.", self.err.getvalue())
        self.err.seek(0)
        self.err.truncate(0)
        self.assertFalse(small.poll())
        self.assertIn("1 waiter ahead", self.err.getvalue())
        self.assertIn("2 slots are free now.", self.err.getvalue())
        self.assertNotIn("would start at once", self.err.getvalue())

    def test_a_release_admits_the_waiter_by_capacity_and_the_history_keeps_the_wait(self) -> None:
        holder = self.request(4, "suite")
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        self.clock.sleep(30)
        holder.release()
        self.assertEqual(self.files(), [late.id])
        self.assertTrue(late.poll())
        self.assertEqual((late.record["state"], late.record["admittedBy"]), ("running", "capacity"))
        admitted = [entry for entry in self.history() if entry["event"] == "admitted" and entry["claim"] == late.id]
        self.assertEqual([entry["waitedSeconds"] for entry in admitted], [30.0])
        self.assertShapes()

    def test_now_runs_at_once_and_records_the_override(self) -> None:
        self.request(4, "suite")
        forced = self.request(1, "probe", now_why="x")
        self.assertTrue(forced.admitted)
        self.assertEqual((forced.record["admittedBy"], forced.record["why"]), ("now", "x"))
        overrides = [entry for entry in self.history() if entry["event"] == "override"]
        self.assertEqual([(entry["claim"], entry["admittedBy"], entry["why"]) for entry in overrides],
                         [(forced.id, "now", "x")])
        self.assertEqual(self.ledger.reading()["used"], 5)
        self.assertShapes()
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as stopped:
            machine.main(["run", "--now", "--", "true"], ledger=self.ledger)
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--now needs --why", said.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as stopped:
            # Capped, so a mutant that accepts --why alone ends this row instead of waiting on the full machine.
            machine.main(["run", "--why", "w", "--wait-seconds", "1", "--", "true"], ledger=self.ledger)
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("--why goes with --now", said.getvalue())

    def test_a_claim_whose_lock_nobody_holds_is_removed_whatever_its_pid(self) -> None:
        record = self._written(os.getpid())
        reading = self.ledger.reading()
        self.assertEqual((reading["used"], reading["running"]), (0, []))
        self.assertFalse(self.ledger.claim_path(record["id"]).exists())

    def test_a_claim_whose_lock_is_held_is_kept_whatever_its_pid(self) -> None:
        record = self._written(2 ** 22 + 12345)
        self.hold(self.ledger.claim_path(record["id"]))
        reading = self.ledger.reading()
        self.assertEqual(reading["used"], 3)
        self.assertEqual([claim["id"] for claim in reading["running"]], [record["id"]])
        self.assertTrue(self.ledger.claim_path(record["id"]).exists())

    def test_a_nested_claim_ignores_an_ancestor_whose_lock_nobody_holds(self) -> None:
        record = self._written(os.getpid())
        with mock.patch.dict(os.environ, {machine.CLAIM_VARIABLE: record["id"]}):
            own = self.request(4, "own")
        self.assertIsNotNone(own.record)
        self.assertEqual(own.record["admittedBy"], "capacity")
        self.assertNotIn("running under claim", self.err.getvalue())
        self.assertFalse(self.ledger.claim_path(record["id"]).exists())

    def _written(self, pid: int) -> dict:
        (self.directory / "claims").mkdir(parents=True, exist_ok=True)
        record = {"schemaVersion": "machine-claim/1", "id": "a" * 32, "state": "running", "slots": 3,
                  "exclusive": False, "kind": "run", "subject": "other", "label": "other", "repository": None,
                  "delivery": None, "story": None, "pid": pid, "enqueuedAt": "2026-11-20T00:00:00.000000Z",
                  "startedAt": "2026-11-20T00:00:00.000000Z", "expectedEnd": None,
                  "estimate": {"seconds": None, "slots": 3, "from": "none"}, "admittedBy": "capacity", "why": None}
        self.ledger.claim_path(record["id"]).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return record

    def test_a_claim_larger_than_capacity_runs_alone(self) -> None:
        large = self.request(6, "large")
        self.assertEqual(large.record["admittedBy"], "alone")
        small = self.request(1, "small")
        self.assertFalse(small.poll())
        large.release()
        self.assertTrue(small.poll())
        self.assertEqual(small.record["admittedBy"], "capacity")

    def test_an_earlier_waiter_goes_before_a_large_claim_arriving_at_a_release(self) -> None:
        first = self.request(1, "first", exclusive=True)
        waiter = self.request(1, "waiter")
        self.assertFalse(waiter.poll())
        first.release()
        large = self.request(6, "large")
        self.assertFalse(large.admitted)
        self.assertFalse(large.poll())
        self.assertTrue(waiter.poll())
        self.assertEqual(waiter.record["admittedBy"], "capacity")
        self.assertFalse(large.poll())
        waiter.release()
        self.assertTrue(large.poll())
        self.assertEqual(large.record["admittedBy"], "alone")

    def test_an_exclusive_claim_runs_when_nothing_else_does_and_holds_everything_else_back(self) -> None:
        small = self.request(1, "small")
        exclusive = self.request(1, "quiet", exclusive=True)
        self.assertFalse(exclusive.poll())
        later = self.request(1, "later")
        self.assertFalse(later.poll())
        small.release()
        self.assertTrue(exclusive.poll())
        self.assertEqual(exclusive.record["admittedBy"], "alone")
        self.assertFalse(later.poll())
        self.assertIn("0 slots are free now", self.err.getvalue().splitlines()[-1])
        exclusive.release()
        self.assertTrue(later.poll())

    def measure(self, label: str, *seconds: float) -> None:
        for value in seconds:
            self.ledger.record_cost(None, "run", label, run(value, None))

    def exclusive_head(self, running_seconds: float | None = 600) -> tuple:
        """SHFT-7807's shape: a 4-slot suite runs, with an expected end unless unmeasured, and an exclusive 1-slot
        claim waits on it, at the head of the line."""
        self.set_capacity(14)
        if running_seconds is not None:
            self.measure("V26-4070-suite", running_seconds)
        suite = self.request(4, "V26-4070-suite", delivery="V26-4066")
        head = self.request(1, "full-suite", delivery="V26-4066", exclusive=True)
        self.assertEqual(suite.record["admittedBy"], "capacity")
        self.assertFalse(head.admitted)
        return suite, head

    def test_short_measured_claims_backfill_behind_an_exclusive_head_that_starts_when_the_machine_drains(self) -> None:
        suite, head = self.exclusive_head()
        short = []
        for index, slots in enumerate((1, 2, 1, 2, 1, 2)):
            self.measure(f"lens-{index}", 60, 90, 300)
            short.append(self.request(slots, f"lens-{index}", delivery="SHFT-7807"))
        self.assertEqual([claim.record["admittedBy"] for claim in short], ["backfill"] * 6)
        drained = machine._moment(suite.record["expectedEnd"])
        for claim in short:
            self.assertLessEqual(machine._moment(claim.record["startedAt"]) + claim.record["estimate"]["slowest"],
                                 drained, "a backfilled claim would run past the head's start")
        self.assertFalse(head.poll())
        self.clock.sleep(300)
        for claim in short:
            claim.release()
        self.assertFalse(head.poll())
        self.clock.moment = drained
        suite.release()
        self.assertTrue(head.poll())
        self.assertEqual(head.record["admittedBy"], "alone")
        backfilled = [entry["claim"] for entry in self.history() if entry.get("admittedBy") == "backfill"]
        self.assertEqual(backfilled, [claim.id for claim in short])
        self.assertShapes()

    def test_a_claim_whose_median_ends_in_time_but_whose_slowest_run_does_not_waits(self) -> None:
        self.exclusive_head()
        # The slowest run is recorded first, so it is the maximum that counts, not the newest run.
        self.measure("usually-quick", 700, 60, 60)
        late = self.request(1, "usually-quick")
        self.assertEqual((late.record["estimate"]["seconds"], late.record["estimate"]["slowest"]), (60, 700))
        self.assertFalse(late.poll())
        self.measure("always-quick", 60, 60, 500)
        self.assertEqual(self.request(1, "always-quick").record["admittedBy"], "backfill")

    def test_a_long_or_unmeasured_claim_behind_an_exclusive_head_waits(self) -> None:
        self.exclusive_head()
        self.measure("long", 5000)
        long = self.request(1, "long")
        unmeasured = self.request(1, "unmeasured")
        self.assertEqual(unmeasured.record["estimate"]["from"], "none")
        self.assertFalse(long.poll())
        self.assertFalse(unmeasured.poll())
        self.measure("too-wide", 10)
        self.assertFalse(self.request(12, "too-wide").admitted, "a claim was backfilled into slots that aren't free")
        self.measure("exclusive-quick", 10)
        self.assertFalse(self.request(1, "exclusive-quick", exclusive=True).admitted)

    def test_a_running_claim_with_no_expected_end_lets_through_only_claims_ending_within_the_bound(self) -> None:
        _, head = self.exclusive_head(running_seconds=None)
        bound = machine._moment(head.record["enqueuedAt"]) + machine.BACKFILL_SECONDS
        self.measure("inside", 1790)
        inside = self.request(1, "inside")
        self.assertEqual(inside.record["admittedBy"], "backfill")
        self.assertLessEqual(machine._moment(inside.record["startedAt"]) + 1790, bound)
        self.measure("outside", 1799)
        outside = self.request(1, "outside")
        self.assertGreater(self.clock() + 1799, bound)
        self.assertFalse(outside.admitted)

    def test_a_claim_ending_exactly_when_the_head_could_start_backfills(self) -> None:
        suite, _ = self.exclusive_head()
        drained = machine._moment(suite.record["expectedEnd"])
        self.measure("exact", drained - (self.clock() + 1))
        self.assertEqual(self.request(1, "exact").record["admittedBy"], "backfill")
        self.measure("late", drained - self.clock())
        self.assertFalse(self.request(1, "late").admitted)

    def test_nothing_backfills_beside_a_running_exclusive_claim(self) -> None:
        self.set_capacity(14)
        self.measure("quiet", 600)
        quiet = self.request(1, "quiet", exclusive=True)
        self.assertEqual(quiet.record["admittedBy"], "alone")
        head = self.request(1, "head")
        self.assertFalse(head.admitted)
        self.measure("short", 10)
        short = self.request(1, "short")
        self.assertFalse(short.admitted, "a claim was backfilled beside a running exclusive claim")
        self.assertFalse(short.poll())
        quiet.release()
        self.assertTrue(head.poll())
        self.assertTrue(short.poll())

    def test_a_waiting_claim_polled_after_the_head_has_waited_the_bound_waits(self) -> None:
        self.set_capacity(6)
        self.measure("V26-4070-suite", 5000)
        self.request(4, "V26-4070-suite")
        self.measure("hog", 5000)
        hog = self.request(2, "hog")
        head = self.request(1, "full-suite", exclusive=True)
        self.measure("short", 60)
        short = self.request(1, "short")
        self.assertFalse(short.admitted, "no slot was free")
        self.clock.moment = machine._moment(head.record["enqueuedAt"]) + machine.BACKFILL_SECONDS
        hog.release()
        self.assertFalse(short.poll(), "a poll judged the head's wait from when this claim began waiting")
        self.assertFalse(head.poll())

    def test_a_backfilled_claim_that_overruns_holds_the_head_which_starts_when_it_ends(self) -> None:
        suite, head = self.exclusive_head()
        self.measure("overrun", 100, 100, 300)
        overrun = self.request(2, "overrun")
        self.assertEqual(overrun.record["admittedBy"], "backfill")
        self.clock.moment = machine._moment(suite.record["expectedEnd"]) + 100
        suite.release()
        self.assertFalse(head.poll(), "the head started beside a claim still running")
        self.measure("tiny", 1)
        tiny = self.request(1, "tiny")
        self.assertFalse(tiny.admitted, "a claim was backfilled ahead of a head the machine was draining for")
        overrun.release()
        self.assertTrue(head.poll())
        self.assertFalse(tiny.poll())

    def test_no_claim_is_backfilled_once_the_head_has_waited_the_bound(self) -> None:
        suite, head = self.exclusive_head(running_seconds=5000)
        enqueued = machine._moment(head.record["enqueuedAt"])
        admitted = []
        while self.clock() - enqueued < machine.BACKFILL_SECONDS - 300:
            self.measure("stream", 60)
            claim = self.request(1, "stream")
            admitted.append(claim.record["admittedBy"])
            self.clock.sleep(60)
            claim.release()
            self.clock.sleep(240)
        self.assertEqual(set(admitted), {"backfill"})
        self.clock.moment = enqueued + machine.BACKFILL_SECONDS - 1
        late = self.request(1, "stream")
        self.assertFalse(late.admitted)
        self.assertFalse(late.poll())
        self.clock.moment = machine._moment(suite.record["expectedEnd"])
        suite.release()
        self.assertTrue(head.poll())
        self.assertFalse(late.poll())

    def test_behind_a_head_that_needs_some_slots_a_claim_backfills_only_into_the_slots_it_leaves(self) -> None:
        self.set_capacity(6)
        self.measure("three", 600)
        three = self.request(3, "three")
        self.measure("one", 2000)
        self.request(1, "one")
        head = self.request(4, "four")
        self.assertFalse(head.admitted)
        self.measure("needs-the-heads", 900)
        needs = self.request(2, "needs-the-heads")
        self.assertFalse(needs.admitted, "a claim took slots the head needs when it could start")
        self.measure("spare", 900)
        spare = self.request(1, "spare")
        self.assertEqual(spare.record["admittedBy"], "backfill")
        self.clock.moment = machine._moment(three.record["expectedEnd"])
        three.release()
        self.assertTrue(head.poll())
        self.assertEqual(head.record["admittedBy"], "capacity")
        self.assertFalse(needs.poll())

    def test_status_and_the_waiting_line_name_what_blocks_a_claim(self) -> None:
        suite, head = self.exclusive_head()
        between = self.request(1, "between")
        probe = self.request(1, "probe")
        self.assertFalse(probe.poll())
        behind = "waits behind exclusive full-suite (delivery V26-4066), which waits on V26-4070-suite"
        self.assertTrue(self.err.getvalue().splitlines()[-1].endswith(f"It {behind}."), self.err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(machine.main(["status"], ledger=self.ledger), 0)
        self.assertIn(f"full-suite for 1 slot, since {head.record['enqueuedAt']}; it waits on V26-4070-suite\n",
                      shown.getvalue())
        self.assertIn(f"probe for 1 slot, since {probe.record['enqueuedAt']}; it {behind}\n", shown.getvalue())
        waiting = self.ledger.reading()["waiting"]
        self.assertEqual([claim["blockedBy"] for claim in waiting],
                         [{"behind": None, "waitsOn": [suite.id], "words": "waits on V26-4070-suite"},
                          {"behind": head.id, "waitsOn": [suite.id], "words": behind},
                          {"behind": head.id, "waitsOn": [suite.id], "words": behind}])
        self.assertEqual([claim["id"] for claim in waiting], [head.id, between.id, probe.id])
        suite.release()
        self.assertEqual(self.ledger.reading()["waiting"][0]["blockedBy"]["words"], "waits on nothing")

    def test_a_claim_made_while_holding_a_slot_is_admitted_at_once_and_counts(self) -> None:
        self.request(4, "suite")
        with machine.holding_slot():
            self.assertTrue(machine.slot_held())
            turn = self.request(2, "turn")
            self.assertEqual(turn.record["admittedBy"], "slot")
            turn.resize(3)
            self.assertEqual(self.ledger.reading()["used"], 7)
        self.assertFalse(machine.slot_held())
        turn.resize(1)
        self.assertEqual(self.ledger.reading()["used"], 5)
        with self.assertRaisesRegex(ValueError, "merge slot"):
            turn.resize(2)
        outside = self.request(1, "outside")
        self.assertFalse(outside.poll())

    def test_a_waiting_claim_resizes_either_way_and_takes_a_new_label_keeping_its_place(self) -> None:
        holder = self.request(4, "suite")
        turn = self.request(1, "turn: a")
        later = self.request(1, "later")
        enqueued = turn.record["enqueuedAt"]
        # No merge slot is held: a waiting claim holds nothing yet, so it may grow.
        turn.resize(3, label="turn: a, b", story=None)
        [mine] = [claim for claim in self.ledger.reading()["waiting"] if claim["id"] == turn.id]
        self.assertEqual((mine["slots"], mine["label"], mine["story"], mine["enqueuedAt"], mine["state"]),
                         (3, "turn: a, b", None, enqueued, "waiting"))
        self.assertEqual(turn.record["slots"], 3)
        self.assertEqual([claim["id"] for claim in self.ledger.reading()["waiting"]], [turn.id, later.id])
        turn.resize(2)
        self.assertEqual(self.ledger.reading()["waiting"][0]["slots"], 2)
        # A new label at the same slots is still written.
        self.assertTrue(turn.resize(2, label="turn: a, b, c", story="c", stories=["a", "b", "c"]))
        self.assertEqual(next(claim["stories"] for claim in self.ledger.reading()["waiting"] if claim["id"] == turn.id),
                         ["a", "b", "c"])
        self.assertEqual([(claim["slots"], claim["label"], claim["story"]) for claim in self.ledger.reading()["waiting"]
                          if claim["id"] == turn.id], [(2, "turn: a, b, c", "c")])
        holder.release()
        # Still first in the line: it is admitted before the later claim, by capacity.
        self.assertTrue(turn.poll())
        self.assertEqual((turn.record["admittedBy"], turn.record["slots"]), ("capacity", 2))

    def test_a_claim_admitted_since_its_last_poll_is_left_as_it_was_admitted(self) -> None:
        self.request(4, "suite")
        turn = self.request(1, "turn: a")
        self.assertFalse(turn.poll())
        self.ledger.admit(turn.id, "the operator let it in")
        # Its holder last saw it waiting; what it was admitted for is fixed, so nothing changes and it says so.
        self.assertFalse(turn.resize(3, label="turn: a, b", story=None))
        self.assertTrue(turn.admitted)
        [mine] = [claim for claim in self.ledger.reading()["running"] if claim["id"] == turn.id]
        self.assertEqual((mine["slots"], mine["label"], mine["admittedBy"]), (1, "turn: a", "admit"))

    def test_a_capped_wait_gives_up_with_75_runs_nothing_and_names_the_holders(self) -> None:
        holder = self.request(4, "suite", delivery="V26-1")
        marker = self.root / "marker"
        began = self.clock()
        with mock.patch.object(machine, "repository_identity", return_value=None):
            code = machine.main(["run", "--wait-seconds", "5", "--label", "late", "--", sys.executable, "-c",
                                 f"open({str(marker)!r}, 'w')"], ledger=self.ledger)
        self.assertEqual(code, 75)
        self.assertFalse(marker.exists())
        self.assertGreaterEqual(self.clock() - began, 5)
        self.assertLess(self.clock() - began, 5.5)
        self.assertIn("gave up after", self.err.getvalue())
        self.assertIn("held by suite (delivery V26-1, 4 slots", self.err.getvalue())
        gave_up = [entry for entry in self.history() if entry["event"] == "gave-up"]
        self.assertEqual([(entry["label"], entry["holders"]) for entry in gave_up], [("late", [holder.id])])
        self.assertEqual(self.files(), [holder.id])
        self.assertShapes()

    def test_a_claim_released_between_listing_and_reading_is_skipped(self) -> None:
        self.request(4, "suite")
        listed = self.ledger.names

        def with_a_vanished_claim() -> list[str]:
            return sorted([*listed(), "b" * 32 + ".json"])

        with mock.patch.object(self.ledger, "names", with_a_vanished_claim):
            late = self.request(1, "probe")
            self.assertFalse(late.poll())
            reading = self.ledger.reading()
        self.assertEqual(reading["used"], 4)
        self.assertNotIn("b" * 32, [claim["id"] for claim in reading["running"]])
        self.assertNotIn("unavailable", self.err.getvalue())

    def test_a_held_ledger_lock_delays_a_claim_without_making_it_unavailable(self) -> None:
        self.request(4, "suite")
        descriptor = os.open(self.directory / "ledger.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        releaser = threading.Timer(0.3, fcntl.flock, (descriptor, fcntl.LOCK_UN))
        releaser.start()
        self.addCleanup(releaser.cancel)
        # Each try at the lock is shorter than the hold, so only a retried timeout gets the claim in.
        with mock.patch.object(machine, "LEDGER_TRY_SECONDS", 0.1):
            late = self.request(1, "probe")
        self.assertFalse(late.poll())
        self.assertEqual(late.record["state"], "waiting")
        self.assertNotIn("unavailable", self.err.getvalue())

    def test_a_malformed_claim_whose_lock_is_held_counts_with_the_slots_it_last_said(self) -> None:
        (self.directory / "claims").mkdir(parents=True, exist_ok=True)
        broken = self.directory / "claims" / ("c" * 32 + ".json")
        broken.write_text('{"slots": 4, "state": "runn', encoding="utf-8")
        self.hold(broken)
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        reading = self.ledger.reading()
        self.assertNotIn("unavailable", reading)
        self.assertEqual(reading["used"], 4)
        self.assertNotIn("unavailable", self.err.getvalue())

    def test_a_held_claim_that_states_no_slots_counts_one_and_cannot_be_admitted(self) -> None:
        (self.directory / "claims").mkdir(parents=True, exist_ok=True)
        broken = self.directory / "claims" / ("d" * 32 + ".json")
        broken.write_text("{}", encoding="utf-8")
        self.hold(broken)
        self.assertEqual(self.ledger.reading()["used"], 1)
        self.assertEqual(machine.main(["admit", "d" * 32, "--why", "y"], ledger=self.ledger), 1)
        self.assertIn("no live claim", self.err.getvalue())

    def test_a_capped_wait_admitted_at_its_deadline_keeps_the_admission(self) -> None:
        self.request(4, "suite")
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        self.ledger.admit(late.id, "y")
        self.clock.sleep(10)
        late._give_up()
        self.assertTrue(late.admitted)
        self.assertEqual(late.record["admittedBy"], "admit")
        self.assertEqual([entry for entry in self.history() if entry["event"] == "gave-up"], [])
        self.assertIn(late.id, self.files())

    def test_a_waiter_wakes_when_a_claim_is_released_before_its_poll(self) -> None:
        holder = self.request(4, "suite")
        late = self.request(1, "probe")
        self.assertFalse(late.poll())

        def released_soon(seconds: float) -> None:
            self.clock.sleep(seconds)
            holder.release()

        self.ledger.sleep = released_soon
        began = self.clock()
        self.ledger.pause(late, None)
        self.assertLessEqual(self.clock() - began, 0.2)
        self.assertTrue(late.poll())

    def test_history_keeps_its_last_thousand_entries(self) -> None:
        with self.ledger.locked():
            for index in range(1005):
                self.ledger.history({"event": "capacity", "capacity": 4, "why": f"n{index}"})
        entries = self.history()
        self.assertEqual(len(entries), 1000)
        self.assertEqual((entries[0]["why"], entries[-1]["why"]), ("n5", "n1004"))
        self.assertShapes()

    def test_capacity_is_set_and_reset_with_a_reason_and_unset_is_the_core_count(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(machine.main(["capacity", "--slots", "6", "--why", "bigger"], ledger=self.ledger), 0)
            self.assertEqual(self.ledger.capacity(), 6)
            self.assertEqual(machine.main(["capacity", "--reset", "--why", "back"], ledger=self.ledger), 0)
        self.assertEqual(self.ledger.capacity(), os.cpu_count())
        self.assertEqual([(entry["capacity"], entry["why"]) for entry in self.history()],
                         [(6, "bigger"), (None, "back")])
        self.assertShapes()

    def test_status_prints_capacity_and_pressure_beside_the_claims(self) -> None:
        self.request(4, "suite", delivery="V26-1")
        waiter = self.request(1, "probe")
        self.assertFalse(waiter.poll())
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(machine.main(["status"], ledger=self.ledger), 0)
        text = shown.getvalue()
        self.assertIn("capacity: 4 slots (set 2026-11-20T00:00:00Z: the test's own capacity); 4 in use", text)
        self.assertIn("suite (delivery V26-1, 4 slots", text)
        self.assertIn("waiting 1:", text)
        self.assertIn("pressure: load5 ", text)
        shown = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        with contextlib.redirect_stdout(shown):
            self.assertEqual(machine.main(["status", "--json"], ledger=self.ledger), 0)
        reading = json.loads(shown.buffer.getvalue())
        self.assertEqual((reading["capacity"], reading["used"], len(reading["waiting"])), (4, 4, 1))
        self.assertEqual(set(reading["pressure"]), {"cores", "load5", "diskFreeBytes", "swapUsedBytes"})

    def test_no_admission_reads_the_machine_load(self) -> None:
        with mock.patch.object(machine, "machine_reading", side_effect=AssertionError("load read")), \
                mock.patch.object(os, "getloadavg", side_effect=AssertionError("load read")):
            holder = self.request(4, "suite")
            late = self.request(1, "probe")
            self.assertFalse(late.poll())
            holder.release()
            self.assertTrue(late.poll())


@unittest.skipIf(os.name == "nt", "Windows is not validated")
class EstimateTests(LedgerCase):
    def test_the_estimate_takes_medians_over_the_last_five_passed_runs(self) -> None:
        self.set_capacity(8)
        for seconds, cpu in ((100, 100), (200, 200), (300, 300), (900, 1800), (1000, 4000), (5000, 20000)):
            self.ledger.record_cost("repo", "run", "probe", run(seconds, cpu))
        self.ledger.record_cost("repo", "run", "probe", run(10000, 80000, "failed"))
        entry = self.ledger.costs()["entries"][0]
        self.assertEqual([item["seconds"] for item in entry["passed"]], [200, 300, 900, 1000, 5000])
        self.assertEqual([(item["seconds"], item["result"]) for item in entry["failed"]], [(10000, "failed")])
        self.assertEqual(self.ledger.estimate("repo", "run", "probe"), {"seconds": 900, "slots": 2, "from": "measured", "slowest": 5000})
        claim = self.request(1, "probe", repository="repo")
        self.assertEqual((claim.record["slots"], claim.record["estimate"]["from"]), (2, "measured"))
        self.assertShapes()

    def test_costs_are_kept_apart_by_repository(self) -> None:
        for _ in range(5):
            self.ledger.record_cost("a", "check", "turn", run(100, 400))
        self.assertEqual(self.ledger.estimate("a", "check", "turn")["from"], "measured")
        self.assertEqual(self.ledger.estimate("b", "check", "turn"), {"seconds": None, "slots": 1, "from": "none"})

    def test_measured_slots_never_fall_below_one(self) -> None:
        self.assertEqual(machine.estimate_from([{"seconds": 10, "cpuSeconds": 0.0}], 3, 4)["slots"], 1)

    def test_unlabelled_runs_with_one_interpreter_keep_separate_costs(self) -> None:
        first = [sys.executable, "-c", "pass  # secret-one"]
        second = [sys.executable, "-c", "x = 1  # secret-two"]
        with mock.patch.object(machine, "repository_identity", return_value=None):
            for argv in (first, second):
                self.assertEqual(machine.main(["run", "--", *argv], ledger=self.ledger), 0)
            self.assertEqual(machine.main(["run", "--subject", "s", "--label", "l", "--", sys.executable, "-c",
                                           "pass"], ledger=self.ledger), 0)
            # The same command line again is the same subject, so its cost is found and measured.
            self.assertEqual(machine.main(["run", "--", *first], ledger=self.ledger), 0)
        entries = self.ledger.costs()["entries"]
        subjects = [entry["subject"] for entry in entries]

        def digest(argv: list[str]) -> str:
            return f"{Path(argv[0]).name} {hashlib.sha256(shlex.join(argv).encode('utf-8')).hexdigest()[:16]}"

        self.assertEqual(subjects, [digest(first), digest(second), "s"])
        self.assertEqual([len(entry["passed"]) for entry in entries], [2, 1, 1])
        self.assertEqual(self.ledger.estimate(None, "run", digest(first))["from"], "measured")
        self.assertEqual(self.ledger.estimate(None, "run", digest([sys.executable, "-c", "y = 2"]))["from"], "none")
        ledger_text = "".join((self.directory / name).read_text(encoding="utf-8")
                              for name in ("costs.json", "history.jsonl"))
        self.assertNotIn("secret-", ledger_text, "no argument reaches the shared ledger")
        self.assertNotIn('"l"', (self.directory / "costs.json").read_text(encoding="utf-8"))
        self.assertShapes()

    def test_measured_slots_are_clamped_to_capacity(self) -> None:
        self.set_capacity(2)
        for _ in range(5):
            self.ledger.record_cost(None, "check", "suite", run(100, 400))
        self.assertEqual(self.ledger.estimate(None, "check", "suite")["slots"], 2)

    def test_runs_without_cpu_figures_measure_seconds_and_keep_the_callers_slots(self) -> None:
        for _ in range(5):
            self.ledger.record_cost(None, "run", "probe", run(120, None))
        self.assertEqual(self.ledger.estimate(None, "run", "probe", 3), {"seconds": 120, "slots": 3, "from": "measured", "slowest": 120})
        self.assertShapes()

    def test_failed_runs_never_move_the_estimate_or_push_out_passed_runs(self) -> None:
        for _ in range(5):
            self.ledger.record_cost(None, "run", "probe", run(600, 600))
        for _ in range(6):
            self.ledger.record_cost(None, "run", "probe", run(10000, 80000, "timedOut"))
        entry = self.ledger.costs()["entries"][0]
        self.assertEqual((len(entry["passed"]), len(entry["failed"])), (5, 5))
        self.assertEqual(self.ledger.estimate(None, "run", "probe"), {"seconds": 600, "slots": 1, "from": "measured", "slowest": 600})

    def test_no_cost_record_takes_the_callers_slots(self) -> None:
        claim = self.request(3, "fresh")
        self.assertEqual(claim.record["slots"], 3)
        self.assertEqual(claim.record["estimate"], {"seconds": None, "slots": 3, "from": "none"})
        self.assertIsNone(claim.record["expectedEnd"])


class DirectoryTests(unittest.TestCase):
    def test_every_test_process_has_its_own_machine_directory(self) -> None:
        own = tests.MACHINE_DIRECTORY
        self.assertEqual(Path(own).parent, Path(tempfile.gettempdir()))
        self.assertNotEqual(Path(own), machine.machine_directory({"HOME": str(Path.home())}))

    def test_the_resolver_takes_the_variable_then_xdg_state_then_home(self) -> None:
        both = {"AGENT_SKILLS_MACHINE_DIR": "/m", "XDG_STATE_HOME": "/x", "HOME": "/h"}
        self.assertEqual(machine.machine_directory(both), Path("/m"))
        self.assertEqual(machine.machine_directory({**both, "AGENT_SKILLS_MACHINE_DIR": ""}),
                         Path("/x/agent-skills/machine"))
        self.assertEqual(machine.machine_directory({"HOME": "/h"}), Path("/h/.local/state/agent-skills/machine"))
        self.assertEqual(machine.machine_directory({"HOME": "/h", "XDG_STATE_HOME": ""}),
                         Path("/h/.local/state/agent-skills/machine"))


@unittest.skipIf(os.name == "nt", "Windows is not validated")
class ProcessTests(LedgerCase):
    """Rows that need real processes: each waits on one exiting, so the class runs quietly."""

    run_quietly = True

    def command(self, *arguments: str, **options: object) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(MACHINE), *arguments], capture_output=True, text=True,
                              timeout=60, cwd=options.pop("cwd", self.root), **options)

    def test_a_killed_holder_is_gone_on_the_next_read_and_its_waiter_is_admitted(self) -> None:
        holder = subprocess.Popen(
            [sys.executable, "-B", "-c",
             f"import sys, time; sys.path.insert(0, {str(SCRIPTS)!r}); import machine; "
             "claim = machine.Ledger().acquire('run', 'held', slots=4); print(claim.id, flush=True); time.sleep(60)"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        held = holder.stdout.readline().strip()
        holder.stdout.close()
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        holder.kill()
        holder.wait()
        self.assertTrue(late.poll())
        self.assertNotIn(held, self.files())

    def test_admit_from_another_process_admits_a_waiter_and_records_why(self) -> None:
        self.request(4, "suite")
        late = self.request(1, "probe")
        self.assertFalse(late.poll())
        admitted = self.command("admit", late.id, "--why", "y")
        self.assertEqual(admitted.returncode, 0, admitted.stderr)
        self.assertTrue(late.poll())
        self.assertEqual((late.record["admittedBy"], late.record["why"]), ("admit", "y"))
        self.assertEqual([(entry["claim"], entry["why"]) for entry in self.history() if entry["event"] == "override"],
                         [(late.id, "y")])
        again = self.command("admit", late.id, "--why", "y")
        self.assertEqual(again.returncode, 1)
        self.assertIn("already running", again.stderr)
        self.assertShapes()

    def test_the_runner_measures_a_grandchilds_cpu_and_the_next_claim_is_measured(self) -> None:
        mine = self.root / "grandchild-cpu"
        burn = "import time\nstarted = time.process_time()\nwhile time.process_time() - started < 0.3:\n    pass\n"
        grandchild = burn + f"open({str(mine)!r}, 'w').write(str(time.process_time()))\n"
        child = burn + f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {grandchild!r}], check=True)\n"
        done = self.command("run", "--kind", "run", "--label", "probe", "--", sys.executable, "-c", child)
        self.assertEqual(done.returncode, 0, done.stderr)
        passed = self.ledger.costs()["entries"][0]["passed"]
        self.assertEqual(len(passed), 1)
        self.assertGreaterEqual(passed[0]["cpuSeconds"], float(mine.read_text()))
        self.assertGreaterEqual(passed[0]["cpuSeconds"], 0.6)
        again = self.request(1, "probe")
        self.assertEqual(again.record["estimate"]["from"], "measured")
        self.assertShapes()

    def test_a_nested_claim_runs_under_its_ancestor_and_a_gone_ancestor_is_ignored(self) -> None:
        marker = self.root / "marker"
        inner = (f"import os; open({str(marker)!r}, 'w').write(str(len(os.listdir({str(self.directory / 'claims')!r}))))")
        done = self.command("run", "--slots", "4", "--label", "outer", "--", sys.executable, "-B", str(MACHINE), "run",
                            "--slots", "4", "--label", "inner", "--wait-seconds", "10", "--", sys.executable, "-c", inner)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = re.search(r"running under claim ([0-9a-f]{32}) \(outer\)", done.stderr)
        self.assertIsNotNone(found, done.stderr)
        self.assertEqual(marker.read_text(), "1")
        self.assertEqual(self.files(), [])
        inner_cost = [entry for entry in self.ledger.costs()["entries"] if entry["subject"] == "inner"]
        self.assertEqual(len(inner_cost[0]["passed"]), 1)
        with mock.patch.dict(os.environ, {machine.CLAIM_VARIABLE: found.group(1)}):
            fresh = self.request(4, "fresh")
        self.assertIsNotNone(fresh.record)
        self.assertEqual(fresh.record["admittedBy"], "capacity")
        self.assertNotIn("running under claim", self.err.getvalue())

    def test_every_ending_releases_the_claim_and_admits_the_waiter(self) -> None:
        def ending(name: str, body) -> None:
            with self.subTest(ending=name):
                self.assertEqual(self.ledger.reading()["used"], 0)
                waiter = None
                try:
                    # Capped, so a failed row can't leave the next one waiting forever on the injected clock.
                    with contextlib.suppress(KeyboardInterrupt), \
                            self.ledger.claim("run", name, slots=4, wait_seconds=10) as holder:
                        self.clock.sleep(1)
                        waiter = self.ledger.request("run", "waiter", slots=1)
                        self.assertFalse(waiter.poll())
                        body(holder)
                    self.assertNotIn(holder.id, self.files())
                    self.assertTrue(waiter.poll())
                finally:
                    if waiter is not None:
                        waiter.release()
                self.assertEqual(self.ledger.reading()["used"], 0)

        def failing(holder) -> None:
            measured = machine.measured_run([sys.executable, "-c", "raise SystemExit(1)"])
            self.assertEqual((measured.returncode, measured.result), (1, "failed"))
            holder.record_cost(measured)

        def timed_out(holder) -> None:
            measured = machine.measured_run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.2)
            self.assertEqual(measured.result, "timedOut")
            holder.record_cost(measured)

        def interrupted(holder) -> None:
            child = []
            popen = subprocess.Popen

            def remembered(*arguments, **options):
                child.append(popen(*arguments, **options))
                return child[-1]

            with mock.patch.object(machine.subprocess, "Popen", remembered), \
                    mock.patch.object(machine.os, "wait4", side_effect=KeyboardInterrupt):
                try:
                    machine.measured_run([sys.executable, "-c", "import time; time.sleep(30)"])
                finally:
                    self.assertIsNotNone(child[0].poll(), "the interrupted runner stopped its child")

        ending("failing", failing)
        ending("timed-out", timed_out)
        ending("interrupted", interrupted)
        failed = [entry for entry in self.ledger.costs()["entries"] if entry["subject"] in ("failing", "timed-out")]
        self.assertEqual(sorted(item["result"] for entry in failed for item in entry["failed"]), ["failed", "timedOut"])

    def test_run_exits_with_its_childs_exit_code(self) -> None:
        done = self.command("run", "--", sys.executable, "-c", "raise SystemExit(3)")
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertEqual(self.files(), [])

    def test_a_terminated_run_stops_its_argv_and_releases_its_claim(self) -> None:
        recorded = self.root / "child-pid"
        runner = subprocess.Popen(
            [sys.executable, "-B", str(MACHINE), "run", "--label", "stopped", "--", sys.executable, "-c",
             f"import os, time; open({str(recorded)!r}, 'w').write(str(os.getpid())); time.sleep(60)"],
            cwd=self.root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        deadline = time.monotonic() + 30
        while not (recorded.exists() and recorded.read_text()) and time.monotonic() < deadline:
            time.sleep(0.02)
        child = int(recorded.read_text())
        self.assertEqual(len(self.files()), 1)
        runner.terminate()
        self.assertEqual(runner.wait(30), 128 + signal.SIGTERM)
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            survived = False
        else:
            # Checked at once, so the pid this test recorded can't yet name another process.
            survived = True
            os.kill(child, signal.SIGKILL)
        self.assertFalse(survived, "the terminated runner stopped its argv")
        self.assertEqual(self.files(), [])

    def test_a_timed_out_run_that_ignores_sigterm_is_killed(self) -> None:
        ignoring = ("import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                    "sys.stdout.write('ready'); sys.stdout.flush(); time.sleep(60)")
        with mock.patch.object(machine, "STOP_GRACE_SECONDS", 0.2):
            measured = machine.measured_run([sys.executable, "-c", ignoring], timeout=1.0,
                                            stdout=subprocess.DEVNULL)
        self.assertEqual((measured.result, measured.returncode), ("timedOut", -signal.SIGKILL))

    def test_an_unusable_machine_directory_runs_argv_unclaimed_and_says_so(self) -> None:
        blocked = self.root / "not-a-directory"
        blocked.write_text("a file where the machine directory should be\n", encoding="utf-8")
        marker = self.root / "marker"
        done = self.command("run", "--", sys.executable, "-c", f"open({str(marker)!r}, 'w')",
                            env={**os.environ, machine.DIRECTORY_VARIABLE: str(blocked)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(marker.exists())
        self.assertIn("machine ledger unavailable: ", done.stderr)
        self.assertIn("; running unclaimed", done.stderr)

    def test_importing_the_tests_package_replaces_an_inherited_machine_directory(self) -> None:
        decoy = str(self.root / "decoy")
        seen = subprocess.run([sys.executable, "-B", "-c", "import os, tests; print(os.environ['AGENT_SKILLS_MACHINE_DIR'])"],
                              capture_output=True, text=True, cwd=ROOT, timeout=60,
                              env={**os.environ, machine.DIRECTORY_VARIABLE: decoy})
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertNotEqual(seen.stdout.strip(), decoy)
        self.assertEqual(Path(seen.stdout.strip()).parent, Path(tempfile.gettempdir()))

    def test_a_child_started_as_the_fixtures_start_theirs_resolves_the_tests_directory(self) -> None:
        seen = subprocess.run([sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); "
                               "import machine; print(machine.machine_directory())"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(seen.stdout.strip(), str(self.directory))


class SharedLaunchLimits(unittest.TestCase):
    """Two independent lead records with one private, serializing writer and a local receiver."""

    def setUp(self):
        with mock.patch.object(sys, "path", list(sys.path)):
            sys.path.insert(0, str(ROOT / "skills/run-delivery/scripts"))
            import program_controls as pc
        self.pc, self.writer = pc, pc.writer
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (root / "delivery-strategy").mkdir(mode=0o700)
        (root / "program-controls").mkdir(mode=0o700)
        self.enterContext(mock.patch.object(pc.writer.model, "store", return_value=root / "model-selection"))
        self.initialize(20)

    def initialize(self, allowance):
        pc = self.pc
        root = pc.writer.model.store().parent
        self.policy = dict(members={"A": "a.md", "B": "b.md"}, writerId="original", expires=10**11,
                           actions=["budget", "inspect"], budget=dict(launches=allowance, concurrent=2))
        self.rows = []
        self.enterContext(mock.patch.object(pc, "authority_for_reader", side_effect=lambda name: self.policy))
        self.enterContext(mock.patch.object(pc, "observe", side_effect=lambda grant:
                                             dict(complete=True, members=self.rows, problems=[])))
        self.enterContext(mock.patch.object(pc, "installation", return_value="install"))
        self.calls = []
        self.routes = ["executor", "review", "retry", "consultation", "recovery", "message"]
        self.receiver = mock.Mock()
        self.receiver.coverage.side_effect = lambda identity: dict(identity=identity, exclusive=True,
                                                                  routes=self.routes, driver="original")
        for key, plan in self.policy["members"].items():
            pin = dict(delivery=key, work=key, repository=str(root), installation="install",
                       edit={}, rows=dict(story=dict(title="test")), revision="1", policyDigest="test",
                       root=str(Path.cwd()), directory="state",
                       budget=dict(name="shop", limits=self.policy["budget"]), limit=50, reviewers=0,
                       source=dict(record=key, plan=plan, delivery=key, identity=key))
            self.rows.append(dict(key=key, plan=plan, slug=key, revision="1", source="record", stage="running",
                                  marks=[]))
            grant = dict(actions=["budget", "inspect"], expires=10**11, scope=pc.registration_scope(self.policy))
            record = dict(pin=pin, requests={}, sessions={}, initialized=True, operations={}, programGrants={"shop": grant})
            pc.writer.save(record)
            pc.decisions.persist(pc.writer.paths(key)[1], dict(digest=pc.digest(pin)))

        pc.driver_path("shop").unlink(missing_ok=True)
        pc.enroll_driver("shop", self.receiver)

    def reserve(self, key, operation, slot):
        with self.writer.locked(key) as record:
            decision = dict(selected=dict(bindingDigest="test", host="local", surface="local"), arguments={}, expected={})
            return self.writer.reserve(record, slot, ["story"], operation, decision, receiver=self.receiver)

    def send(self, request, lose=False):
        def receive(envelope):
            self.calls.append(envelope)
            if lose:
                raise TimeoutError
            return dict(operation=envelope["operation"], status="received",
                        session=envelope.get("session", envelope["operation"]))
        receive.coverage = self.receiver.coverage
        return self.writer.deliver(request, receive)

    def usage(self):
        return self.pc.launch_usage("shop", self.policy)

    def settle(self, request, *, received):
        def inspect(query):
            if received:
                return dict(identity=query, status="received", session="observed", evidence="receipt",
                            operation=query["operation"], request=request)
            return dict(identity=query, evidence="proof", status="temporary", fenced=True, noEffect=True)
        return self.pc.controls.settle_dispatch(request["delivery"], request["operation"], inspect)

    def test_both_warning_thresholds_and_no_false_spend(self):
        for allowance, first, second in [(20, 15, 18), (40, 30, 36)]:
            self.initialize(allowance)
            for n in range(1, allowance + 1):
                if n == first:
                    request = self.reserve("B", "interrupted", "review:one")
                    self.assertEqual([], self.usage()["warnings"])
                    self.assertEqual("absent", self.settle(request, received=False)["status"])
                    self.assertEqual([], self.usage()["warnings"])
                self.send(self.reserve("A", str(n), "lane"))
                self.end("A")
                self.assertEqual([level for level, count in [(75, first), (90, second), (100, allowance)]
                                  if n >= count], self.usage()["warnings"])
                summary = self.pc.launch_summary("shop", self.policy)
                warning = 100 if n == allowance else 90 if n >= second else 75 if n >= first else None
                self.assertEqual(warning, summary["warning"])
                self.assertEqual([str(warning)] if warning else [],
                                 re.findall(r"(\d+)% reached", self.pc.launch_text(summary)))
            with self.assertRaises(self.writer.Held):
                self.reserve("B", "extra", "lane")
            self.assertEqual(allowance, len(self.calls))
            self.assertEqual(allowance, self.usage()["spent"])
            self.assertEqual(set(), self.usage()["running"])

    def test_last_slot(self):
        from concurrent.futures import ThreadPoolExecutor
        writer = self.writer
        with mock.patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import model_review
        self.enterContext(mock.patch.object(model_review.policy, "store", self.writer.model.store))

        # Exercise the actual dispatchers. Stub the upstream assignment, policy,
        # candidate and consultation decisions, never the admission writer.
        decision = dict(status="selected", selected=dict(bindingDigest="test", host="local", surface="local"),
                        arguments={}, expected={})
        context = dict(source=dict(delivery="A", policyCommit="test"), policy={}, strategy={}, spec={},
                       state=dict(planned=[dict(subject="story", lane="lane", stage="open")]))
        def assigned(*args, **kwargs):
            row = dict(identity=dict(lane="lane", key="story", grants=[], note="", base=""), revision="1",
                       retryConsent="1", consent="delegated", retryOf=writer.model.digest(["A", "lane", ["1"]]))
            return row, dict(task={})

        def consultation(*args, authorize, **kwargs):
            authorize(decision)
            return dict(status="launch", attempt="consultation", dispatch=decision, prompt="help")

        for obj, name, replacement in [
            (writer, "verified", lambda *a, **kw: context),
            (writer, "executor", lambda *a: (dict(revision="1"), dict(expected={}, binding="test"), None)),
            (writer, "assigned", assigned), (writer, "owning_checkout", lambda *a: Path.cwd()),
            (writer, "approved_launch", lambda *a: (dict(capabilities=[]), "test")),
            (writer, "committing", lambda *a, **kw: contextlib.nullcontext()),
            (writer, "check_candidate", lambda *a: None),
            (writer.model, "assignment", lambda *a, **kw: decision), (writer.model, "resolve", lambda *a: decision),
            (writer.model, "git", lambda *a: b"head"), (writer.strategy, "resolve", lambda *a: dict(permissions=["retry"])),
            (model_review, "lock", contextlib.nullcontext), (model_review, "consultation", consultation),
        ]:
            self.enterContext(mock.patch.object(obj, name, replacement))

        def receive(envelope):
            self.assertEqual(1, self.usage()["unknown"])
            self.calls.append(envelope)
            return dict(operation=envelope["operation"], status="received", session="new")

        def retry():
            return writer.dispatch_lane("A", "lane", ["story"], dict(role="executor"), receiver=receive)

        def consult():
            payload = dict(event="design", owner=dict(inherited={}, modelControl=False), live={})
            return writer.dispatch_advice("B", "story", "obligation", payload, receiver=receive)

        def final_slot():
            self.initialize(20)
            for n in range(19):
                self.send(self.reserve("A", str(n), "lane"))
                self.end("A")
            self.calls.clear()
            receive.coverage = self.receiver.coverage

        for run in (retry, consult):
            final_slot()
            run()
            self.assertEqual((1, 20, 20), (len(self.calls), self.usage()["spent"],
                                          len(self.usage()["record"]["reservations"])))
        final_slot()
        barrier = threading.Barrier(2)

        def contender(run):
            barrier.wait(timeout=10)
            try:
                return run()
            except self.writer.Held as error:
                self.assertRegex(str(error), "exhausted|remaining launches reserved")
                return None

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(contender, [retry, consult]))
        self.assertEqual(1, sum(bool(r) for r in results))
        self.assertEqual(1, len(self.calls))
        self.assertEqual(20, self.usage()["spent"])

    def end(self, key):
        with self.writer.locked(key) as data:
            for operation, item in data["operations"].items():
                if item["status"] == "received" and "ended" not in item:
                    item["ended"] = dict(operation=operation, status="ended", evidence="proved")
            data["sessions"].clear()
            self.writer.save(data)

    def test_advice_return_requires_original_session_and_survives_interrupted_completion(self):
        writer = self.writer
        with mock.patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import model_review
        decision = dict(selected=dict(bindingDigest="test"), arguments={})
        spec = dict(mode="select")
        for obj, name, replacement in [
            (model_review.policy, "store", writer.model.store),
            (model_review.policy, "disposition", lambda *args: "qualified"),
            (model_review, "consultation_pair", lambda *args: decision),
            (writer, "verified", lambda *a, **kw: dict(spec=spec)),
            (writer, "executor", lambda *a: (dict(revision="one"), {}, None)),
            (writer, "owning_checkout", lambda *a: Path.cwd()),
            (writer.model, "git", lambda *a: b"head"),
            (writer, "check_candidate", lambda *a: None),
        ]:
            self.enterContext(mock.patch.object(obj, name, replacement))
        slot = "advice:" + writer.model.digest(["story", "scope"])
        with model_review.lock():
            staged = model_review.consultation(spec, "A", "A", "story", "scope", "head", "head",
                dict(caller="owner", event="design", question="What holds?", owner={}, live={}),
                assignment="one", authorize=lambda d: None, operations={})
        attempt = staged["attempt"]
        self.send(self.reserve("A", attempt, slot))
        payload = dict(caller="owner", event="return", attempt=attempt, response=dict(status="completed"),
                       advice=dict(decision="Keep", evidence=["trace"], checks=["test"]))
        def finish(data=payload):
            return writer.dispatch_advice("A", "story", "scope", data)

        path, = writer.model.store().glob("consult-*.json")
        ledger = writer.paths("A")[0]
        pending = path.read_bytes()
        session = writer.approved_record("A")["sessions"][slot]

        def refuses_without_write(data=payload):
            before = path.read_bytes(), ledger.read_bytes()
            with mock.patch.object(writer, "save", wraps=writer.save) as save_record, \
                    mock.patch.object(model_review, "atomic_json", wraps=model_review.atomic_json) as write_state:
                with self.assertRaises(writer.Held):
                    finish(data)
                save_record.assert_not_called()
                write_state.assert_not_called()
            self.assertEqual(before, (path.read_bytes(), ledger.read_bytes()))

        def conflict(keys, value):
            original = writer.approved_record("A")
            with writer.locked("A") as record:
                target = record
                for key in keys[:-1]:
                    target = target[key]
                if value is None:
                    del target[keys[-1]]
                else:
                    target[keys[-1]] = value
                writer.save(record)
            try:
                refuses_without_write()
            finally:
                with writer.locked("A"):
                    writer.save(original)

        operation = ("operations", attempt)
        live = ("sessions", slot)
        for keys, value in [
            (live, None), ((*live, "session"), "different"), ((*live, "operation"), "other"),
            ((*live, "binding"), "other"), ((*live, "expected"), dict(model="other")),
            ((*operation, "slot"), "other"), ((*operation, "receipt", "operation"), "other"),
            ((*operation, "status"), "pending"),
        ]:
            with self.subTest(pending=keys):
                conflict(keys, value)
        self.assertEqual(pending, path.read_bytes())
        with mock.patch.object(model_review, "atomic_json", side_effect=OSError()), self.assertRaises(writer.Held):
            finish()
        self.assertEqual(pending, path.read_bytes())
        with mock.patch.object(writer, "save", side_effect=OSError()), self.assertRaises(writer.Held):
            finish()
        closed = path.read_bytes()
        self.assertEqual("closed", json.loads(closed)["phase"])
        self.assertEqual({("A", slot)}, self.usage()["running"])

        def check_replay_identity():
            for revision in ("HEAD", "HEAD^{tree}"):
                with self.subTest(revision=revision), mock.patch.object(
                        writer.model, "git", lambda *args: b"changed" if args[-1] == revision else b"head"):
                    refuses_without_write()
            refuses_without_write(dict(payload, response=dict(status="completed", model="different")))
            for field, value in (("decision", "Different"), ("evidence", ["other"]), ("checks", ["other"])):
                with self.subTest(field=field):
                    refuses_without_write(dict(payload, advice={**payload["advice"], field: value}))

        check_replay_identity()
        self.assertEqual({("A", slot)}, self.usage()["running"])
        save = writer.save

        def interrupt(record):
            save(record)
            raise OSError()

        with mock.patch.object(writer, "save", interrupt), self.assertRaises(writer.Held):
            finish()
        released = ledger.read_bytes()
        for keys, value in [
            (live, dict(session, session="new", operation="new")),
            ((*operation, "ended", "operation"), "different"),
            ((*operation, "ended", "evidence"), "different"),
        ]:
            with self.subTest(released=keys):
                conflict(keys, value)
        check_replay_identity()
        expected = dict(status="advice", arguments={}, authority="owner", failures=0, attempt=attempt,
                        candidate="head", delivery="A", story="story", obligation="scope", advice=payload["advice"])
        with mock.patch.object(writer, "save", wraps=writer.save) as save_record, \
                mock.patch.object(model_review, "atomic_json", wraps=model_review.atomic_json) as write_state:
            self.assertEqual(expected, finish())
            save_record.assert_not_called()
            write_state.assert_not_called()
        self.assertEqual((closed, released), (path.read_bytes(), ledger.read_bytes()))
        self.assertEqual((1, set(), 1), (self.usage()["spent"], self.usage()["running"], len(self.calls)))

    def test_staged_and_fenced_consultation_recovery_have_distinct_identities(self):
        with mock.patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import model_review
        self.enterContext(mock.patch.object(model_review.policy, "store", self.writer.model.store))
        decision = dict(selected=dict(bindingDigest="specialist"), arguments={})
        self.enterContext(mock.patch.object(model_review, "consultation_pair", return_value=decision))
        operations, authorizations = {}, []
        def request(tree="tree", obligation="scope", **extra):
            payload = dict(caller="owner", event="design", question="What holds?", owner={}, live={})
            payload.update(extra)
            with model_review.lock():
                return model_review.consultation(dict(mode="select"), "work", "A", "story", obligation,
                                                 "head", tree, payload, assignment="one",
                                                 authorize=authorizations.append, operations=operations)

        staged = request()["attempt"]
        self.assertEqual("pending", request(question="Different?")["status"])
        self.assertEqual(staged, request()["attempt"])
        operations[staged] = dict(status="pending")
        self.assertEqual("pending", request(attempt=staged)["status"])
        operations[staged].update(status="absent", ended=dict(evidence="host"))
        self.assertEqual("pending", request()["status"])
        self.assertEqual("pending", request(attempt="other")["status"])
        self.assertEqual("pending", request(attempt=staged, question="Different?")["status"])
        fresh = request(attempt=staged)
        self.assertEqual("launch", fresh["status"])
        self.assertNotEqual(staged, fresh["attempt"])
        operations[fresh["attempt"]] = dict(status="received")
        self.assertEqual("pending", request(attempt=staged)["status"])
        self.assertEqual(3, len(authorizations))

        repair = dict(event="repair-failed", obligation="fix", repair="first")
        self.assertEqual("continue", request(**repair)["status"])
        repair.update(tree="tree2", repair="second")
        staged = request(**repair)
        self.assertEqual(("launch", 2), (staged["status"], staged["failures"]))
        changed = dict(decision, arguments=dict(model="changed"))
        with mock.patch.object(model_review, "consultation_pair", return_value=changed):
            with self.assertRaisesRegex(model_review.Refusal, "original consultation decision"):
                request(**repair)
        same = request(**repair)
        self.assertEqual(("launch", 2, staged["attempt"]), (same["status"], same["failures"], same["attempt"]))
        operations[same["attempt"]] = dict(status="absent", ended=dict(evidence="host"))
        fresh = request(attempt=same["attempt"], **repair)
        self.assertEqual(("launch", 2), (fresh["status"], fresh["failures"]))
        self.assertNotEqual(same["attempt"], fresh["attempt"])

    def test_selected_budget_for_both_members_and_closed_accounting_renewal(self):
        pc = self.pc
        with mock.patch.object(pc.writer.model, "registered_document", return_value={"shop": self.policy}), \
                mock.patch.object(pc, "registered", return_value=dict(self.policy, registration="commit")):
            for key, plan in self.policy["members"].items():
                self.assertEqual(dict(name="shop", limits=self.policy["budget"]),
                                 pc.selected_budget(key, dict(plan=plan, policyCommit="commit")))
        self.send(self.reserve("A", "initial", "lane"))
        self.end("A")
        self.rows[0].update(stage="closed")
        with self.writer.locked("A") as data:
            data["programGrants"]["shop"]["expires"] = 0
            self.writer.save(data)
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "blocked", "other")
        with mock.patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import rehearse
        with mock.patch.object(pc.writer, "confirm"), \
                mock.patch.object(pc.decisions.state, "file_lock", return_value=contextlib.nullcontext()), \
                mock.patch.object(pc.decisions.state, "read_journal", return_value=[dict(id=1, kind="delivery.closed")]), \
                mock.patch.object(pc.decisions, "source", return_value=dict(directory="state")):
            self.rows[0]["stage"] = "running"
            with self.assertRaises(self.writer.Held):
                pc.member_permission("shop", "A", ["inspect", "budget"])
            with self.writer.locked("A") as record:
                self.assertEqual(0, record["programGrants"]["shop"]["expires"])
            self.rows[0]["stage"] = "closed"
            pc.member_permission("shop", "A", ["inspect", "budget"])
        with self.assertRaises(self.writer.Held):
            self.reserve("A", "closed", "lane")
        self.send(self.reserve("B", "after", "other"))
        self.assertEqual(18, self.usage()["remaining"])

    def test_review_dispatch_holds_the_group_until_completion(self):
        writer = self.writer
        with mock.patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import model_review
        self.enterContext(mock.patch.object(model_review.policy, "store", self.writer.model.store))
        folder = writer.model.store().parent
        meta = folder / "round-1.meta.json"
        lens = "lens.outcome-correctness"
        meta.write_text(json.dumps(dict(selection=dict(preparation="prep", stage="story", subject="story"),
                                        lenses=[lens], round=1)))
        brief = folder / "brief-r1-short.md"
        brief.write_bytes(b"review")
        state = dict(approval=dict(delivery="A", source={}, revision="1", assignments=dict(story="1"), checkout="lane"),
                     folder=str(folder), consumed=None, active={}, shorts={lens: "short"}, work="review", stage="story",
                     subject="story", identity=dict(round=1, candidate="head", tree="tree", lenses=[lens, "lens.adversarial-testing"]),
                     policyDigest=writer.model.digest({}), floors={}, reviewers={}, continuations=[], history=[],
                     briefs={lens: model_review.sha(brief.read_bytes())})

        decision = dict(status="selected", arguments={}, expected={},
                        selected=dict(bindingDigest="review", host="local", surface="local"))
        live = dict(host="local", surface="local", fresh=True, modelControl=True,
                    effortControl=True, capabilities=["read"], available=[])
        for obj, name, replacement in [
            (writer, "verified", lambda *a, **kw: dict(source={}, spec={})),
            (writer, "review_scope", lambda *a: dict(story="1")),
            (writer, "owning_checkout", lambda *a: None), (writer, "check_candidate", lambda *a: None),
            (writer, "committing", lambda *a, **kw: contextlib.nullcontext()),
            (model_review, "current", lambda *a: state), (writer, "approved_launch", lambda *a: (live, "review")),
            (model_review.policy, "resolve", lambda *a: decision),
            (model_review, "write", lambda *a: None), (model_review.policy, "resume", lambda *a: None),
        ]:
            self.enterContext(mock.patch.object(obj, name, replacement))
        def launch(previous=None):
            return writer.dispatch_review(meta, "prep", lens, live, self.receiver, replace=previous)

        self.receiver.side_effect = TimeoutError
        with self.assertRaises(writer.Held):
            launch()
        failed = self.receiver.call_args.args[0]
        self.settle(failed, received=False)
        previous = failed["operation"]
        self.receiver.reset_mock()
        self.receiver.side_effect = lambda envelope: dict(status="received", operation=envelope["operation"], session="session")
        conflict = Path(failed["result"])
        conflict.write_text("late result")
        with self.assertRaises(writer.Held):
            launch(previous)
        self.receiver.assert_not_called()
        self.assertEqual(0, self.usage()["spent"])
        conflict.unlink()
        blocked = self.reserve("B", "pending", "lane")
        with self.assertRaisesRegex(writer.Held, "slots"):
            launch(previous)
        staged = state["active"][lens]["attempt"]
        self.assertNotEqual(previous, staged)
        self.receiver.assert_not_called()
        self.settle(blocked, received=False)
        self.assertEqual(staged, launch(previous)["attempt"])
        self.receiver.assert_called_once()
        self.assertEqual((1, 2), (self.usage()["spent"], len(self.usage()["running"])))
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "blocked", "lane")
        group = self.usage()["running"]
        with writer.locked("A") as data:
            slot = data["operations"][staged]["slot"]
            decision = dict(selected=dict(bindingDigest="review", host="local", surface="local"), arguments={}, expected={})
            request = writer.reserve(data, slot, ["story"], "resume", decision, receiver=self.receiver,
                                     group=[other for _, other in group])
        with self.assertRaises(self.writer.Held):
            self.send(request, lose=True)
        self.assertEqual(group, self.usage()["running"])
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "blocked-again", "lane")
        writer.acknowledge(request, dict(status="received", operation="resume", session="session"))
        self.assertEqual(group, self.usage()["running"])
        self.end("A")
        self.send(self.reserve("B", "after", "lane"))
        self.assertEqual((2, 1), (self.usage()["spent"], len(self.usage()["running"])))

    def test_missing_session_alone_cannot_restore_capacity(self):
        self.send(self.reserve("A", "first", "lane"))
        self.send(self.reserve("A", "message", "lane"))
        with self.writer.locked("A") as data:
            session = data["sessions"].pop("lane")
            self.writer.save(data)
        for replacement in (None, dict(session, session="different")):
            if replacement:
                with self.writer.locked("A") as data:
                    data["sessions"]["lane"] = replacement
                    self.writer.save(data)
            with self.assertRaises(self.writer.Held):
                self.reserve("B", "new", "lane")
            self.assertNotIn("free", self.pc.launch_summary("shop", self.policy))
        with self.writer.locked("A") as data:
            data["sessions"]["lane"] = session
            self.writer.save(data)
        self.send(self.reserve("B", "new", "lane"))
        self.assertEqual(2, self.usage()["spent"])

    def test_message_after_exhaustion_and_replaced_driver(self):
        self.initialize(1)
        self.send(self.reserve("A", "first", "lane"))
        request = self.reserve("A", "next", "lane")
        original = self.receiver.coverage.side_effect
        self.receiver.coverage.side_effect = lambda identity: dict(original(identity), driver="replacement")
        with self.assertRaises(self.writer.Held):
            self.pc.enroll_driver("shop", self.receiver)
        with self.assertRaises(self.writer.Held):
            self.send(request)
        self.receiver.coverage.side_effect = original
        self.send(request)
        self.assertEqual(["start", "message"], [row["action"] for row in self.calls])
        self.assertEqual((1, 1), (self.usage()["spent"], self.usage()["messages"]))
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "extra", "lane")

    def test_expiry_of_peer_only_during_final_save(self):
        request = self.reserve("A", "pending", "lane")
        with self.writer.locked("B") as data:
            data["programGrants"]["shop"]["expires"] = 100
            self.writer.save(data)
        clock = 99
        save = self.writer.save
        def expire(data):
            nonlocal clock
            save(data)
            clock = 100
        with mock.patch.object(time, "time", lambda: clock), mock.patch.object(self.writer, "save", expire):
            with self.assertRaises(self.writer.Held):
                self.send(request)
        self.assertFalse(self.calls)
        with self.writer.locked("A") as data:
            self.assertEqual("pending", data["operations"]["pending"]["status"])

    def test_stopped_launch_requires_both_absence_proofs(self):
        self.reserve("A", "pending", "lane")
        with self.writer.locked("A") as data:
            data["operations"]["pending"].update(status="ended", ended=dict(evidence="stopped"))
            self.writer.save(data)
        for missing in ("noEffect", "fenced", None):
            def inspect(query):
                return dict(identity=query, status="temporary", evidence="host",
                            noEffect=missing != "noEffect", fenced=missing != "fenced")
            if missing:
                with self.assertRaises(self.writer.Held):
                    self.pc.controls.settle_dispatch("A", "pending", inspect)
                self.assertEqual(1, self.usage()["unknown"])
            else:
                self.pc.controls.settle_dispatch("A", "pending", inspect)
                self.assertEqual((20, set()), (self.usage()["remaining"], self.usage()["running"]))

    def test_split_write_requires_a_fence_then_the_original_driver(self):
        persist = self.pc.decisions.persist

        def interrupt(path, value):
            if path == self.pc.driver_path("shop"):
                raise OSError("interrupted before shared replace")
            persist(path, value)

        with mock.patch.object(self.pc.decisions, "persist", interrupt), self.assertRaises(self.writer.Held):
            self.reserve("A", "split", "lane")
        with self.assertRaises(self.writer.Held):
            self.pc.enroll_driver("shop", self.receiver)
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "blocked", "lane")
        self.assertFalse(self.calls)
        self.settle(dict(delivery="A", operation="split"), received=False)
        self.pc.enroll_driver("shop", self.receiver)
        self.assertEqual(20, self.usage()["remaining"])
        self.send(self.reserve("B", "replacement", "lane"))
        self.assertEqual(1, len(self.calls))

    def test_expiry_during_sending_blocks_effect_and_keeps_reservation(self):
        request = self.reserve("A", "reserved", "lane")
        save = self.writer.save
        clock = time.time()

        def expire(data):
            nonlocal clock
            save(data)
            clock = self.policy["expires"]

        with mock.patch.object(self.writer, "save", expire), mock.patch.object(time, "time", lambda: clock):
            with self.assertRaises(self.writer.Held):
                self.send(request)
        self.assertFalse(self.calls)
        self.assertEqual(1, self.usage()["unknown"])
        with self.assertRaises(self.writer.Held):
            self.send(request)
        self.settle(request, received=False)
        self.assertEqual(20, self.usage()["remaining"])

    def test_spent_launch_stays_spent_after_close_and_renewal(self):
        self.initialize(1)
        request = self.reserve("A", "started", "lane")
        self.assertIn("Reconcile unconfirmed", self.pc.launch_summary("shop", self.policy)["hold"])
        self.send(request)
        self.end("A")
        self.rows[0].update(stage="closed")
        self.pc.enroll_driver("shop", self.receiver)
        self.assertIn("Launch allowance exhausted", self.pc.launch_summary("shop", self.policy)["hold"])
        with self.assertRaises(self.writer.Held):
            self.reserve("B", "over", "lane")
        with self.writer.locked("A") as data:
            data["operations"].clear()
            self.writer.save(data)
        with self.assertRaises(self.writer.Held):
            self.pc.enroll_driver("shop", self.receiver)

    def test_a_stop_frees_capacity_but_requires_independent_launch_evidence(self):
        request = self.reserve("A", "stopped", "lane")
        with self.assertRaises(self.writer.Held):
            self.send(request, lose=True)
        with self.writer.locked("A") as data:
            data["operations"]["stopped"].update(status="ended", ended=dict(evidence="stop"))
            self.writer.save(data)
        self.assertEqual((set(), 1), (self.usage()["running"], self.usage()["unknown"]))
        self.settle(request, received=True)
        self.assertEqual((set(), 1), (self.usage()["running"], self.usage()["spent"]))

    def test_loss_and_messages(self):
        self.send(self.reserve("A", "first", "lane"))
        self.send(self.reserve("A", "message", "lane"))
        request = self.reserve("B", "review", "review:one")
        with self.assertRaises(self.writer.Held):
            self.send(request, lose=True)
        with self.assertRaises(self.writer.Held):
            self.send(request)
        with self.assertRaises(self.writer.Held):
            self.reserve("A", "another", "advice:one")
        self.assertIn("All slots reserved", self.pc.launch_summary("shop", self.policy)["hold"])
        self.assertEqual(["start", "message", "start"], [r["action"] for r in self.calls])
        self.assertEqual((1, 1, 1), tuple(self.usage()[k] for k in ("spent", "unknown", "messages")))
        self.pc.enroll_driver("shop", self.receiver)
        self.assertEqual(1, self.usage()["unknown"])
        self.assertEqual("received", self.settle(request, received=True)["status"])
        self.assertEqual("received", self.settle(request, received=True)["status"])
        self.assertEqual((2, 0, 3), (self.usage()["spent"], self.usage()["unknown"], len(self.calls)))
        self.routes.remove("message")
        with self.assertRaises(self.writer.Held):
            self.reserve("A", "more", "lane")

    def test_coverage_loss_and_damaged_writer_never_call_the_receiver(self):
        request = self.reserve("A", "reserved", "lane")
        with self.writer.locked("B") as data:
            permission = data["programGrants"].pop("shop")
            self.writer.save(data)
        with self.assertRaises(self.writer.Held):
            self.send(request)
        with self.writer.locked("B") as data:
            data["programGrants"]["shop"] = permission
            self.writer.save(data)
        self.rows[1]["source"] = "card"
        with self.assertRaises(self.writer.Held):
            self.send(request)
        self.rows[1]["source"] = "record"
        for route in self.routes.copy():
            with mock.patch.object(self, "routes", [r for r in self.routes if r != route]):
                with self.assertRaises(self.writer.Held):
                    self.send(request)
        for path in [*self.writer.paths("B"), self.pc.driver_path("shop")]:
            original = path.read_bytes()
            path.unlink()
            with self.assertRaises(self.writer.Held):
                self.send(request)
            path.write_text("{")
            with self.assertRaises(self.writer.Held):
                self.send(request)
            path.write_bytes(original)
            path.chmod(0o600)
        self.assertFalse(self.calls)
        self.send(request)
        self.assertEqual(1, len(self.calls))


if __name__ == "__main__":
    unittest.main()
