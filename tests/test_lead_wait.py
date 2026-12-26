"""The lead's own wake: `wait` reads the record and the machine, and returns on what needs the lead."""

from __future__ import annotations

import contextlib
import hashlib
import io
import importlib.util
import json
import os
import re
import shutil
import signal
import threading
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.quiet_git import quieten


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/orchestrate-work/SKILL.md"
GUIDE = ROOT / "skills/orchestrate-work/references/orchestration-guide.md"
RUN_DELIVERY_BRIEF = ROOT / "skills/run-delivery/templates/lane-brief.md"
TOOL = ROOT / "skills/orchestrate-work/scripts/delivery_state.py"
EVENT_KINDS = ("candidate.handed", "check.failed", "candidate.merged", "candidate.stopped", "base.broken", "blocker.recorded",
               "serving.held", "target.settled", "message.received")
GIB = 2**30
HEAD = "a" * 40
# Each kind these tests journal, with facts of its shape. A kind the registry gives a cause names a check's start.
FACTS = {
    "candidate.handed": {"head": HEAD, "changeRequest": "cr-1", "checks": []},
    "check.failed": {"check": "unit", "timedOut": False, "failing": [], "more": 0, "log": "logs/unit.log"},
    "candidate.merged": {"head": HEAD},
    "candidate.stopped": {"reason": "check_failed", "detail": "unit failed on the piece."},
    "base.broken": {"source": "queue", "detail": "unit fails on the main line."},
    "blocker.recorded": {"text": "The lead must choose."},
    "serving.held": {"why": "Serving is held: the setup failed."},
    "target.settled": {"target": "main", "peers": ["FX-9"], "stories": ["FX-92"], "seconds": 600},
    "message.received": {"sender": "ama", "senderRef": "u-1", "messageRef": "m-1", "replyTo": "p-1", "text": "Go ahead.",
                         "truncated": False},
    "decision.recorded": {"text": "Carry the review", "why": "It still holds."},
    "base.rerun.stopped": {"base": {"ref": "main", "head": HEAD}, "head": HEAD, "seconds": 3, "why": "The runner was stopped."},
}
CAUSED = ("check.failed", "base.rerun.stopped")
# Who an entry of a piece's kind names, for its words.
NAMED = {"candidate.handed": ("--lane", "lane-1", "--subject", "work-q"), "candidate.merged": ("--subject", "work-q"),
         "candidate.stopped": ("--subject", "work-q"), "target.settled": ("--subject", "work-q")}


def _load_tool():
    spec = importlib.util.spec_from_file_location("delivery_state_for_wait", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


state_tool = _load_tool()
CAPACITY = 4


def _machine_directory(case: unittest.TestCase) -> Path:
    """A fresh machine directory for this test alone, with an explicit capacity, so a wait's ``machine`` doesn't
    depend on the test order, on other tests' claims or on the core count. Subprocess waits inherit it."""
    folder = Path(case.enterContext(tempfile.TemporaryDirectory())) / "machine"
    folder.mkdir()
    (folder / "capacity.json").write_text(json.dumps({"schemaVersion": "machine-capacity/1", "slots": CAPACITY,
                                                      "setAt": "2026-11-20T00:00:00.000Z", "why": "a test's own ledger"},
                                                     indent=2) + "\n", encoding="utf-8")
    case.enterContext(mock.patch.dict(os.environ, {"AGENT_SKILLS_MACHINE_DIR": str(folder)}))
    return folder


def _ledger_fields(**values) -> dict:
    """An empty ledger's part of a wait's ``machine``, at this test's capacity."""
    return {"capacity": CAPACITY, "used": 0, "running": [], "waiting": [], "overrides": [], **values}


def _tree(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*")) if path.is_file()
    }


def host_env(session: str | None = None) -> dict[str, str]:
    """This process's environment as another host's, with nothing Claude Code sets, or as Claude Code's session
    ``session``: so a case reads the same wherever the suite runs."""
    env = {key: value for key, value in os.environ.items() if key not in ("CLAUDECODE", flow.SESSION_VARIABLE)}
    return {**env, "CLAUDECODE": "1", flow.SESSION_VARIABLE: session} if session else env


# A shim each wait of a Record starts under: once the wait's loop is entered, it counts every journal read the loop
# makes, one byte per read, in the file READS_VARIABLE names. A row then journals once the wait has read, by the count,
# where a sleep would guess how long a loaded machine takes to start it.
# LATE_VARIABLE, when set, holds the loop's first read back by that many seconds, as a loaded machine starts a wait.
READS_VARIABLE = "LEAD_WAIT_TEST_READS"
LATE_VARIABLE = "LEAD_WAIT_TEST_FIRST_READ_LATE"
READS_SHIM = (
    "import os, sys, time\n"
    f"_reads = os.environ.get({READS_VARIABLE!r})\n"
    f"_late = float(os.environ.get({LATE_VARIABLE!r}) or 0)\n"
    "def _counting(read):\n"
    "    def counted(directory):\n"
    "        global _late\n"
    "        if _late:\n"
    "            time.sleep(_late)\n"
    "            _late = 0\n"
    "        entries = read(directory)\n"
    "        with open(_reads, 'ab') as out:\n"
    "            out.write(b'.')\n"
    "        return entries\n"
    "    return counted\n"
    "def _enter(frame, event, arg):\n"
    "    if event == 'call' and frame.f_code.co_name == 'wait_for_lead':\n"
    "        frame.f_globals['read_journal'] = _counting(frame.f_globals['read_journal'])\n"
    "        sys.settrace(None)\n"
    "    return None\n"
    "if _reads:\n"
    "    sys.settrace(_enter)\n"
)


class Record:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.tool("init", "--headline", "Fixture")

    def tool(self, *arguments: str) -> dict:
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.directory), *arguments],
                              capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise AssertionError(done.stdout + done.stderr)
        return json.loads(done.stdout)

    def journal(self, kind: str, **facts: object) -> int:
        """Journal one entry of ``kind``, with its facts, or ``facts`` in their place; its cause first, when it needs one."""
        cause = ()
        if kind in CAUSED:
            cause = ("--because", str(self.tool("journal", "--kind", "check.started", "--data", "{}")["entry"]["id"]))
        data = json.dumps(facts or FACTS[kind])
        return self.tool("journal", "--kind", kind, "--data", data, *cause, *NAMED.get(kind, ()))["entry"]["id"]

    def add_lanes(self, *lanes: str) -> None:
        version = self.tool("show")["state"]["version"]
        patch = {"lanes": [{"id": lane, "title": lane, "focus": "work", "state": "working", "waitingOn": None,
                            "since": "2026-11-03T00:00:00Z"} for lane in lanes]}
        self.tool("patch", "--writer", "lead", "--version", str(version), "--patch", json.dumps(patch))

    def lane_state(self, lane: str, state: str, *, text: str = "", waiting_on: str = "lead") -> None:
        self.tool("focus", f"--lane={lane}", "--text", text or state, "--state", state,
                  f"--waiting-on={waiting_on if state == 'blocked' else ''}")

    def wait_argv(self, *arguments: str, timeout: str = "20") -> list[str]:
        """The command line every wait of this record starts with."""
        return [sys.executable, "-B", str(TOOL), "--dir", str(self.directory), "wait", *CALM_WAIT, *arguments, "--poll",
                "0.05", "--timeout", timeout]

    def start_wait(self, *arguments: str, timeout: str = "300", first_read_late: float = 0) -> subprocess.Popen:
        """Start a wait under the reads shim. Its default timeout outlasts any row's own bounds, so only the record or
        a row's kill ends it: on a loaded machine it lasts until the event."""
        shim = self.directory.parent / "wait-shim"  # beside the record, so the record stays the wait's alone
        shim.mkdir(exist_ok=True)
        (shim / "sitecustomize.py").write_text(READS_SHIM, encoding="utf-8")
        self.started = getattr(self, "started", 0) + 1
        reads = shim / f"wait-{self.started}.reads"
        path = os.pathsep.join(part for part in (str(shim), os.environ.get("PYTHONPATH", "")) if part)
        process = subprocess.Popen(
            self.wait_argv(*arguments, timeout=timeout),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, "PYTHONPATH": path, READS_VARIABLE: str(reads),
                 **({LATE_VARIABLE: repr(first_read_late)} if first_read_late else {})},
        )
        process.reads = reads
        return process

    @staticmethod
    def reads(process: subprocess.Popen) -> int:
        """How many journal reads the wait's loop has finished."""
        with contextlib.suppress(FileNotFoundError):
            return process.reads.stat().st_size
        return 0

    def wait(self, *arguments: str, timeout: str = "0.3") -> tuple[int, dict]:
        process = self.start_wait(*arguments, timeout=timeout)
        stdout, _ = process.communicate(timeout=30)
        return process.returncode, json.loads(stdout)


# Thresholds nothing here reaches, so only the record can end these waits. The swap baseline is pinned too: given none,
# a wait takes the live reading as its baseline and lowers it whenever swap falls, so two waits' restarts would differ.
CALM_WAIT = ("--load-multiple", "1000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2**60),
             "--swap-baseline", "0")


def _finish(process: subprocess.Popen) -> tuple[int, dict]:
    stdout, _ = process.communicate(timeout=30)
    return process.returncode, json.loads(stdout)


def _stdout() -> io.TextIOWrapper:
    """A stdout the tool's emit writes to in-process: it writes bytes to sys.stdout.buffer."""
    return io.TextIOWrapper(io.BytesIO(), encoding="utf-8")


class RecordCase(unittest.TestCase):
    def setUp(self) -> None:
        self.machine = _machine_directory(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.record = Record(Path(temporary.name) / "state")

    def assert_running(self, process: subprocess.Popen, seconds: float = 120) -> None:
        """Return once the wait has finished three journal reads since this call, and is still running.

        Guards against journalling before the wait has read: a wait takes the journal's last entry at its first read as
        seen, so an entry journalled before it is missed. The third read began after the second ended, which began
        after this call, so its loop read whatever was journalled before this call and didn't end on it. ``seconds``
        only bounds a wait that hangs."""
        self.addCleanup(process.kill)
        target = self.record.reads(process) + 3
        deadline = time.monotonic() + seconds
        while self.record.reads(process) < target:
            if process.poll() is not None:
                self.fail(f"the wait ended before anything needed the lead, after {self.record.reads(process)} reads")
            if time.monotonic() > deadline:
                self.fail(f"the wait made {self.record.reads(process)} of {target} journal reads within {seconds}s")
            time.sleep(0.02)
        self.assertIsNone(process.poll(), "the wait ended before anything needed the lead")


class EventTests(RecordCase):
    def test_each_event_ends_a_running_wait_and_is_named(self) -> None:
        for kind in EVENT_KINDS:
            with self.subTest(kind=kind):
                process = self.record.start_wait()
                self.assert_running(process)
                identifier = self.record.journal(kind)
                code, result = _finish(process)
                self.assertEqual(code, 0)
                self.assertEqual(result["woke"], "event")
                self.assertEqual([(event["id"], event["kind"]) for event in result["events"]], [(identifier, kind)])
                # Each event tells its facts, in the registry's words, and no sentence.
                event = result["events"][0]
                self.assertEqual(event["data"], FACTS[kind])
                self.assertNotIn("summary", event)
                self.assertTrue(event["head"].strip())
                if kind == "blocker.recorded":
                    self.assertEqual((event["head"], event["line"]), ("Work was blocked", "The lead must choose."))
                self.assertEqual(result["through"], identifier)
                if kind == "base.broken":
                    # A standing break wakes each wait that hasn't seen it, so the next kind's wait starts repaired.
                    self.record.journal("base.repaired", source="lead", head=HEAD)

    def test_a_stopped_base_rerun_does_not_end_a_running_wait(self) -> None:
        # The queue checks the candidate again itself; only a second stop at the same heads, as candidate.stopped, wakes.
        process = self.record.start_wait()
        self.assert_running(process)
        self.record.journal("base.rerun.stopped")
        self.assert_running(process)
        identifier = self.record.journal("candidate.stopped", reason="base_rerun_stopped", detail="Stopped twice at the same heads.")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual([(event["id"], event["kind"]) for event in result["events"]], [(identifier, "candidate.stopped")])

    def test_a_candidate_put_back_in_the_queue_wakes_no_wait_and_a_stop_does(self) -> None:
        # A pause, which the queue journals as a stop with requeued true, needs nothing of the lead. The waits are given
        # a minute, so only an event ends them on a loaded machine.
        process = self.record.start_wait(timeout="60")
        self.assert_running(process)
        self.record.journal("candidate.stopped", reason="check_failed", detail="Paused for a base move.", requeued=True)
        self.assert_running(process)
        for number, data in enumerate(({"requeued": False}, {})):
            with self.subTest(data=data):
                if number:
                    process = self.record.start_wait(timeout="60")
                    self.assert_running(process)
                identifier = self.record.journal("candidate.stopped", reason="check_failed", detail="unit failed.",
                                                 **data)
                code, result = _finish(process)
                self.assertEqual(code, 0)
                self.assertEqual([(event["id"], event["kind"]) for event in result["events"]],
                                 [(identifier, "candidate.stopped")])
                self.assertEqual(state_tool.is_wake({"kind": "candidate.stopped", "data": data}, []), True)
        self.assertIs(state_tool.is_wake({"kind": "candidate.stopped", "data": {"requeued": True}}, []), False)

    def test_a_hand_off_through_the_tool_ends_a_running_wait(self) -> None:
        self.record.add_lanes("lane-1")
        version = self.record.tool("show")["state"]["version"]
        planned = {"planned": [{"subject": "T-1", "title": "Ticket", "lane": "lane-1", "stage": "building"}]}
        self.record.tool("patch", "--writer", "lead", "--version", str(version), "--patch", json.dumps(planned))
        process = self.record.start_wait()
        self.assert_running(process)
        self.record.tool("handoff", "--lane", "lane-1", "--subject", "T-1", "--head", "a" * 40,
                         "--change-request", "https://example.invalid/1", "--rounds", "1")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual(result["events"][0]["kind"], "candidate.handed")
        self.assertEqual(result["events"][0]["subject"], "T-1")

    def test_an_event_after_a_late_first_read_still_ends_it(self) -> None:
        # Guards against journalling on a guess: the first read comes 1.5s late, as on a loaded machine, so a row that
        # journals after a fixed sleep has its event taken as seen, and this wait expires instead of waking.
        process = self.record.start_wait(first_read_late=1.5)
        self.assert_running(process)
        identifier = self.record.journal("candidate.merged")
        code, result = _finish(process)
        self.assertEqual((code, result["woke"]), (0, "event"))
        self.assertEqual([event["id"] for event in result["events"]], [identifier])

    def test_an_entry_of_another_kind_does_not_end_it(self) -> None:
        # Long enough for assert_running's three reads on a loaded machine, before the expiry the row asserts.
        process = self.record.start_wait(timeout="3")
        self.assert_running(process)
        self.record.journal("decision.recorded")
        code, result = _finish(process)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["events"], [])

    def test_an_entry_before_the_start_id_does_not_end_it(self) -> None:
        first = self.record.journal("candidate.merged")
        code, result = self.record.wait("--after", str(first))
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["events"], [])

    def test_without_a_start_id_it_starts_after_the_last_entry(self) -> None:
        self.record.journal("candidate.merged")
        code, _ = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)

    def test_an_entry_written_between_two_waits_is_not_missed(self) -> None:
        self.record.journal("decision.recorded")
        code, first = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        between = self.record.journal("candidate.stopped")
        code, second = self.record.wait(*first["restart"])
        self.assertEqual(code, 0)
        self.assertEqual([event["id"] for event in second["events"]], [between])

    def test_every_event_since_the_start_id_is_returned_together(self) -> None:
        start = self.record.journal("decision.recorded")
        merged = self.record.journal("candidate.merged")
        self.record.journal("decision.recorded")
        blocker = self.record.journal("blocker.recorded")
        code, result = self.record.wait("--after", str(start))
        self.assertEqual(code, 0)
        self.assertEqual([event["id"] for event in result["events"]], [merged, blocker])

    def test_an_expiry_has_its_own_exit_code(self) -> None:
        code, result = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertNotIn(code, (0, 1, 2))
        self.assertEqual(result["woke"], "expired")
        self.assertTrue(result["ok"])

    def test_the_state_directory_is_byte_identical_after_a_wait(self) -> None:
        self.record.add_lanes("lane-1")
        first = self.record.journal("candidate.merged")
        before = _tree(self.record.directory)
        self.assertEqual(self.record.wait()[0], state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(_tree(self.record.directory), before)
        self.assertEqual(self.record.wait("--after", str(first - 1))[0], 0)
        self.assertEqual(_tree(self.record.directory), before)


class QueuedAssignmentWakeTests(RecordCase):
    """An assignment the supervisor gave when its blocker merged wakes the lead, naming the message to send the lane;
    a plain assignment, and one that answers nothing queued, wake nothing."""

    def test_only_the_assignment_that_answers_a_queued_one_wakes_and_its_words_name_the_message(self) -> None:
        self.record.add_lanes("lane-1")
        start = self.record.tool("journal", "--kind", "assignment.queued", "--lane", "lane-1", "--subject", "T-2",
                                 "--data", json.dumps({"lane": "lane-1", "title": "Lane 1", "after": "T-1"}))["entry"]["id"]
        plain = self.record.tool("journal", "--kind", "lane.assigned", "--lane", "lane-1", "--subject", "T-3",
                                 "--data", json.dumps({"title": "Ticket"}))["entry"]["id"]
        code, result = self.record.wait("--after", str(start))
        self.assertEqual((code, result["events"]), (state_tool.WAIT_EXPIRED_EXIT, []))
        given = self.record.tool("journal", "--kind", "lane.assigned", "--lane", "lane-1", "--subject", "T-2",
                                 "--data", json.dumps({"title": "Ticket", "base": HEAD}), "--answers",
                                 str(start))["entry"]["id"]
        code, result = self.record.wait("--after", str(plain))
        self.assertEqual(code, 0)
        self.assertEqual([(event["id"], event["kind"], event["data"]) for event in result["events"]],
                         [(given, "lane.assigned", {"title": "Ticket", "base": HEAD})])
        words = flow.wake_words({"wake": 4, **result})
        self.assertIn(f"  T-2 starts on lane-1 from {HEAD[:12]}: send the lane its message, assignments/T-2.md", words)
        lead = types.SimpleNamespace(flow_log=Path("/flow"), delivery="FX-1")
        self.assertIn(f"  T-2 starts on lane-1 from {HEAD[:12]}: send the lane its message, /flow/FX-1.assignments/T-2.md",
                      flow.wake_words({"wake": 4, **result}, lead))
        # A plain assignment's words name no message.
        self.assertEqual([line for line in flow.wake_words({"wake": 5, "woke": "event", "through": plain, "events": [
            {"id": plain, "kind": "lane.assigned", "subject": "T-3", "lane": "lane-1", "data": {"title": "Ticket"}}]})
                          if "message" in line], [])


class StandingBreakTests(RecordCase):
    """A standing break is a held condition: a wait that hasn't seen it ends on it once, naming the repair."""

    def test_a_wait_started_after_a_break_ends_once_names_the_repair_and_wakes_again_on_a_second_break(self) -> None:
        broken = self.record.journal("base.broken")
        code, woken = self.record.wait()
        self.assertEqual((code, woken["woke"], woken["events"]), (0, "event", []))
        self.assertEqual(woken["baseBroken"]["entry"], broken)
        self.assertEqual(woken["baseBroken"]["data"], FACTS["base.broken"])
        self.assertEqual(len(woken["baseBroken"]["repair"]), 2)
        self.assertIn("delivery_state.py repair --subject KEY", woken["baseBroken"]["repair"][0])
        self.assertIn("base.repaired", woken["baseBroken"]["repair"][1])
        self.assertIn(f"--seen-break={broken}", woken["restart"])
        # Restarted with its restart, it stays quiet while the same break stands.
        process = self.record.start_wait(*woken["restart"])
        self.assert_running(process)
        self.record.journal("base.repaired", source="lead", head=HEAD)
        self.assert_running(process)
        again = self.record.journal("base.broken", source="queue", detail="unit fails on the main line again.")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual([event["id"] for event in result["events"]], [again])
        self.assertEqual(result["baseBroken"]["entry"], again)

    def test_a_restart_after_a_break_woke_it_as_an_event_stays_quiet(self) -> None:
        process = self.record.start_wait()
        self.assert_running(process)
        broken = self.record.journal("base.broken")
        code, woken = _finish(process)
        self.assertEqual([event["id"] for event in woken["events"]], [broken])
        self.assertEqual(woken["baseBroken"]["entry"], broken)
        code, result = self.record.wait(*woken["restart"], timeout="0.3")
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertIsNone(result["baseBroken"])

    def test_a_break_repaired_before_the_wait_started_wakes_nothing(self) -> None:
        self.record.journal("base.broken")
        self.record.journal("base.repaired", source="lead", head=HEAD)
        code, result = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertIsNone(result["baseBroken"])
        self.assertFalse(any(argument.startswith("--seen-break=") for argument in result["restart"]))


class FailureTests(RecordCase):
    def test_a_malformed_journal_is_an_error_exit(self) -> None:
        with (self.record.directory / "journal.jsonl").open("ab") as journal:
            journal.write(b"not json\n")
        code, result = self.record.wait()
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "journal_invalid")

    def test_a_journal_that_turns_malformed_during_the_wait_is_an_error_exit(self) -> None:
        process = self.record.start_wait()
        self.assert_running(process)
        with (self.record.directory / "journal.jsonl").open("ab") as journal:
            journal.write(b"not json\n")
        code, result = _finish(process)
        self.assertEqual(code, 1)
        self.assertEqual(result["code"], "journal_invalid")

    def test_a_missing_state_directory_is_an_error_exit(self) -> None:
        missing = Record.__new__(Record)
        missing.directory = self.record.directory.parent / "missing"
        code, result = missing.wait()
        self.assertEqual(code, 1)
        self.assertEqual(result["code"], "state_missing")
        self.assertFalse(missing.directory.exists())

    def test_a_partly_written_last_line_is_not_a_crash(self) -> None:
        with (self.record.directory / "journal.jsonl").open("ab") as journal:
            journal.write(b'{"id": 99, "kind": "candidate.mer')
        code, result = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["events"], [])

    def test_a_start_id_past_the_journal_is_refused_rather_than_waited_on(self) -> None:
        code, result = self.record.wait("--after", "99")
        self.assertEqual(code, 1)
        self.assertEqual(result["code"], "wait_invalid")

    def test_an_unbounded_or_empty_argument_is_refused(self) -> None:
        for arguments in (("--timeout", "inf"), ("--timeout", "nan"), ("--timeout", "-1"), ("--poll", "0"),
                          ("--poll", "nan"), ("--load-multiple", "-1"), ("--after", "-1")):
            with self.subTest(arguments=arguments):
                done = subprocess.run(
                    [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *arguments],
                    capture_output=True, text=True, check=False, timeout=30,
                )
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(json.loads(done.stdout)["code"], "wait_invalid")


class AttentionWakeTests(RecordCase):
    """A wait wakes once for each attention item in the running supervisor's fresh "Needs you": an item of an attention
    kind, or one marked overdue, at each level. A stopped or stale list wakes nothing."""

    def needs(self, *items: dict, running: bool = True, fresh: float = 600) -> None:
        stale = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + fresh))
        (self.record.directory / "needs-you.json").write_text(json.dumps(
            {"spec": "delivery-needs-you/1", "running": running, "staleAfter": stale, "items": list(items)}))

    @staticmethod
    def item(kind: str, source: str, level: str | None = None, since: str = "2026-12-21T00:00:00Z") -> dict:
        return {"kind": kind, "source": source, "text": f"{kind} at {source}", "since": since, "who": "lead",
                "holding": False, **({"overdue": {"level": level, "seconds": 4000, "limit": 3600}} if level else {})}

    def test_an_attention_item_wakes_once_and_again_when_it_comes_back(self) -> None:
        self.needs(self.item("hostedStopped", "the watcher"))
        code, result = self.record.wait()
        self.assertEqual((code, result["woke"]), (0, "attention"))
        self.assertEqual(result["attention"], [{"kind": "hostedStopped", "text": "hostedStopped at the watcher",
                                                "since": "2026-12-21T00:00:00Z", "level": "new"}])
        self.assertIn("--seen-attention=hostedStopped@the watcher@new", result["restart"])
        code, again = self.record.wait(*result["restart"])
        self.assertEqual((code, again["attention"]), (state_tool.WAIT_EXPIRED_EXIT, []))
        # Cleared, it is forgotten; raised again, it wakes again.
        self.needs()
        code, cleared = self.record.wait(*again["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertFalse([word for word in cleared["restart"] if word.startswith("--seen-attention")])
        self.needs(self.item("hostedStopped", "the watcher", since="2026-12-21T01:00:00Z"))
        code, back = self.record.wait(*cleared["restart"])
        self.assertEqual((code, back["woke"], [item["since"] for item in back["attention"]]),
                         (0, "attention", ["2026-12-21T01:00:00Z"]))

    def test_a_stopped_or_stale_list_wakes_nothing(self) -> None:
        for running, fresh in ((False, 600), (True, -60)):
            with self.subTest(running=running, fresh=fresh):
                self.needs(self.item("hostedStopped", "the watcher"), running=running, fresh=fresh)
                code, result = self.record.wait()
                self.assertEqual((code, result["attention"]), (state_tool.WAIT_EXPIRED_EXIT, []))

    def test_a_list_that_says_nothing_clears_nothing_so_a_standing_item_wakes_no_second_time(self) -> None:
        self.needs(self.item("stopped", "entry 4", "lead"))
        code, result = self.record.wait()
        self.assertEqual((code, result["woke"]), (0, "attention"))
        restart = result["restart"]
        for running, fresh in ((False, 600), (True, -60)):
            with self.subTest(running=running, fresh=fresh):
                self.needs(self.item("stopped", "entry 4", "lead"), running=running, fresh=fresh)
                code, result = self.record.wait(*restart)
                self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
                self.assertIn("--seen-attention=stopped@entry 4@lead", result["restart"])
                restart = result["restart"]
        (self.record.directory / "needs-you.json").unlink()
        code, result = self.record.wait(*restart)
        self.assertIn("--seen-attention=stopped@entry 4@lead", result["restart"])
        self.needs(self.item("stopped", "entry 4", "lead"))
        code, result = self.record.wait(*result["restart"])
        self.assertEqual((code, result["attention"]), (state_tool.WAIT_EXPIRED_EXIT, []))

    def test_only_attention_kinds_and_overdue_items_wake_once_at_each_level(self) -> None:
        self.needs(self.item("stopped", "entry 4"), self.item("healthRunning", "fullHealth"))
        code, result = self.record.wait()
        self.assertEqual((code, result["attention"]), (state_tool.WAIT_EXPIRED_EXIT, []))
        self.needs(self.item("stopped", "entry 4"), self.item("laneQuiet", "lane-1's row"))
        code, result = self.record.wait(*result["restart"])
        self.assertEqual([item["kind"] for item in result["attention"]], ["laneQuiet"])
        restart = result["restart"]
        for level in ("lead", "operator"):
            with self.subTest(level=level):
                self.needs(self.item("stopped", "entry 4", level), self.item("laneQuiet", "lane-1's row"))
                code, result = self.record.wait(*restart)
                self.assertEqual((code, [(item["kind"], item["level"]) for item in result["attention"]]),
                                 (0, [("stopped", level)]))
                restart = result["restart"]
        code, result = self.record.wait(*restart)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)


class OutputTests(RecordCase):
    """One wait run is one JSON document. A host that runs it in the background captures stdout and adds lines of its
    own, such as an exit trailer, so the lead reads --output, which holds that one document alone."""

    def output(self) -> Path:
        return self.record.directory.parent / "wait.json"

    def test_stdout_is_one_document_and_a_host_s_trailer_is_what_breaks_a_reader(self) -> None:
        self.record.add_lanes("lane-1")
        first = self.record.journal("candidate.merged")
        process = self.record.start_wait("--after", str(first - 1), timeout="0.3")
        stdout, _ = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0)
        document, end = json.JSONDecoder().raw_decode(stdout)
        self.assertEqual(stdout[end:], "\n", "the tool printed more than one document")
        self.assertEqual(document["woke"], "event")
        # What a background host keeps: the tool's document, then its own trailer, which no JSON reader takes.
        captured = stdout + "[exited with code 0]\n"
        with self.assertRaisesRegex(json.JSONDecodeError, "Extra data"):
            json.loads(captured)

    def test_output_holds_the_one_document_stdout_has_and_restart_keeps_it(self) -> None:
        self.record.add_lanes("lane-1")
        first = self.record.journal("candidate.merged")
        before = _tree(self.record.directory)
        process = self.record.start_wait("--after", str(first - 1), f"--output={self.output()}", timeout="0.3")
        stdout, _ = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(self.output().read_text(encoding="utf-8"), stdout)
        with self.output().open(encoding="utf-8") as stream:
            written = json.load(stream)
        self.assertEqual([event["id"] for event in written["events"]], [first])
        self.assertEqual(written["restart"][-1], f"--output={self.output().resolve()}")
        self.assertEqual(_tree(self.record.directory), before, "a wait wrote to the record")
        # The next wait, from the printed arguments, writes there again: an expiry this time, the file replaced whole.
        code, again = self.record.wait(*written["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(json.loads(self.output().read_text(encoding="utf-8")), again)
        self.assertEqual(again["woke"], "expired")
        self.assertEqual(state_tool.wait_arguments(again["restart"]).output, self.output().resolve())

    def test_a_relative_output_is_carried_into_restart_resolved(self) -> None:
        self.record.add_lanes("lane-1")
        first = self.record.journal("candidate.merged")
        relative = os.path.relpath(self.output())
        code, result = self.record.wait("--after", str(first - 1), f"--output={relative}")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["restart"][-1], f"--output={self.output().resolve()}")
        self.assertTrue(Path(result["restart"][-1].split("=", 1)[1]).is_absolute())

    def test_output_is_written_whole_through_a_temporary_file_moved_onto_it_in_one_call(self) -> None:
        # A reader of --output never sees half a document: the tool writes a temporary file beside FILE, then moves
        # it onto FILE in one call, and never opens FILE for writing itself.
        self.record.add_lanes("lane-1")
        first = self.record.journal("candidate.merged")
        previous = "the previous wait's document\n"
        self.output().write_text(previous, encoding="utf-8")
        argv = ["--dir", str(self.record.directory), "wait", "--load-multiple", "1000000", "--min-free-bytes", "0",
                "--swap-growth-bytes", str(2**60), "--after", str(first - 1), f"--output={self.output()}",
                "--poll", "0.05", "--timeout", "0.3"]
        moves: list[tuple[str, str]] = []
        real_replace = os.replace

        def failed_move(source, destination):
            moves.append((os.fspath(source), os.fspath(destination)))
            self.assertEqual(self.output().read_text(encoding="utf-8"), previous, "FILE was written before the move")
            raise OSError(28, "No space left on device")

        with mock.patch.object(state_tool.os, "replace", failed_move), contextlib.redirect_stdout(_stdout()):
            with self.assertRaises(OSError):
                state_tool.main(argv)
        self.assertEqual(len(moves), 1, moves)
        source, destination = map(Path, moves[0])
        self.assertEqual(destination, self.output().resolve())
        self.assertEqual(source.parent, self.output().resolve().parent, "the temporary file is not in FILE's folder")
        self.assertTrue(source.name.startswith(f".{self.output().name}."), source.name)
        self.assertEqual(self.output().read_text(encoding="utf-8"), previous, "a failed move left FILE changed")
        self.assertEqual(sorted(path.name for path in self.output().parent.glob(f".{self.output().name}.*")), [],
                         "a failed move left its temporary file behind")

        moves.clear()

        def move(source, destination):
            moves.append((os.fspath(source), os.fspath(destination)))
            self.assertEqual(self.output().read_text(encoding="utf-8"), previous, "FILE was written before the move")
            real_replace(source, destination)

        stdout = _stdout()
        with mock.patch.object(state_tool.os, "replace", move), contextlib.redirect_stdout(stdout):
            code = state_tool.main(argv)
        stdout.flush()
        printed = stdout.buffer.getvalue().decode("utf-8")
        self.assertEqual(code, 0, printed)
        self.assertEqual(len(moves), 1, moves)
        self.assertEqual(Path(moves[0][1]), self.output().resolve())
        self.assertEqual(self.output().read_text(encoding="utf-8"), printed)

    def test_a_failed_wait_writes_its_one_error_document_there_too(self) -> None:
        with (self.record.directory / "journal.jsonl").open("ab") as journal:
            journal.write(b"not json\n")
        code, result = self.record.wait(f"--output={self.output()}")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(self.output().read_text(encoding="utf-8")), result)
        self.assertEqual(result["code"], "journal_invalid")

    def test_an_output_in_the_record_or_in_no_folder_is_refused_and_nothing_is_written(self) -> None:
        before = _tree(self.record.directory)
        for output, words in ((self.record.directory / "wait.json", "outside the state directory"),
                              (self.record.directory, "outside the state directory"),
                              (self.record.directory.parent / "no-such-folder/wait.json", "in a folder that exists"),
                              (self.record.directory.parent, "must be a file in a folder that exists")):
            with self.subTest(output=output):
                code, result = self.record.wait(f"--output={output}")
                self.assertEqual((code, result["code"]), (1, "wait_invalid"), result)
                self.assertIn(words, result["error"])
                self.assertFalse((self.record.directory.parent / "no-such-folder").exists())
        self.assertEqual(_tree(self.record.directory), before)

    def test_the_guide_tells_the_lead_to_read_the_output_file(self) -> None:
        text = " ".join(GUIDE.read_text(encoding="utf-8").split())
        self.assertIn("A lead that runs the wait in the background passes `--output <file>` and reads that file", text)
        self.assertIn("not the host's capture of the command's output, which may add lines of its own", text)
        self.assertIn("With run-delivery, the lead reads each wake with `lead-wake`, from the wake log both forms of "
                      "`lead-wait` write.", text)


class BlockedLaneTests(RecordCase):
    def test_a_blocked_lane_ends_a_running_wait_and_is_named(self) -> None:
        self.record.add_lanes("lane-1")
        process = self.record.start_wait()
        self.assert_running(process)
        self.record.lane_state("lane-1", "blocked")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual(result["woke"], "event")
        self.assertEqual([lane["id"] for lane in result["blockedLanes"]], ["lane-1"])
        self.assertEqual(result["blockedLanes"][0]["waitingOn"], "lead")

    def test_a_lane_already_blocked_at_the_start_wakes_it(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked")
        self.assertEqual(self.record.wait()[0], 0)

    def test_restarting_with_the_printed_arguments_does_not_wake_on_the_same_lane(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked")
        _, woken = self.record.wait()
        code, result = self.record.wait(*woken["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["blockedLanes"], [])

    def test_a_seen_lane_that_clears_and_blocks_again_wakes_it(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked")
        _, woken = self.record.wait()
        process = self.record.start_wait(*woken["restart"])
        self.assert_running(process)
        self.record.lane_state("lane-1", "working")
        self.assert_running(process)
        self.record.lane_state("lane-1", "blocked")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual([lane["id"] for lane in result["blockedLanes"]], ["lane-1"])

    def test_a_lane_that_cleared_between_two_waits_is_no_longer_seen(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked")
        _, woken = self.record.wait()
        self.record.lane_state("lane-1", "working")
        code, expired = self.record.wait(*woken["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(_seen_blocked(expired), [])

    def test_a_second_lane_blocking_wakes_it_while_the_first_is_seen(self) -> None:
        self.record.add_lanes("lane-1", "lane-2")
        self.record.lane_state("lane-1", "blocked")
        _, woken = self.record.wait()
        process = self.record.start_wait(*woken["restart"])
        self.assert_running(process)
        self.record.lane_state("lane-2", "blocked")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual([lane["id"] for lane in result["blockedLanes"]], ["lane-2"])
        self.assertEqual(len(_seen_blocked(result)), 2)

    def test_a_lane_that_blocks_again_with_nothing_reading_it_clear_wakes_it(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked", text="question one")
        _, woken = self.record.wait()
        self.record.lane_state("lane-1", "working")
        time.sleep(0.01)
        self.record.lane_state("lane-1", "blocked", text="question two")
        code, result = self.record.wait(*woken["restart"])
        self.assertEqual(code, 0)
        self.assertEqual(result["blockedLanes"][0]["focus"], "question two")

    def test_a_lane_that_clears_and_returns_inside_one_poll_wakes_it(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked")
        _, woken = self.record.wait()
        process = subprocess.Popen(
            [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *woken["restart"],
             "--poll", "1.5", "--timeout", "8"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(0.5)
        self.record.lane_state("lane-1", "working")
        self.record.lane_state("lane-1", "blocked")
        code, result = _finish(process)
        self.assertEqual(code, 0)
        self.assertEqual([lane["id"] for lane in result["blockedLanes"]], ["lane-1"])

    def test_a_changed_question_or_addressee_while_still_blocked_wakes_it(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.lane_state("lane-1", "blocked", text="for the operator", waiting_on="operator")
        _, woken = self.record.wait()
        self.record.lane_state("lane-1", "blocked", text="for the operator", waiting_on="lead")
        code, woken = self.record.wait(*woken["restart"])
        self.assertEqual(code, 0)
        self.record.lane_state("lane-1", "blocked", text="another question", waiting_on="lead")
        code, result = self.record.wait(*woken["restart"])
        self.assertEqual(code, 0)
        self.assertEqual(result["blockedLanes"][0]["focus"], "another question")

    def test_a_lane_id_starting_with_a_dash_survives_the_restart(self) -> None:
        self.record.add_lanes("-odd")
        self.record.lane_state("-odd", "blocked")
        code, woken = self.record.wait()
        self.assertEqual(code, 0)
        code, _ = self.record.wait(*woken["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)

    def test_a_seen_lane_without_its_token_is_refused(self) -> None:
        code, result = self.record.wait("--seen-blocked", "lane-1")
        self.assertEqual(code, 1)
        self.assertEqual(result["code"], "wait_invalid")


class QuietLaneTests(RecordCase):
    """A lane quiet past the threshold is reported as information, once a stretch, and ends no wait."""

    def quiet(self, *arguments: str, timeout: str = "0.3") -> tuple[int, dict]:
        return self.record.wait("--quiet-seconds", "1", *arguments, timeout=timeout)

    def lane_saying(self, state: str = "working") -> None:
        self.record.add_lanes("lane-1")
        self.record.tool("focus", "--lane=lane-1", "--text", "working on it", "--state", state, "--waiting-on=")

    def age(self) -> None:
        # The threshold is a second, so a lane has been quiet past it after this one.
        time.sleep(1.1)

    def test_a_quiet_lane_is_reported_when_the_wait_ends_and_doesnt_end_it(self) -> None:
        self.lane_saying()
        self.age()
        code, result = self.quiet()
        self.assertEqual((code, result["woke"]), (state_tool.WAIT_EXPIRED_EXIT, "expired"))
        self.assertEqual([lane["id"] for lane in result["quietLanes"]], ["lane-1"])
        self.assertEqual(result["quietLanes"][0]["focus"], "working on it")
        self.assertGreaterEqual(result["quietLanes"][0]["quietSeconds"], 1)
        self.assertEqual((result["pressure"], result["blockedLanes"]), ([], []))

    def test_an_event_carries_the_report_with_it(self) -> None:
        self.lane_saying()
        self.age()
        process = self.record.start_wait("--quiet-seconds", "1")
        self.assert_running(process)
        self.record.journal("candidate.merged")
        code, result = _finish(process)
        self.assertEqual((code, result["woke"]), (0, "event"))
        self.assertEqual([lane["id"] for lane in result["quietLanes"]], ["lane-1"])

    def test_a_restart_doesnt_report_the_same_stretch_again(self) -> None:
        self.lane_saying()
        self.age()
        _, first = self.quiet()
        self.assertTrue(first["quietLanes"])
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *first["restart"]],
                              capture_output=True, text=True, check=False, timeout=30)
        again = json.loads(done.stdout)
        self.assertEqual((done.returncode, again["quietLanes"]), (state_tool.WAIT_EXPIRED_EXIT, []))
        # It stays marked as seen across as many restarts as the stretch lasts.
        self.assertEqual(again["restart"], first["restart"])

    def test_the_lane_speaking_ends_the_stretch_and_a_later_one_is_reported(self) -> None:
        self.lane_saying()
        self.age()
        _, first = self.quiet()
        self.record.tool("focus", "--lane=lane-1", "--text", "working on it", "--state", "working", "--waiting-on=")
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *first["restart"]],
                              capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(json.loads(done.stdout)["quietLanes"], [])
        self.age()
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *first["restart"]],
                              capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual([lane["id"] for lane in json.loads(done.stdout)["quietLanes"]], ["lane-1"])

    def test_a_lane_resting_blocked_or_handed_is_not_quiet(self) -> None:
        for state in ("idle", "done", "handed"):
            with self.subTest(state):
                self.lane_saying(state)
                self.age()
                self.assertEqual(self.quiet()[1]["quietLanes"], [])
        self.record.lane_state("lane-1", "blocked")
        self.age()
        self.assertEqual(self.quiet()[1]["quietLanes"], [])

    def test_a_lane_under_the_threshold_is_not_quiet(self) -> None:
        self.lane_saying()
        self.assertEqual(self.record.wait("--quiet-seconds", "3600")[1]["quietLanes"], [])

    def test_a_record_with_no_time_counts_from_when_the_lane_last_changed_state(self) -> None:
        self.record.add_lanes("lane-1")
        path = self.record.directory / "state.json"
        state = state_tool.read_state(self.record.directory)
        del state["lanes"][0]["focusAt"]
        path.write_text(state_tool.dumps(state), encoding="utf-8")
        code, result = self.quiet()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual([lane["id"] for lane in result["quietLanes"]], ["lane-1"])

    def test_an_impossible_time_doesnt_stop_a_wait_ending(self) -> None:
        self.record.add_lanes("lane-1")
        state = state_tool.read_state(self.record.directory)
        state["lanes"][0]["since"] = "2026-13-45T00:00:00Z"
        (self.record.directory / "state.json").write_text(state_tool.dumps(state), encoding="utf-8")
        code, result = self.quiet()
        self.assertEqual((code, result["quietLanes"]), (state_tool.WAIT_EXPIRED_EXIT, []))

    def test_the_threshold_must_be_finite_and_not_negative(self) -> None:
        for value in ("-1", "nan", "inf"):
            with self.subTest(value):
                done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", f"--quiet-seconds={value}", "--timeout", "0"],
                                      capture_output=True, text=True, check=False, timeout=30)
                self.assertNotEqual(done.returncode, 0)
                self.assertNotEqual(done.returncode, state_tool.WAIT_EXPIRED_EXIT)


class RestartTests(RecordCase):
    def setUp(self) -> None:
        super().setUp()
        self.held: list[dict] = []  # the limits each lead-wait's lease is given

    def test_a_first_wait_measures_swap_from_the_reading_its_lease_names_and_a_given_baseline_stands(self) -> None:
        for passed, swap, baseline in (((), 12, 12), (("--swap-baseline", "7"), 12, 7), ((), 0, 0), ((), None, None)):
            with self.subTest(passed=passed, swap=swap):
                words, _ = self.lead_wait_words("--load-multiple", "3", *passed, swap=swap)
                self.assertEqual(state_tool.wait_arguments(words).swap_baseline, baseline)
                self.assertEqual(self.held[-1], {"loadMultiple": 3.0, "swapGrowthBytes": state_tool.WAIT_SWAP_GROWTH_BYTES,
                                                 **({"swapBaselineBytes": baseline} if baseline is not None else {})})

    def test_a_printed_restart_alone_keeps_the_leads_limits(self) -> None:
        done = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", "--timeout", "0.2", "--poll",
             "0.05", *CALM_WAIT],
            capture_output=True, text=True, check=False, timeout=30,
        )
        restart = json.loads(done.stdout)["restart"]
        parsed = state_tool.wait_arguments(restart)
        self.assertEqual((parsed.timeout, parsed.poll, parsed.load_multiple, parsed.min_free_bytes, parsed.swap_growth_bytes,
                          parsed.swap_baseline), (0.2, 0.05, 1000000.0, 0, 2**60, 0))
        again = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *restart],
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(again.returncode, state_tool.WAIT_EXPIRED_EXIT, again.stdout + again.stderr)
        self.assertEqual(json.loads(again.stdout)["restart"], restart)

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    def lead_wait_words(self, *passed: str, terminal: bool = True, swap: int | None = None) -> tuple[list[str], str]:
        """The arguments `lead-wait *passed` starts its wait with, and what it says on standard error of where it
        starts, on the fixture record with its flow log beside it: to a terminal, or to a host's capture."""
        folder = self.record.directory.parent
        c = types.SimpleNamespace(state=self.record.directory, release=ROOT, root=folder, delivery="FX-1",
                                  flow_log=folder / "flow-log")
        started, said = [], (self.Terminal() if terminal else io.StringIO())
        with mock.patch.object(flow, "cfg", lambda: c), mock.patch.object(flow, "record_session", lambda *a: None), \
                mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: started.append(argv) or FakeWait(ticks=0)), \
                mock.patch.object(flow, "hold_lease", lambda state, proc, **k: self.held.append(proc.limits) or 0), \
                mock.patch.object(flow, "swap_in_use", lambda state: swap), contextlib.redirect_stderr(said), \
                self.assertRaises(SystemExit):
            flow.lead_wait(types.SimpleNamespace(wait_args=list(passed), follow=False))
        [argv] = started
        return argv[argv.index("wait") + 1:], said.getvalue()

    def journal_to(self, through: int) -> None:
        """Decisions up to journal entry ``through``, which wake no wait."""
        while ([0] + [e["id"] for e in self.record.tool("show")["journal"]])[-1] < through:
            self.record.tool("journal", "--kind", "decision.recorded", "--data", json.dumps({"text": "On.", "why": "A fixture."}))

    def last_wait(self, after: int) -> list[str]:
        """A last wait into the default output whose restart starts after ``after``: the restart it printed."""
        done = subprocess.run(self.record.wait_argv(timeout="0.2"), capture_output=True, text=True, check=False, timeout=30)
        restart = json.loads(done.stdout)["restart"]
        restart[restart.index("--after") + 1] = str(after)
        output = self.record.directory.parent / "flow-log/FX-1.wait.json"
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps({"ok": True, "woke": "expired", "restart": restart}))
        return restart

    def test_a_bare_lead_wait_starts_where_the_last_wait_stopped_and_hears_what_came_since(self) -> None:
        self.journal_to(10)
        restart = self.last_wait(10)
        stop = self.record.journal("candidate.stopped")
        self.assertEqual(stop, 11)
        words, said = self.lead_wait_words()
        self.assertEqual(words[:len(restart)], restart)
        self.assertIn("listening after journal entry 10, where the last wait stopped", said)
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *words],
                              capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([event["id"] for event in json.loads(done.stdout)["events"]], [11])

    def test_with_no_last_wait_or_one_that_doesnt_fit_it_starts_at_the_journals_end(self) -> None:
        self.journal_to(6)
        words, said = self.lead_wait_words()
        self.assertEqual(words[:2], ["--after", "6"])
        self.assertIn("listening after journal entry 6, the journal's last entry", said)
        # A host's capture merges standard error with the wait's one document: it is told nothing there.
        self.assertEqual(self.lead_wait_words(terminal=False), (words, ""))
        # A restart past the journal's last entry is from another record, or one since rebuilt: it doesn't fit.
        self.last_wait(40)
        words, said = self.lead_wait_words()
        self.assertEqual(words[:2], ["--after", "6"])
        self.assertNotIn("40", words)

    def test_the_leads_own_arguments_win_over_the_last_waits(self) -> None:
        self.journal_to(6)
        self.assertEqual(self.record.journal("candidate.stopped"), 7)
        self.journal_to(10)
        restart = self.last_wait(10)
        words, said = self.lead_wait_words("--after", "5", "--timeout", "0.4")
        parsed = state_tool.wait_arguments(words)
        self.assertEqual((parsed.after, parsed.timeout), (5, 0.4))
        self.assertEqual((words.count("--after"), words.count("--timeout")), (1, 1))
        # The rest of the last wait's arguments still stand beneath.
        self.assertEqual(parsed.swap_baseline, state_tool.wait_arguments(restart).swap_baseline)
        self.assertIn("listening after journal entry 5, as --after gave it", said)
        done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *words],
                              capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([event["id"] for event in json.loads(done.stdout)["events"]], [7])

    def test_an_option_the_lead_gives_replaces_the_restarts_in_either_form(self) -> None:
        self.assertEqual(flow.beneath(["--after", "10", "--seen-pressure=disk"], ["--seen-pressure=load"]),
                         ["--after", "10", "--seen-pressure=load"])
        self.assertEqual(flow.beneath(["--after", "10", "--poll", "1.0"], ["--after=5"]), ["--poll", "1.0", "--after=5"])
        self.assertEqual(flow.beneath(["--after", "10", "--seen-pressure=disk"], ["--seen-pressure", "load"]),
                         ["--after", "10", "--seen-pressure", "load"])

    def test_an_unknown_held_signal_is_a_usage_error(self) -> None:
        done = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", "--seen-pressure=swap"],
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)


def _seen_blocked(result: dict) -> list[str]:
    return [argument for argument in result["restart"] if argument.startswith("--seen-blocked=")]


def _reading(**values) -> dict:
    return {"cores": 16, "load5": 1.0, "diskFreeBytes": 500 * GIB, "swapUsedBytes": 1 * GIB, **values}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class MachineCase(RecordCase):
    def run_wait(self, readings: list[dict], *, timeout: float = 100, **options) -> tuple[int, dict]:
        queued = iter(readings)
        last = [readings[-1]]

        def read_machine(_directory: Path) -> dict:
            last[0] = next(queued, last[0])
            return last[0]

        clock = Clock()
        options.setdefault("after", None)
        return state_tool.wait_for_lead(self.record.directory, timeout=timeout, poll=10, read_machine=read_machine,
                                        clock=clock, sleep=clock.sleep, **options)

    def restart(self, readings: list[dict], woken: dict, **options) -> tuple[int, dict]:
        return self.run_wait(readings, **_restart_options(woken), **options)


def _restart_options(result: dict) -> dict:
    """The printed arguments, read as the command line would read them."""
    parsed = state_tool.wait_arguments(result["restart"])
    return {"after": parsed.after, "seen_blocked": parsed.seen_blocked, "seen_pressure": parsed.seen_pressure,
            "swap_baseline": parsed.swap_baseline, "load_multiple": parsed.load_multiple,
            "min_free_bytes": parsed.min_free_bytes, "swap_growth_bytes": parsed.swap_growth_bytes,
            "seen_claims": parsed.seen_claim, "claim_wait_seconds": parsed.claim_wait_seconds}


class CalmWaitTests(MachineCase):
    """The calm thresholds the record's waits start with keep a restart as it was when swap falls between two waits."""

    def test_a_falling_swap_reading_leaves_the_restart_as_it_was(self) -> None:
        # The arguments the record's own waits start with, read as the command line reads them.
        argv = self.record.wait_argv()
        parsed = state_tool.wait_arguments(argv[argv.index("wait") + 1:])
        calm = {"swap_baseline": parsed.swap_baseline, "load_multiple": parsed.load_multiple,
                "min_free_bytes": parsed.min_free_bytes, "swap_growth_bytes": parsed.swap_growth_bytes}
        code, first = self.run_wait([_reading(swapUsedBytes=10 * GIB)], **calm)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        code, again = self.restart([_reading(swapUsedBytes=4 * GIB)], first)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(again["restart"], first["restart"])


class UnsetAfterTests(MachineCase):
    """A wait given no `--after` starts at the entry it first reads and hears every one after it."""

    def test_it_wakes_for_an_entry_journaled_after_its_first_read_and_for_none_before(self) -> None:
        self.record.journal("blocker.recorded")
        journaled: list[int] = []

        def read_machine(_directory: Path) -> dict:
            # Each poll reads the journal first, so this entry lands after the wait has taken its start.
            if not journaled:
                journaled.append(self.record.journal("blocker.recorded"))
            return _reading()

        clock = Clock()
        code, result = state_tool.wait_for_lead(self.record.directory, after=None, timeout=100, poll=10,
                                                read_machine=read_machine, clock=clock, sleep=clock.sleep)
        self.assertEqual((code, [event["id"] for event in result["events"]]), (0, journaled))


class PressureTests(MachineCase):
    def test_sustained_load_ends_it_and_names_the_value(self) -> None:
        code, result = self.run_wait([_reading(), _reading(load5=37.0)])
        self.assertEqual(code, 0)
        self.assertEqual(result["woke"], "pressure")
        self.assertEqual(result["pressure"][0]["signal"], "load")
        self.assertEqual(result["pressure"][0]["value"], 37.0)
        self.assertEqual(result["pressure"][0]["limit"], 32.0)

    def test_load_at_the_multiple_does_not_end_it(self) -> None:
        code, _ = self.run_wait([_reading(load5=32.0)])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)

    def test_low_free_disk_ends_it_and_names_the_value(self) -> None:
        code, result = self.run_wait([_reading(), _reading(diskFreeBytes=5 * GIB)])
        self.assertEqual(code, 0)
        self.assertEqual(result["pressure"][0]["signal"], "disk")
        self.assertEqual(result["pressure"][0]["value"], 5 * GIB)
        self.assertEqual(result["pressure"][0]["limit"], state_tool.WAIT_MIN_FREE_BYTES)

    def test_swap_growth_since_the_start_ends_it_and_names_the_value(self) -> None:
        code, result = self.run_wait([_reading(swapUsedBytes=10 * GIB), _reading(swapUsedBytes=15 * GIB)])
        self.assertEqual(code, 0)
        self.assertEqual(result["pressure"][0]["signal"], "swap")
        self.assertEqual(result["pressure"][0]["value"], 15 * GIB)
        self.assertEqual(result["pressure"][0]["baseline"], 10 * GIB)

    def test_steady_high_swap_does_not_wake_it_at_all(self) -> None:
        code, result = self.run_wait([_reading(swapUsedBytes=63 * GIB)])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["pressure"], [])

    def test_steady_high_swap_does_not_wake_it_again_and_again(self) -> None:
        high = _reading(swapUsedBytes=20 * GIB)
        _, woken = self.run_wait([_reading(swapUsedBytes=10 * GIB), high])
        for _ in range(3):
            code, woken = self.restart([high], woken)
            self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
            self.assertEqual(woken["pressure"], [])

    def test_slow_swap_growth_across_many_waits_still_wakes_it(self) -> None:
        code, woken = self.run_wait([_reading(swapUsedBytes=10 * GIB)])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        for used in (11, 12, 13):
            code, woken = self.restart([_reading(swapUsedBytes=used * GIB)], woken)
            self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        code, woken = self.restart([_reading(swapUsedBytes=15 * GIB)], woken)
        self.assertEqual(code, 0)
        self.assertEqual(woken["pressure"][0]["signal"], "swap")

    def test_swap_that_falls_and_grows_back_wakes_it_again(self) -> None:
        _, woken = self.run_wait([_reading(swapUsedBytes=10 * GIB), _reading(swapUsedBytes=20 * GIB)])
        code, woken = self.restart([_reading(swapUsedBytes=20 * GIB), _reading(swapUsedBytes=5 * GIB),
                                    _reading(swapUsedBytes=20 * GIB)], woken)
        self.assertEqual(code, 0)
        self.assertEqual(woken["pressure"][0]["signal"], "swap")

    def test_a_held_condition_is_seen_on_restart_and_wakes_again_after_clearing(self) -> None:
        for signal, high, low in (("load", {"load5": 40.0}, {"load5": 1.0}),
                                  ("disk", {"diskFreeBytes": 1 * GIB}, {"diskFreeBytes": 500 * GIB})):
            with self.subTest(signal=signal):
                _, woken = self.run_wait([_reading(**high)])
                self.assertEqual(woken["pressure"][0]["signal"], signal)
                code, held = self.restart([_reading(**high)], woken)
                self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a held condition woke it again")
                code, returned = self.restart([_reading(**high), _reading(**low), _reading(**high)], held)
                self.assertEqual(code, 0, "a condition that cleared and returned did not wake it")
                self.assertEqual(returned["pressure"][0]["signal"], signal)

    def test_a_held_signal_that_worsens_stays_quiet_until_it_clears(self) -> None:
        for signal, first, worse in (
            ("load", {"load5": 40.0}, {"load5": 400.0}),
            ("disk", {"diskFreeBytes": 18 * GIB}, {"diskFreeBytes": 0}),
        ):
            with self.subTest(signal=signal):
                _, woken = self.run_wait([_reading(**first)])
                held = woken
                for _ in range(3):
                    code, held = self.restart([_reading(**worse)], held)
                    self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a seen condition woke it before clearing")
                self.assertEqual(held["machine"], {**_reading(**worse), **_ledger_fields()})

    def test_a_value_hovering_at_its_limit_wakes_it_once(self) -> None:
        for high, near in (({"load5": 33.0}, {"load5": 31.0}), ({"diskFreeBytes": 19 * GIB}, {"diskFreeBytes": 21 * GIB})):
            with self.subTest(high=high):
                _, woken = self.run_wait([_reading(**high)])
                code, _ = self.restart([_reading(**near), _reading(**high), _reading(**near), _reading(**high)], woken)
                self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)

    def test_a_restart_keeps_an_overridden_threshold(self) -> None:
        reading = _reading(diskFreeBytes=15 * GIB)
        code, expired = self.run_wait([reading], min_free_bytes=5 * GIB)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        code, _ = self.restart([reading], expired)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "the restart went back to the default limit")
        code, result = self.restart([_reading(diskFreeBytes=4 * GIB)], expired)
        self.assertEqual(code, 0)
        self.assertEqual(result["pressure"][0]["limit"], 5 * GIB)

    def test_a_new_signal_wakes_it_while_another_is_seen(self) -> None:
        _, woken = self.run_wait([_reading(load5=40.0)])
        code, result = self.restart([_reading(load5=40.0, diskFreeBytes=1 * GIB)], woken)
        self.assertEqual(code, 0)
        self.assertEqual([item["signal"] for item in result["pressure"]], ["disk"])

    def test_a_lead_can_override_the_thresholds(self) -> None:
        reading = _reading(load5=5.0, diskFreeBytes=50 * GIB, swapUsedBytes=1 * GIB)
        self.assertEqual(self.run_wait([reading])[0], state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(self.run_wait([reading], load_multiple=0.25)[1]["pressure"][0]["signal"], "load")
        self.assertEqual(self.run_wait([reading], min_free_bytes=100 * GIB)[1]["pressure"][0]["signal"], "disk")
        code, result = self.run_wait([reading, _reading(load5=5.0, diskFreeBytes=50 * GIB, swapUsedBytes=2 * GIB)],
                                     swap_growth_bytes=GIB // 2)
        self.assertEqual(code, 0)
        self.assertEqual(result["pressure"][0]["signal"], "swap")

    def test_a_seen_load_held_high_across_journal_entries_wakes_only_on_their_kinds(self) -> None:
        """With --seen-pressure=load and load staying high, each new entry wakes the wait as an event of its kind,
        never as load, and its restart keeps load seen; nothing new keeps it asleep until it expires."""
        high = _reading(load5=40.0)
        _, woken = self.run_wait([high])
        self.assertEqual((woken["woke"], [p["signal"] for p in woken["pressure"]]), ("pressure", ["load"]))
        for kind in ("candidate.handed", "candidate.merged"):
            with self.subTest(kind=kind):
                identifier = self.record.journal(kind)
                code, woken = self.restart([high], woken)
                self.assertEqual((code, woken["woke"], woken["pressure"]), (0, "event", []))
                self.assertEqual([(e["id"], e["kind"]) for e in woken["events"]], [(identifier, kind)])
                self.assertIn("--seen-pressure=load", woken["restart"])
        code, woken = self.restart([high], woken)
        self.assertEqual((code, woken["woke"], woken["pressure"]), (state_tool.WAIT_EXPIRED_EXIT, "expired", []))
        # An entry of a kind that wakes nobody wakes nothing, load included.
        self.record.journal("decision.recorded")
        code, woken = self.restart([high], woken)
        self.assertEqual((code, woken["woke"], woken["pressure"]), (state_tool.WAIT_EXPIRED_EXIT, "expired", []))

    def test_a_seen_load_that_clears_and_returns_wakes_once_as_load(self) -> None:
        high, low = _reading(load5=40.0), _reading(load5=1.0)
        _, woken = self.run_wait([high])
        self.record.journal("candidate.handed")
        code, woken = self.restart([high], woken)
        self.assertEqual((code, woken["woke"], woken["pressure"]), (0, "event", []))
        code, woken = self.restart([high, low, high], woken)
        self.assertEqual((code, woken["woke"], [p["signal"] for p in woken["pressure"]]), (0, "pressure", ["load"]))
        code, woken = self.restart([high], woken)
        self.assertEqual((code, woken["woke"]), (state_tool.WAIT_EXPIRED_EXIT, "expired"))

    def test_an_event_and_pressure_are_both_named(self) -> None:
        identifier = self.record.journal("candidate.merged")
        code, result = self.run_wait([_reading(load5=40.0)], after=identifier - 1)
        self.assertEqual(code, 0)
        self.assertEqual(result["woke"], "event")
        self.assertEqual(result["pressure"][0]["signal"], "load")

    def test_an_unreadable_value_is_reported_and_not_treated_as_healthy(self) -> None:
        reading = _reading(load5=None, cores=None, swapUsedBytes=None, diskFreeBytes=None)
        code, result = self.run_wait([reading])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["unavailable"], ["disk", "load", "swap"])
        self.assertEqual(result["machine"]["swapUsedBytes"], None)

    def test_a_value_that_becomes_readable_starts_its_swap_baseline_then(self) -> None:
        code, result = self.run_wait([_reading(swapUsedBytes=None), _reading(swapUsedBytes=30 * GIB),
                                      _reading(swapUsedBytes=31 * GIB)])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["pressure"], [])


def _load_machine():
    path = ROOT / "skills/orchestrate-work/scripts/machine.py"
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("machine_for_wait", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path.parent))


machine = _load_machine()
ENQUEUED = 1_800_000_000.0


class ClaimWaitTests(MachineCase):
    """Scenarios 15a, 15b and the wait's half of 16c: the ledger in every wake, and a wake for a long wait on one of
    this delivery's own claims, once per waiting stretch."""

    def claim(self, slots: int, label: str, *, delivery: str | None, repository: str | None = None) -> object:
        """A live claim in this test's ledger, enqueued at ENQUEUED, held by this process until the test ends."""
        claim = machine.Ledger(self.machine, clock=lambda: ENQUEUED).request(
            "run", label, label=label, slots=slots, delivery=delivery, repository=repository)
        self.addCleanup(claim.release)
        return claim

    def wait_at(self, wall: float, **options) -> tuple[int, dict]:
        return self.run_wait([_reading()], wall=lambda: wall, **options)

    def test_every_wake_carries_the_ledger(self) -> None:
        holder = self.claim(4, "suite", delivery="Another delivery")
        waiter = self.claim(1, "probe", delivery="Another delivery")
        code, result = self.wait_at(ENQUEUED + 10)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        ledger = result["machine"]
        self.assertEqual({key: ledger[key] for key in ("cores", "load5", "diskFreeBytes", "swapUsedBytes")}, _reading())
        self.assertEqual((ledger["capacity"], ledger["used"]), (CAPACITY, 4))
        self.assertEqual([claim["id"] for claim in ledger["running"]], [holder.id])
        self.assertEqual([claim["id"] for claim in ledger["waiting"]], [waiter.id])
        self.assertEqual(ledger["overrides"], [])
        self.assertEqual(result["claimWaits"], [])

    def test_a_long_wait_on_this_deliverys_claim_wakes_it_once_and_a_restart_stays_quiet(self) -> None:
        self.claim(4, "suite", delivery="Another delivery")
        own = self.claim(1, "lead-suite", delivery="Fixture")
        code, early = self.wait_at(ENQUEUED + 899, claim_wait_seconds=900)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a wait shorter than the limit woke it")
        code, result = self.wait_at(ENQUEUED + 901, claim_wait_seconds=900)
        self.assertEqual(code, 0)
        self.assertEqual(result["woke"], "claim")
        [said] = result["claimWaits"]
        self.assertEqual((said["id"], said["label"], said["delivery"], said["slots"], said["waitedSeconds"]),
                         (own.id, "lead-suite", "Fixture", 1, 901.0))
        self.assertIn(f"--seen-claim={own.id}", result["restart"])
        self.assertEqual([claim["id"] for claim in result["machine"]["waiting"]], [own.id])
        # Nothing is admitted on the lead's behalf.
        self.assertEqual(machine.Ledger(self.machine).reading()["waiting"][0]["state"], "waiting")
        code, quiet = self.restart([_reading()], result, wall=lambda: ENQUEUED + 2000)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a restart carrying the token woke on the same wait")
        self.assertEqual(quiet["claimWaits"], [])
        self.assertIn(f"--seen-claim={own.id}", quiet["restart"])

    def test_a_claim_naming_this_repository_or_another_of_the_deliverys_names_wakes_it(self) -> None:
        # The merge queue names the repository by its git common directory, as the record's own identity reads it.
        self.claim(4, "suite", delivery="Another delivery")
        with mock.patch.object(state_tool._machine_module(), "repository_identity", return_value="/work/app/.git"):
            own = self.claim(1, "queue turn", delivery="Fixture", repository="/work/app/.git")
            code, result = self.wait_at(ENQUEUED + 901, claim_wait_seconds=900)
        self.assertEqual((code, result["woke"]), (0, "claim"))
        self.assertEqual([said["id"] for said in result["claimWaits"]], [own.id])
        own.release()
        # The record's tracker parent and its state folder's name name it too.
        version = self.record.tool("show")["state"]["version"]
        self.record.tool("patch", "--writer", "lead", "--version", str(version),
                         "--patch", json.dumps({"meta": {"trackerParent": "EPIC-1"}}))
        for name in ("EPIC-1", self.record.directory.name):
            with self.subTest(name=name):
                named = self.claim(1, f"named {name}", delivery=name)
                code, result = self.wait_at(ENQUEUED + 901, claim_wait_seconds=900)
                self.assertEqual((code, result["woke"]), (0, "claim"))
                self.assertEqual([said["id"] for said in result["claimWaits"]], [named.id])
                named.release()

    def test_a_long_wait_behind_another_deliverys_exclusive_claim_says_what_blocks_it(self) -> None:
        self.claim(4, "V26-4070-suite", delivery="Another delivery")
        head = machine.Ledger(self.machine, clock=lambda: ENQUEUED - 1).request(
            "run", "full-suite", label="full-suite", slots=1, exclusive=True, delivery="Another delivery")
        self.addCleanup(head.release)
        self.claim(1, "lens", delivery="Fixture")
        code, result = self.wait_at(ENQUEUED + 901, claim_wait_seconds=900)
        self.assertEqual((code, result["woke"]), (0, "claim"))
        [said] = result["claimWaits"]
        words = "waits behind exclusive full-suite (delivery Another delivery), which waits on V26-4070-suite"
        self.assertEqual(said["blockedBy"], words)
        self.assertIn(f"- claim lens has waited 901.0 seconds; it {words}", flow.wake_words({"wake": 1, **result}))

    def test_a_claim_at_exactly_the_limit_stays_quiet_and_a_restart_keeps_its_limit(self) -> None:
        self.claim(4, "suite", delivery="Another delivery")
        self.claim(1, "lead-suite", delivery="Fixture")
        code, result = self.wait_at(ENQUEUED + 900, claim_wait_seconds=900)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a claim at exactly the limit woke it")
        code, short = self.wait_at(ENQUEUED + 61, claim_wait_seconds=60)
        self.assertEqual(short["woke"], "claim")
        arguments = short["restart"]
        self.assertEqual(arguments[arguments.index("--claim-wait-seconds") + 1], "60")
        self.assertEqual(state_tool.wait_arguments(arguments).claim_wait_seconds, 60.0)

    def test_the_command_reads_its_limit_and_a_restart_carrying_the_token_stays_quiet(self) -> None:
        # Through the real command: a claim two minutes old passes a 60-second limit and not the default.
        holder = machine.Ledger(self.machine, clock=lambda: time.time() - 120).request(
            "run", "suite", label="suite", slots=4, delivery="Another delivery")
        self.addCleanup(holder.release)
        own = machine.Ledger(self.machine, clock=lambda: time.time() - 120).request(
            "run", "lead-suite", label="lead-suite", slots=1, delivery="Fixture")
        self.addCleanup(own.release)
        self.assertFalse(own.admitted)
        code, quiet = self.record.wait()
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "the default limit woke on a two-minute wait")
        code, result = self.record.wait("--claim-wait-seconds", "60")
        self.assertEqual((code, result["woke"]), (0, "claim"))
        self.assertEqual([said["id"] for said in result["claimWaits"]], [own.id])
        code, again = self.record.wait(*result["restart"])
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT, "a restart carrying the token woke on the same wait")
        self.assertEqual(again["claimWaits"], [])
        for bad in ("-1", "inf", "nan"):
            with self.subTest(limit=bad):
                done = subprocess.run([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait",
                                       f"--claim-wait-seconds={bad}", "--timeout", "0"],
                                      capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(json.loads(done.stdout)["code"], "wait_invalid")

    def test_the_default_limit_is_fifteen_minutes(self) -> None:
        self.claim(4, "suite", delivery="Another delivery")
        self.claim(1, "lead-suite", delivery="Fixture")
        self.assertEqual(self.wait_at(ENQUEUED + 899)[0], state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(self.wait_at(ENQUEUED + 901)[1]["woke"], "claim")
        self.assertIn("--claim-wait-seconds", self.wait_at(ENQUEUED + 10)[1]["restart"])

    def test_another_deliverys_long_wait_does_not_wake_it(self) -> None:
        self.claim(4, "suite", delivery="Fixture")
        self.claim(1, "probe", delivery="Another delivery")
        self.claim(1, "elsewhere", delivery="Fixture", repository="/elsewhere/.git")
        code, result = self.wait_at(ENQUEUED + 5000, claim_wait_seconds=900)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(result["claimWaits"], [])
        self.assertEqual(len(result["machine"]["waiting"]), 2)

    def test_an_unusable_ledger_is_carried_as_unavailable_and_wakes_nothing(self) -> None:
        unusable = Path(self.enterContext(tempfile.TemporaryDirectory())) / "a-file"
        unusable.write_text("not a directory", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AGENT_SKILLS_MACHINE_DIR": str(unusable)}):
            code, result = self.wait_at(ENQUEUED + 5000)
        self.assertEqual(code, state_tool.WAIT_EXPIRED_EXIT)
        self.assertEqual(set(result["machine"]) - set(_reading()), {"unavailable"})
        self.assertIn("a-file", result["machine"]["unavailable"])
        self.assertEqual(result["claimWaits"], [])


class RealMachineTests(RecordCase):
    def test_a_real_disk_signal_ends_a_real_wait(self) -> None:
        process = subprocess.run(
            [sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", "--poll", "0.05",
             "--timeout", "5", "--load-multiple", "1000000", "--swap-growth-bytes", str(2**60),
             "--min-free-bytes", str(2**62)],
            capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["pressure"][0]["signal"], "disk")
        self.assertIsInstance(result["pressure"][0]["value"], int)

    def test_the_real_reading_has_every_value_or_says_none(self) -> None:
        reading = state_tool.machine_reading(self.record.directory)
        self.assertEqual(set(reading), {"cores", "load5", "diskFreeBytes", "swapUsedBytes"})
        self.assertIsInstance(reading["diskFreeBytes"], int)

    def test_an_unreadable_value_is_said_on_stderr_when_it_starts(self) -> None:
        process = self.record.start_wait(timeout="0.2")
        _, stderr = process.communicate(timeout=30)
        reading = state_tool.machine_reading(self.record.directory)
        for name, key in (("load", "load5"), ("swap", "swapUsedBytes")):
            if reading[key] is None:
                self.assertIn(name, stderr)
            else:
                self.assertNotIn(f"{name} unavailable", stderr)

    def test_swap_readings_parse_or_say_none(self) -> None:
        self.assertEqual(state_tool._swap_from_meminfo("SwapTotal:  2048 kB\nSwapFree:  1024 kB\n"), 1024 * 1024)
        self.assertEqual(state_tool._swap_from_meminfo("SwapTotal:  0 kB\nSwapFree:  0 kB\n"), 0)
        self.assertIsNone(state_tool._swap_from_meminfo("MemTotal:  2048 kB\n"))
        self.assertEqual(
            state_tool._swap_from_swapusage("total = 64512.00M  used = 2048.50M  free = 100.00M  (encrypted)"),
            int(2048.5 * 2**20),
        )
        self.assertEqual(state_tool._swap_from_swapusage("total = 4.00G  used = 1.00G  free = 3.00G"), GIB)
        self.assertIsNone(state_tool._swap_from_swapusage("sysctl: unknown oid"))


RUN_DELIVERY = ROOT / "skills/run-delivery/scripts/run_delivery.py"
RUN_DELIVERY_SKILL = ROOT / "skills/run-delivery/SKILL.md"
ADOPTING = ROOT / "skills/run-delivery/references/adopting.md"
LEASE_FIELDS = {"pid", "startedAt", "updatedAt", "after", "checkout", "follow", "pidStarted", "parent", "session",
                "host"}


def _load_run_delivery():
    spec = importlib.util.spec_from_file_location("run_delivery_for_the_lease", RUN_DELIVERY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


flow = _load_run_delivery()


def _dead_pid() -> int:
    """A pid that was a process of this case's and has ended."""
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    return done.pid


class FakeWait:
    """A wait that times out `ticks` times, calling `on_tick` each time, then ends with `code` after `on_end` (or raises
    `raises`)."""

    def __init__(self, ticks: int, code: int = 0, on_tick=None, raises: BaseException | None = None,
                 on_end=None) -> None:
        self.ticks, self.code, self.on_tick, self.raises, self.on_end = ticks, code, on_tick, raises, on_end
        self.ended = False
        self.terminated = False

    def wait(self, timeout: float | None = None) -> int:
        if self.terminated:
            self.ended = True
            return -15
        if self.ticks > 0:
            self.ticks -= 1
            if self.on_tick:
                self.on_tick()
            raise subprocess.TimeoutExpired("wait", timeout)
        if self.raises is not None:
            raise self.raises
        if self.on_end:
            self.on_end()
        self.ended = True
        return self.code

    def poll(self) -> int | None:
        return self.code if self.ended else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.terminated = True


class LeaseTests(unittest.TestCase):
    """The lead's listener: the lease `lead-wait` keeps, and the one function every reader goes through."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name) / "state"
        self.state.mkdir()
        self.at = float(int(time.time()))  # whole seconds: a stamp reads back exactly, so the boundary is exact

    def lease(self, **fields) -> dict:
        lease = {"pid": os.getpid(), "startedAt": flow.utc_stamp(self.at - 300), "updatedAt": flow.utc_stamp(self.at),
                 "after": 4, "checkout": "/checkout", **fields}
        (self.state / "lead-wait.json").write_text(json.dumps(lease))
        return lease

    def test_the_lease_is_the_named_file_and_its_limits_are_the_decided_ones(self) -> None:
        self.assertEqual(flow.LEAD_WAIT_LEASE, "lead-wait.json")
        self.assertEqual((flow.LEAD_WAIT_REFRESH_SECONDS, flow.LEAD_WAIT_LIVE_SECONDS), (60, 180))

    def test_no_lease_is_no_listener(self) -> None:
        self.assertIsNone(flow.lead_listener(self.state, self.at))

    def test_a_lease_179_seconds_old_with_a_live_pid_is_live(self) -> None:
        lease = self.lease(updatedAt=flow.utc_stamp(self.at - 179))
        self.assertEqual(flow.lead_listener(self.state, self.at), lease)

    def test_a_lease_180_seconds_old_is_absent_though_its_pid_lives(self) -> None:
        self.lease(updatedAt=flow.utc_stamp(self.at - 180))
        self.assertIsNone(flow.lead_listener(self.state, self.at))

    def test_a_lease_whose_pid_has_died_is_absent_though_it_is_fresh(self) -> None:
        self.lease(pid=_dead_pid())
        self.assertIsNone(flow.lead_listener(self.state, self.at))

    def test_a_stamp_without_its_fraction_reads_the_same(self) -> None:
        moment = int(self.at) - 100
        self.lease(updatedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(moment)))
        self.assertIsNotNone(flow.lead_listener(self.state, moment + 179.5))
        self.assertIsNone(flow.lead_listener(self.state, moment + 180))

    def test_a_stamp_up_to_one_refresh_ahead_is_live_and_past_it_absent(self) -> None:
        # A reader whose clock runs behind the writer's still sees a listener, up to one refresh.
        self.lease(updatedAt=flow.utc_stamp(self.at + 60))
        self.assertIsNotNone(flow.lead_listener(self.state, self.at))
        self.lease(updatedAt=flow.utc_stamp(self.at + 61))
        self.assertIsNone(flow.lead_listener(self.state, self.at))

    def test_a_malformed_lease_is_absent(self) -> None:
        cases = {"not json": "{", "a list": "[]", "no pid": json.dumps({"updatedAt": flow.utc_stamp(self.at)})}
        for name, text in cases.items():
            with self.subTest(name):
                (self.state / "lead-wait.json").write_text(text)
                self.assertIsNone(flow.lead_listener(self.state, self.at))
        for name, fields in {"a boolean pid": {"pid": True}, "pid 1": {"pid": 1}, "a text pid": {"pid": str(os.getpid())},
                             "no stamp": {"updatedAt": None}, "a bad stamp": {"updatedAt": "soon"},
                             "a stamp past a refresh ahead": {"updatedAt": flow.utc_stamp(self.at + 61)}}.items():
            with self.subTest(name):
                self.lease(**fields)
                self.assertIsNone(flow.lead_listener(self.state, self.at))

    def parent(self, **fields) -> dict:
        """The test runner's parent as a lease's `parent`: a live process, by its pid and start time."""
        return {"pid": os.getppid(), "started": flow.process_started(os.getppid()), **fields}

    def test_a_lease_whose_starting_process_lives_listens_for_its_own_session_and_one_it_cant_tell_doesnt(self) -> None:
        lease = self.lease(parent=self.parent(), session="session-1", pidStarted=flow.process_started(os.getpid()))
        self.assertEqual(flow.lead_listener(self.state, self.at), lease)
        self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (lease, None))
        # Another known session's lease is no listener for this one, though it still listens for its own.
        self.assertEqual(flow.lease_reach(self.state, "session-2", self.at), (lease, "session"))
        self.assertEqual(flow.lead_listener(self.state, self.at), lease)
        # With either id unknown it is judged by its pid and its starter alone.
        for session in (None, ""):
            with self.subTest(session=session):
                self.assertEqual(flow.lease_reach(self.state, session, self.at), (lease, None))
        for theirs in (None, ""):
            with self.subTest(theirs=theirs):
                lease = self.lease(parent=self.parent(), session=theirs)
                self.assertEqual(flow.lease_reach(self.state, "session-2", self.at), (lease, None))

    def test_a_lease_whose_starting_process_is_gone_is_no_listener_for_anyone(self) -> None:
        dead = _dead_pid()
        for name, parent in {"its pid ended": {"pid": dead, "started": "Thu Jan  1 00:00:00 1970"},
                             "its pid ended, no start time recorded": {"pid": dead, "started": None},
                             "its pid names a process started at another time": self.parent(started="Thu Jan  1 00:00:00 1970"),
                             "re-parented to pid 1 before it read it": {"pid": 1, "started": "x"}}.items():
            with self.subTest(name):
                lease = self.lease(parent=parent, session="session-1")
                self.assertIsNone(flow.lead_listener(self.state, self.at))
                self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (lease, "detached"))
                self.assertEqual(flow.lease_reach(self.state, None, self.at), (lease, "detached"))

    def test_a_lease_started_by_a_pid_1_that_isnt_an_init_is_judged_by_pid_1s_start_time(self) -> None:
        # Where pid 1 is the real starter, a container's entrypoint, the lease says so, and pid 1 is judged as any
        # starter is, by its start time. A lease that doesn't say so was re-parented to pid 1: detached, as before.
        started = flow.process_started(1)
        self.assertIsNotNone(started)
        lease = self.lease(parent={"pid": 1, "started": started, "starter": True}, session="session-1")
        self.assertEqual(flow.lead_listener(self.state, self.at), lease)
        self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (lease, None))
        for name, parent in {"pid 1 now started at another time": {"pid": 1, "started": "Thu Jan  1 00:00:00 1970",
                                                                   "starter": True},
                             "no starter mark": {"pid": 1, "started": started},
                             "a starter mark that isn't true": {"pid": 1, "started": started, "starter": "yes"}}.items():
            with self.subTest(name):
                lease = self.lease(parent=parent, session="session-1")
                self.assertIsNone(flow.lead_listener(self.state, self.at))
                self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (lease, "detached"))

    def test_a_lease_held_for_a_starter_at_pid_1_says_so_and_one_re_parented_there_doesnt(self) -> None:
        seen: list[dict] = []
        read = lambda: seen.append(json.loads((self.state / "lead-wait.json").read_text()))
        with mock.patch.object(flow.os, "getppid", lambda: 1):
            flow.hold_lease(self.state, FakeWait(ticks=1, on_tick=read), after=7, checkout=Path("/lead"), every=0.01,
                            starter=True)
            flow.hold_lease(self.state, FakeWait(ticks=1, on_tick=read), after=7, checkout=Path("/lead"), every=0.01)
        self.assertEqual([set(lease) for lease in seen], [LEASE_FIELDS] * 2)
        self.assertEqual(seen[0]["parent"], {"pid": 1, "started": flow.process_started(1), "starter": True})
        self.assertEqual(seen[1]["parent"], {"pid": 1, "started": flow.process_started(1)})

    def test_a_lease_without_the_new_fields_is_read_as_before(self) -> None:
        lease = self.lease()
        self.assertEqual(flow.lead_listener(self.state, self.at), lease)
        self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (lease, None))
        for parent in (None, "x", {"pid": True}, {"started": "x"}, {"pid": os.getppid(), "started": None}):
            with self.subTest(parent=parent):
                lease = self.lease(parent=parent)
                self.assertEqual(flow.lead_listener(self.state, self.at), lease)
        self.lease(pid=_dead_pid(), parent=self.parent())
        self.assertEqual(flow.lease_reach(self.state, "session-1", self.at), (None, None))

    def test_the_lease_is_written_refreshed_through_a_temporary_file_and_removed_when_the_wait_ends(self) -> None:
        seen: list[dict] = []
        moments = iter(range(1000, 2000, 60))
        read = lambda: seen.append(json.loads((self.state / "lead-wait.json").read_text()))
        proc = FakeWait(ticks=3, code=3, on_tick=read)
        replaced: list[tuple[str, str]] = []
        real_replace = os.replace

        def replace(source, target):
            replaced.append((Path(source).name, Path(target).name))
            return real_replace(source, target)

        with mock.patch.object(flow.os, "replace", side_effect=replace):
            code = flow.hold_lease(self.state, proc, after=7, checkout=Path("/lead"), every=0.01,
                                   clock=lambda: float(next(moments)))
        self.assertEqual(code, 3)
        self.assertEqual(len(seen), 3)
        for lease in seen:
            self.assertEqual(set(lease), LEASE_FIELDS)
            self.assertEqual((lease["pid"], lease["after"], lease["checkout"]), (os.getpid(), 7, "/lead"))
            self.assertEqual(lease["startedAt"], flow.utc_stamp(1000))
        # Who listens: this process by its start time, the process that started it by its own, and the host's session.
        self.assertEqual(seen[0]["pidStarted"], flow.process_started(os.getpid()))
        self.assertEqual(seen[0]["parent"], {"pid": os.getppid(), "started": flow.process_started(os.getppid())})
        self.assertIsNotNone(seen[0]["pidStarted"])
        self.assertEqual([lease["updatedAt"] for lease in seen],
                         [flow.utc_stamp(1000), flow.utc_stamp(1060), flow.utc_stamp(1120)])
        # One write at the start and one per refresh, each a whole file moved onto the lease in one call.
        self.assertEqual(replaced, [(f".lead-wait.json.{os.getpid()}", "lead-wait.json")] * 4)
        self.assertFalse((self.state / "lead-wait.json").exists(), "the lease outlived its wait")
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["state.lock"])
        # The session comes from the host's variable, trimmed, and is null where the host exports none.
        for variable, session in ((" session-9 ", "session-9"), ("", None)):
            with self.subTest(variable=variable), mock.patch.dict(os.environ, {flow.SESSION_VARIABLE: variable}):
                proc = FakeWait(ticks=1, on_tick=read)
                flow.hold_lease(self.state, proc, after=7, checkout=Path("/lead"), every=0.01)
                self.assertEqual(seen[-1]["session"], session)

    def test_the_lease_holds_the_limits_its_wait_was_started_with_and_the_next_wait_s_after_a_restart(self) -> None:
        read = lambda words: flow.wait_limits_of(state_tool.wait_arguments(words))
        self.assertEqual(read(["--load-multiple", "3", "--swap-growth-bytes", "5", "--swap-baseline", "7"]),
                         {"loadMultiple": 3.0, "swapGrowthBytes": 5, "swapBaselineBytes": 7})
        # With swap unread there is no baseline to name, and the two limits it was given stand.
        self.assertEqual(read([]), {"loadMultiple": state_tool.WAIT_LOAD_MULTIPLE,
                                    "swapGrowthBytes": state_tool.WAIT_SWAP_GROWTH_BYTES})
        seen: list[dict] = []
        proc = FakeWait(ticks=2)
        proc.limits = {"loadMultiple": 2.0, "swapGrowthBytes": 5, "swapBaselineBytes": 7}

        def tick() -> None:
            seen.append(json.loads((self.state / "lead-wait.json").read_text()))
            proc.limits = {**proc.limits, "swapBaselineBytes": 9}
        proc.on_tick = tick
        flow.hold_lease(self.state, proc, after=7, checkout=Path("/lead"), every=0.01)
        self.assertEqual([lease["limits"]["swapBaselineBytes"] for lease in seen], [7, 9])
        self.assertEqual(set(seen[0]), LEASE_FIELDS | {"limits"})

    def test_a_refresh_keeps_a_long_wait_live_past_the_live_limit(self) -> None:
        live: list[bool] = []
        clock = iter(range(0, 10_000, 60))
        state = self.state
        moments: list[float] = []

        def now() -> float:
            moments.append(float(next(clock)))
            return moments[-1]

        proc = FakeWait(ticks=5, on_tick=lambda: live.append(
            flow.lead_listener(state, moments[-1] + 59) is not None))
        flow.hold_lease(state, proc, after=0, checkout=Path("/lead"), every=0.01, clock=now)
        self.assertEqual(live, [True] * 5)
        self.assertGreater(moments[-1], flow.LEAD_WAIT_LIVE_SECONDS)

    def test_a_stopped_lead_wait_stops_its_wait_and_removes_the_lease(self) -> None:
        proc = FakeWait(ticks=1, raises=SystemExit(143))
        with self.assertRaises(SystemExit):
            flow.hold_lease(self.state, proc, after=0, checkout=Path("/lead"), every=0.01)
        self.assertTrue(proc.terminated, "the wait outlived the lead-wait that started it")
        self.assertFalse((self.state / "lead-wait.json").exists())

    def test_a_later_lead_wait_s_lease_is_left_in_place(self) -> None:
        other = {"pid": os.getppid(), "startedAt": "x", "updatedAt": flow.utc_stamp(self.at), "after": 9,
                 "checkout": "/other"}
        # Another lead-wait took the lease after this one's last refresh: ending, this one leaves it.
        proc = FakeWait(ticks=1, on_end=lambda: (self.state / "lead-wait.json").write_text(json.dumps(other)))
        flow.hold_lease(self.state, proc, after=0, checkout=Path("/lead"), every=0.01)
        self.assertEqual(json.loads((self.state / "lead-wait.json").read_text()), other)

    def test_what_needs_a_listener_is_a_lane_at_work_or_a_candidate_not_merged(self) -> None:
        lane = lambda name, state: {"id": name, "state": state}
        state = {"lanes": [lane("lane-1", "idle"), lane("lane-2", "done")], "queue": [{"subject": "A", "stage": "merged"}],
                 "planned": [{"subject": "B", "lane": "lane-1", "stage": "planned"}]}
        self.assertEqual(flow.listener_needed(state), [])
        for name in ("assigned", "working", "reviewing", "handed", "blocked"):
            with self.subTest(lane=name):
                self.assertEqual(flow.listener_needed({**state, "lanes": [lane("lane-1", name)]}), [f"lane-1 ({name})"])
                self.assertEqual(flow.listener_facts({**state, "lanes": [lane("lane-1", name)]})["lanes"], ["lane-1"])
        for stage in ("queued", "syncing", "synced", "checking", "checked", "merging", "stopped"):
            with self.subTest(stage=stage):
                self.assertEqual(flow.listener_needed({**state, "queue": [{"subject": "A", "stage": stage}]}),
                                 [f"A ({stage})"])

    def test_a_lane_seeded_assigned_whose_stories_are_all_closed_needs_no_listener(self) -> None:
        """lead-init seeds a lane assigned to its first story. Once every story of the lane is removed by a plan change,
        settled, or queued and merged, the lane will never act: nothing waits on the lead for it. A story still open
        keeps it, and a lane that started keeps it whatever its stories."""
        lane = lambda state: {"id": "lane-2", "state": state}
        planned = lambda stage: {"subject": "FX-3", "lane": "lane-2", "stage": stage}
        queued = lambda stage: {"subject": "FX-3", "lane": "lane-2", "stage": stage}
        rows = (
            # (lane state, planned, queue, removed, needs a listener for lane-2)
            ("assigned", [planned("planned")], [], set(), True),
            ("assigned", [planned("planned")], [], {"FX-3"}, False),
            ("assigned", [planned("settled")], [], set(), False),
            ("assigned", [], [queued("merged")], set(), False),
            ("assigned", [], [queued("queued")], {"FX-3"}, False),
            ("assigned", [planned("building")], [], set(), True),
            ("working", [planned("settled")], [], {"FX-3"}, True),
            ("blocked", [], [queued("merged")], set(), True),
        )
        for state_of, plan, queue, removed, needed in rows:
            with self.subTest(lane=state_of, planned=plan, queue=queue, removed=removed):
                state = {"lanes": [lane(state_of)], "planned": plan, "queue": queue}
                names = [name for name in flow.listener_needed(state, removed=removed) if name.startswith("lane-")]
                self.assertEqual(names, [f"lane-2 ({state_of})"] if needed else [])
                self.assertEqual(flow.listener_facts(state, removed=removed)["lanes"], ["lane-2"] if needed else [])
        # A removed story's candidate still in the queue needs the listener as a piece, though its lane is spent.
        state = {"lanes": [lane("assigned")], "planned": [], "queue": [queued("queued")]}
        self.assertEqual(flow.listener_needed(state, removed={"FX-3"}), ["FX-3 (queued)"])
        self.assertEqual(flow.listener_facts(state, removed={"FX-3"}), {"lanes": [], "pieces": ["FX-3"]})
        # Without the removed subjects a removed story is still open, as on a record no plan change touched.
        state = {"lanes": [lane("assigned")], "planned": [planned("planned")], "queue": []}
        self.assertEqual(flow.listener_needed(state), ["lane-2 (assigned)"])

    def test_a_held_stop_names_the_same_lanes_and_pieces_as_its_facts(self) -> None:
        lane = lambda name, state: {"id": name, "state": state}
        state = {"lanes": [lane("lane-1", "idle"), lane("lane-2", "done"), lane("lane-3", "working"), lane("lane-4", "handed")],
                 "queue": [{"subject": "A", "stage": "merged"}, {"subject": "B", "stage": "queued"}, {"subject": "C", "stage": "stopped"}]}
        self.assertEqual(flow.listener_facts(state), {"lanes": ["lane-3", "lane-4"], "pieces": ["B", "C"]})
        self.assertEqual(flow.listener_facts({"lanes": [lane("lane-1", "idle")], "queue": []}), {"lanes": [], "pieces": []})


    def test_an_unshared_record_listens_for_every_lane_and_piece_and_a_seat_for_its_own(self) -> None:
        lane = lambda name: {"id": name, "state": "working"}
        state = {"lanes": [lane("lane-1"), lane("lane-2")],
                 "queue": [{"subject": "A", "stage": "queued", "lane": "lane-2"}, {"subject": "B", "stage": "queued"},
                           {"subject": "C", "stage": "stopped", "lane": None, "assignedLane": "lane-1"}]}
        # Unshared, there are no roles: the record itself, every lane and piece.
        self.assertIs(flow.held_lanes_view(state, None), state)
        self.assertEqual(flow.listener_facts(flow.held_lanes_view(state, None)),
                         {"lanes": ["lane-1", "lane-2"], "pieces": ["A", "B", "C"]})
        # A seat holding lane 1 and not the queue hears lane 1 and the stopped piece assigned to it.
        seat = {"seat": "s-bbbbbbbbbbbb", "delivery": False, "queue": False, "lanes": {"lane-1"}}
        self.assertEqual(flow.listener_facts(flow.held_lanes_view(state, seat)), {"lanes": ["lane-1"], "pieces": ["C"]})
        self.assertEqual(flow.listener_facts(flow.held_lanes_view(state, {**seat, "queue": True})),
                         {"lanes": ["lane-1"], "pieces": ["B", "C"]})
        # A piece not stopped goes by the lane it is on, whatever lane it was once assigned.
        moved = {**state, "queue": [{"subject": "D", "stage": "queued", "lane": "lane-2", "assignedLane": "lane-1"}]}
        self.assertEqual(flow.listener_facts(flow.held_lanes_view(moved, seat))["pieces"], [])


class StandingTextTests(unittest.TestCase):
    def assert_phrases(self, path: Path, *phrases: str) -> None:
        text = " ".join(path.read_text(encoding="utf-8").split())
        for phrase in phrases:
            with self.subTest(path=path.name, phrase=phrase):
                self.assertIn(phrase, text)

    def test_the_rule_is_in_the_skill_and_the_guide(self) -> None:
        for path in (SKILL, GUIDE):
            self.assert_phrases(
                path,
                "A lead does not end its turn while a lane is working or a candidate is queued unless a `wait` is "
                "running in the background",
                "restarts the wait after each wake",
                "The host's notes are a convenience and never the lead's only wake",
                "Where nothing can run in the background, the lead tells the operator that it won't wake on its own",
            )

    def test_the_pressure_rule_is_in_the_skill_and_the_guide(self) -> None:
        for path in (SKILL, GUIDE):
            self.assert_phrases(
                path,
                "Whenever a wait names pressure, whatever else woke it",
                "finds what is loading the machine before taking more work",
                "reduces this delivery's own load first",
                "what it can't reduce to the operator",
                "It stops nothing it didn't start without the operator's word",
            )

    def test_both_lane_briefs_tell_a_lane_to_mark_itself_blocked(self) -> None:
        guide = GUIDE.read_text(encoding="utf-8")
        brief = " ".join(guide[guide.index("## Lane brief template"):guide.index("## Lead authority and escalation")].split())
        run_delivery = " ".join(RUN_DELIVERY_BRIEF.read_text(encoding="utf-8").split())
        for text in (brief, run_delivery):
            self.assertRegex(text, r'focus --text "<your one short question>" --state blocked --waiting-on lead')
            self.assertIn("so the lead's `wait` sees it and carries the question", text)
            self.assertIn('When the answer comes, set `focus --text "<what you are doing>" --state working --waiting-on ""` '
                          "before going on", text)

    def test_both_lane_briefs_cap_local_test_load(self) -> None:
        guide = GUIDE.read_text(encoding="utf-8")
        brief = " ".join(guide[guide.index("## Lane brief template"):guide.index("## Lead authority and escalation")].split())
        run_delivery = " ".join(RUN_DELIVERY_BRIEF.read_text(encoding="utf-8").split())
        for text in (brief, run_delivery):
            self.assertRegex(text, r"at most (?:`<[^>]*default 4[^>]*>`|4) local test workers")
            self.assertNotIn("one test run at a time", text)

    def test_a_failed_claim_returns_to_a_lane_that_can_be_told(self) -> None:
        self.assert_phrases(
            GUIDE,
            "One whose report fails returns to the lane on a host that can still message it, and otherwise at the "
            "lane's next resume",
        )

    @staticmethod
    def section(path: Path, heading: str) -> str:
        """One section's text, whitespace-normalized: from its heading to the next heading of its level or above."""
        text = path.read_text(encoding="utf-8")
        level = heading.split(" ")[0]
        start = text.index(heading + "\n")
        ends = [found.start() for found in re.finditer(rf"^#{{1,{len(level)}}} ", text[start + len(heading):], re.M)]
        return " ".join(text[start:start + len(heading) + (ends[0] if ends else len(text))].split())

    def test_the_guide_and_the_skill_say_where_a_wait_starts_what_a_pause_and_a_deaf_or_ended_listener_are(self) -> None:
        self.assert_phrases(
            GUIDE,
            "Without `--after` it starts where the lead last stopped listening: the last wait's `restart`, read from the "
            "default output while it fits the journal",
            "any argument the lead gives replaces the restart's of that name. With no restart that fits, it starts after "
            "the journal's last entry",
            "A `candidate.stopped` with `requeued` true, which the queue journals when it puts a candidate back to be "
            "checked again, is a pause: it needs nothing of the lead and wakes no wait",
            "\"Needs you\" has a `listenerDeaf` item, holding nothing, naming the entry, its kind and the listener's pid",
            "`{\"ok\": false, \"code\": \"listener_ended\", \"error\": <why>}`",
            "One whose close finished, or whose record is gone, ends saying nothing",
        )
        self.assert_phrases(
            RUN_DELIVERY_SKILL,
            "Without `--after` it starts where the last wait into the default output stopped",
            "A `candidate.stopped` that put its candidate back in the queue, `requeued` true, is a pause and wakes no wait",
            "is the supervisor's `listenerDeaf` item",
            "before it exits it logs a `listener_ended` wake saying why",
        )
        self.assert_phrases(ROOT / "skills/run-delivery/references/config.md", '"deafSeconds": 120')

    def test_the_guide_and_the_skills_say_what_ages_what_wakes_and_that_a_pause_doesnt(self) -> None:
        self.assert_phrases(
            GUIDE,
            "The supervisor marks a lead's item `overdue`, `{level, seconds, limit}`, once its `since` is older than "
            "`attention.leadSeconds`",
            "is a `laneQuiet` item, aging from when it turned quiet",
            "A token not seen wakes the wait once, `woke: \"attention\"`",
            "A stopped or stale list wakes nothing and clears nothing",
        )
        self.assert_phrases(
            GUIDE,
            "A run that advances is never quiet, however long it takes",
            "or than twice the usual time of the check in hand when that is longer",
            "it clears when the run advances or ends: the row moving doesn't clear it",
            "A run waiting for machine slots isn't quiet",
            "Another seat reports that lane neither advancing nor quiet while the lane's latest run has no end in the record",
            "The lease's `limits` says what the running wait measures the machine by: `loadMultiple`",
        )
        self.assert_phrases(SKILL, "A lane whose `gate` or `check` is running is judged by that run instead")
        self.assert_phrases(RUN_DELIVERY_SKILL, "a run that advances is never quiet, and one that stopped is named with the check")
        self.assert_phrases(SKILL, "A stall is a \"Needs you\" item that stood too long",
                            "a candidate put back in the queue is a pause and wakes nothing")
        self.assert_phrases(RUN_DELIVERY_SKILL, "wakes once for each such item at each level, as `attention`")
        self.assert_phrases(ROOT / "skills/run-delivery/references/config.md", '"leadSeconds": 1800',
                            '"operatorSeconds": 3600', '"laneQuietSeconds": 3600')

    def test_lead_wait_is_named_where_the_lead_reads_the_rule(self) -> None:
        wake = self.section(GUIDE, "### The lead's wake")
        for phrase in (
            "With run-delivery, the wait a lead starts is `lead-wait`, which wraps this `wait`",
            "run_delivery.py --delivery <key> lead-wait [<wait arguments>]",
            "keeps a lease in the record, `<state>/lead-wait.json`, holding its `pid`, `startedAt`, `updatedAt`, `after`, "
            "`checkout`, `follow`, `pidStarted`, `parent`, `session` and `host`, rewritten through a temporary file every 60 "
            "seconds and removed when it ends or is stopped",
            "A lease is live while its pid is alive and its `updatedAt` is under 180 seconds old",
            "A listener whose starting process is gone, its pid ended or naming a process that started at another time, has "
            "nobody to tell: either form ends itself at its next check, and until then its lease counts as no listener",
            "A lease another session started is no listener for this session's stop, when both ids are known.",
            "it stops the old listener by its pid only while that pid's start time still matches `pidStarted`, and otherwise "
            "takes the lease as stale without a signal",
            "Only `lead-wake` reads a wake: until it has, the wake is unread",
            "`lead-init`, `lead-assign`, `lead-accept` and `lead-run --resume` end, while a lane works or a candidate is "
            "queued, with the exact `lead-wait` to start in the background",
            "says which lanes the lead won't hear, in the table of wait sentences' words and with no command",
            "every lead command's status line says the lead isn't listening, with that command",
            "A running `lead-wait` clears both",
            "On a host whose own hooks this generation doesn't install, the printed command, the status line and "
            "\"Needs you\" are what keep the rule.",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, wake)
        rows = [" ".join(line.split()) for line in RUN_DELIVERY_SKILL.read_text(encoding="utf-8").splitlines()
                if line.startswith(("| Lead | `lead-wait`", "| Lead | `lead-wait "))]
        self.assertEqual(len(rows), 1, "run-delivery's SKILL.md has no Lead row for lead-wait")
        for phrase in (
            "The lead's wake: `delivery_state.py wait`, which it wraps",
            "A lead never ends its turn while a lane works or a candidate is queued unless `lead-wait` runs in the "
            "background",
            "end with the exact `lead-wait` to start",
            "say which lanes the lead won't hear, in the words of orchestrate-work's table of wait sentences, with no command",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rows[0])
        authority = self.section(SKILL, "## Lead authority")
        self.assertIn("The lead keeps its wake while a lane works or a candidate is queued: with run-delivery, "
                      "`run_delivery.py lead-wait` runs in the background", authority)
        self.assertIn("With run-delivery the wait is `run_delivery.py lead-wait`, which wraps it",
                      self.section(SKILL, "## Keeping the lead's wake"))
        notes = self.section(ADOPTING, "## 9. Host notes")
        self.assertIn("**The lead's wake on Codex.** Codex documents hooks of its own, but this generation installs none "
                      "there, so on Codex the `lead-wait` command each lead command prints, its status line and \"Needs "
                      "you\" are what keep the lead's wake.", notes)
        self.assertNotIn("Codex", wake)

    def test_the_guide_gives_the_command_and_its_exits(self) -> None:
        text = GUIDE.read_text(encoding="utf-8")
        self.assertIsNotNone(re.search(r"delivery_state\.py --dir <state[^>]*> wait", text))
        self.assertIn(f"exits {state_tool.WAIT_EXPIRED_EXIT}", text)
        self.assertIn("reads the record and the machine only", " ".join(text.split()))



def _result(woke: str, through: int, **fields) -> dict:
    """A wait's result document, as the state tool prints it, with a restart after `through`."""
    return {"ok": True, "woke": woke, "events": [], "blockedLanes": [], "pressure": [], "quietLanes": [], "claimWaits": [],
            "machine": {"cores": 4}, "unavailable": [], "through": through,
            "restart": ["--after", str(through), "--timeout", "1800.0", "--poll", "15.0"], **fields}


def _event(entry: int, kind: str = "blocker.recorded") -> dict:
    return {"id": entry, "kind": kind, "head": "Work was blocked", "line": f"entry {entry}", "data": {}, "lane": None,
            "subject": None}


class Inner:
    """One scripted inner wait: it times out `ticks` times, calling `on_tick`, then writes `result` to its output whole
    (none when `result` is None) and ends with `code`, or raises `raises` in place of ending."""

    def __init__(self, output: Path, code: int, result: dict | None, *, ticks: int = 0, on_tick=None,
                 raises: BaseException | None = None) -> None:
        self.output, self.code, self.result, self.ticks, self.on_tick, self.raises = output, code, result, ticks, on_tick, raises
        self.done = self.terminated = False

    def wait(self, timeout: float | None = None) -> int:
        if self.terminated:
            self.done = True
            return -15
        if self.ticks > 0:
            self.ticks -= 1
            if self.on_tick:
                self.on_tick()
            raise subprocess.TimeoutExpired("wait", timeout)
        if self.raises is not None:
            raise self.raises
        if self.result is not None:
            staging = self.output.with_name(self.output.name + ".part")
            staging.write_text(json.dumps(self.result))
            os.replace(staging, self.output)
        self.done = True
        return self.code

    def poll(self) -> int | None:
        return self.code if self.done else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.terminated = True


class FollowCase(unittest.TestCase):
    """The listener `lead-wait` holds a lease over, driven by scripted inner waits on an injected clock."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(mock.patch.dict(os.environ, host_env(), clear=True))
        self.folder = Path(temporary.name)
        self.state = self.folder / "state"
        self.state.mkdir()
        self.output = self.folder / "flow-log/FX-1.wait.json"
        self.output.parent.mkdir()
        self.log = self.folder / "flow-log/FX-1.wakes.jsonl"
        self.starts: list[list[str]] = []
        self.lines: list[str] = []
        self.leases: list[dict] = []

    def snapshot(self) -> None:
        self.leases.append(json.loads((self.state / "lead-wait.json").read_text()))

    def listen(self, steps: list[tuple], *, follow: bool = True, ended=lambda: False, why=lambda: None,
               clock=time.time) -> int:
        """Run the listener over `steps`, each (code, result) or (code, result, options for Inner), under hold_lease;
        each inner wait first times out once, snapshotting the lease. Returns the exit code, or the SystemExit's."""
        queue = list(steps)

        def start(words: list[str]) -> Inner:
            self.starts.append(list(words))
            code, result, *options = queue.pop(0)
            return Inner(self.output, code, result, **{"ticks": 1, "on_tick": self.snapshot, **(options[0] if options else {})})

        listener = flow.Listener(start, ["--after", "0"], output=self.output, log=self.log, follow=follow, after=0,
                                 ended=ended, why=why, say=lambda line, flush: self.lines.append(line))
        try:
            return flow.hold_lease(self.state, listener, after=0, checkout=Path("/lead"), follow=follow, every=0.01,
                                   clock=clock)
        except SystemExit as stopped:
            return stopped.code

    def wakes(self) -> list[dict]:
        return flow.read_wakes(self.log)

    def assert_no_lease(self) -> None:
        self.assertFalse((self.state / "lead-wait.json").exists(), "the lease outlived its listener")


STOP = (0, None, {"raises": SystemExit(143)})  # a signal while the wait runs: the tool turns SIGTERM into SystemExit


class FollowTests(FollowCase):
    def test_a_listener_that_ends_itself_says_why_in_one_wake_and_one_line_unless_its_close_finished(self) -> None:
        gone = "the process that started it, pid 77, is gone"
        for follow in (True, False):
            for why, said in ((lambda: gone, True), (lambda: None, False)):
                with self.subTest(follow=follow, said=said):
                    self.log.unlink(missing_ok=True)
                    self.lines.clear()
                    ended = iter([False] + [True] * 10)  # its first check finds it needed, its next one ended
                    code = self.listen([(3, _result("expired", 0), {"ticks": 3})], follow=follow,
                                       ended=lambda: next(ended), why=why)
                    self.assertEqual(code, 0)
                    wakes = self.wakes()
                    if not said:
                        self.assertEqual((wakes, self.lines), ([], []))
                        continue
                    self.assertEqual([(w["ok"], w["code"], w["error"]) for w in wakes], [(False, "listener_ended", gone)])
                    self.assertEqual([json.loads(line) for line in self.lines],
                                     [{"wake": 1, "woke": "error", "log": str(self.log)}] if follow else [])
        # A follower that ends after a wake, at the restart, says so too: the wake, then why it ended.
        self.log.unlink(missing_ok=True)
        self.lines.clear()
        self.listen([(0, _result("event", 1, events=[_event(1)]), {"ticks": 0})], ended=lambda: True, why=lambda: gone)
        self.assertEqual([wake.get("code", wake.get("woke")) for wake in self.wakes()], ["event", "listener_ended"])
        self.assertEqual(len(self.lines), 2)
        # A wait that fails as its starter goes, as a hang-up to the starter's group ends it, is no failed wait: the
        # listener says why it ended, once, or nothing when its close finished.
        for why, said in ((lambda: gone, True), (lambda: None, False)):
            with self.subTest(failed=True, said=said):
                self.log.unlink(missing_ok=True)
                self.lines.clear()
                self.assertEqual(self.listen([(1, None, {"ticks": 0})], ended=lambda: True, why=why), 0)
                self.assertEqual([(w["ok"], w["code"], w.get("error")) for w in self.wakes()],
                                 [(False, "listener_ended", gone)] if said else [])
                self.assertEqual(len(self.lines), 1 if said else 0)

    def test_three_events_are_three_wakes_and_three_lines_under_one_lease(self) -> None:
        results = [_result("event", n, events=[_event(n)]) for n in (1, 2, 3)]
        code = self.listen([(0, result) for result in results] + [STOP])
        self.assertEqual(code, 143)
        wakes = self.wakes()
        self.assertEqual([wake["wake"] for wake in wakes], [1, 2, 3])
        self.assertEqual([[event["id"] for event in wake["events"]] for wake in wakes], [[1], [2], [3]])
        self.assertEqual([json.loads(line) for line in self.lines],
                         [{"wake": n, "woke": "event", "log": str(self.log)} for n in (1, 2, 3)])
        self.assertEqual({lease["pid"] for lease in self.leases}, {os.getpid()})
        self.assertEqual({lease["startedAt"] for lease in self.leases}, {self.leases[0]["startedAt"]})
        self.assertTrue(all(lease["follow"] for lease in self.leases))
        self.assert_no_lease()

    def test_past_thirty_minutes_with_no_event_the_lease_stays_live_and_nothing_is_a_wake(self) -> None:
        clock = Clock()
        live: list[bool] = []

        def tick() -> None:  # each inner wait runs a minute before it expires with nothing to say
            clock.sleep(60)
            live.append(flow.lead_listener(self.state, clock.now + 59) is not None)

        expiry = (3, _result("expired", 0), {"on_tick": tick})
        self.listen([expiry] * 31 + [STOP], clock=clock)
        self.assertGreater(clock.now, 30 * 60)
        self.assertEqual(live, [True] * 31)
        self.assertEqual(len(self.starts), 32, "each expiry starts the next wait")
        self.assertEqual((self.wakes(), self.lines), ([], []))
        self.assertFalse(self.log.exists(), "a quiet expiry wrote a wake")

    def test_the_next_wait_starts_after_the_last_result_and_the_lease_moves_with_it(self) -> None:
        first = _result("event", 4, events=[_event(4)])
        self.listen([(0, first), (0, _result("event", 7, events=[_event(5), _event(7)])), STOP])
        self.assertEqual(self.starts[1], first["restart"])
        self.assertEqual(self.starts[1][:2], ["--after", "4"])
        # The lease is rewritten as each wait starts, before the next refresh.
        self.assertEqual([lease["after"] for lease in self.leases], [0, 4, 7])
        self.assertEqual([event["id"] for event in self.wakes()[1]["events"]], [5, 7])

    def test_each_wake_holds_the_whole_result_a_pressure_and_a_claim_wake_theirs(self) -> None:
        pressure = _result("pressure", 2, pressure=[{"signal": "load", "value": 40.0, "limit": 8.0, "cores": 4}])
        claim = _result("claim", 2, claimWaits=[{"id": "c1", "label": "suite", "waitedSeconds": 901.0}])
        event = _result("event", 3, events=[_event(3)], blockedLanes=[{"id": "lane-1", "focus": "q", "waitingOn": "lead"}])
        self.listen([(0, pressure), (0, claim), (0, event), STOP])
        self.assertEqual([{k: v for k, v in wake.items() if k not in ("wake", "at")} for wake in self.wakes()],
                         [pressure, claim, event])

    def test_a_pressure_wake_restarts_with_its_restart_whole_seen_marks_included(self) -> None:
        pressure = _result("pressure", 2, pressure=[{"signal": "load", "value": 40.0, "limit": 8.0, "cores": 4}])
        pressure["restart"] += ["--seen-pressure=load", "--swap-baseline", "123"]
        self.listen([(0, pressure), (3, _result("expired", 2)), STOP])
        self.assertEqual(self.starts[1], pressure["restart"])
        self.assertEqual([wake["woke"] for wake in self.wakes()], ["pressure"])

    def test_a_stopped_listener_stops_its_wait_and_logs_nothing_more(self) -> None:
        # The stop's cleanup waits on the listener again: the last wait's output still on disk is no fresh result.
        inner: list[Inner] = []
        steps = [(0, _result("event", 1, events=[_event(1)])), STOP]
        queue = list(steps)

        def start(words):
            code, result, *options = queue.pop(0)
            inner.append(Inner(self.output, code, result, **(options[0] if options else {})))
            return inner[-1]

        listener = flow.Listener(start, [], output=self.output, log=self.log, follow=True, after=0,
                                 say=lambda line, flush: self.lines.append(line))
        with self.assertRaises(SystemExit):
            flow.hold_lease(self.state, listener, after=0, checkout=Path("/lead"), follow=True, every=0.01)
        self.assertTrue(inner[-1].terminated, "the wait outlived the listener")
        self.assertEqual([wake["wake"] for wake in self.wakes()], [1])
        self.assertEqual(len(self.lines), 1)
        self.assert_no_lease()

    def test_the_close_finishing_ends_it_and_removes_the_lease(self) -> None:
        closed = [False]

        def close() -> None:
            closed[0] = True

        code = self.listen([(0, _result("event", 1, events=[_event(1)])), (3, None, {"ticks": 2, "on_tick": close})],
                           ended=lambda: closed[0])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.wakes()), 1)
        self.assert_no_lease()

    def test_a_failed_wait_is_one_wake_with_its_error_and_ends_it_with_that_code(self) -> None:
        failed = {"ok": False, "code": "journal_invalid", "error": "journal.jsonl line 3 is not JSON"}
        code = self.listen([(1, failed), (0, _result("event", 1))])
        self.assertEqual(code, 1)
        self.assertEqual(len(self.starts), 1, "a failed wait was started again")
        [wake] = self.wakes()
        self.assertEqual((wake["wake"], wake["ok"], wake["error"]), (1, False, failed["error"]))
        self.assertEqual(json.loads(self.lines[0])["woke"], "error")
        self.assert_no_lease()

    def test_a_wait_that_wrote_no_result_is_a_failure_not_the_last_result_again(self) -> None:
        self.output.write_text(json.dumps(_result("event", 1, events=[_event(1)])))
        code = self.listen([(0, None)])
        self.assertEqual(code, 0)
        [wake] = self.wakes()
        self.assertEqual((wake["ok"], wake["code"]), (False, "wait_unreadable"))

    def test_the_one_shot_form_keeps_its_code_and_logs_its_result_only_when_it_is_a_wake(self) -> None:
        self.assertEqual(self.listen([(3, _result("expired", 0))], follow=False), 3)
        self.assertFalse(self.log.exists(), "a quiet one-shot expiry wrote a wake")
        event = _result("event", 2, events=[_event(2)])
        self.assertEqual(self.listen([(0, event)], follow=False), 0)
        self.assertEqual([{k: v for k, v in wake.items() if k not in ("wake", "at")} for wake in self.wakes()], [event])
        quiet = _result("expired", 2, quietLanes=[{"id": "lane-1", "focus": "f", "state": "working"}])
        self.assertEqual(self.listen([(3, quiet)], follow=False), 3)
        self.assertEqual([wake["wake"] for wake in self.wakes()], [1, 2])
        self.assertEqual(self.lines, [], "the one-shot form printed a wake line")
        self.assertEqual([lease["follow"] for lease in self.leases], [False, False, False])

    def test_a_wake_log_line_a_crash_cut_short_is_left_out(self) -> None:
        self.log.write_text(json.dumps({"wake": 1, "woke": "event"}) + "\n" + '{"wake": 2, "wo')
        self.assertEqual(flow.read_wakes(self.log), [{"wake": 1, "woke": "event"}])
        self.assertEqual(flow.log_wake(self.log, {"woke": "event"}), 2)
        self.assertEqual([wake["wake"] for wake in flow.read_wakes(self.log)], [1, 2])


class FollowRecordTests(RecordCase):
    """The listener over the state tool's real wait, on the fixture record."""

    CALM = ("--load-multiple", "1000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2**60), "--poll", "0.05")

    def listen(self, passed: list[str], *, rounds: int, during=None, between=None) -> tuple[list[list[str]], list[str], Path]:
        folder = self.record.directory.parent
        output, log = folder / "wait.json", folder / "wakes.jsonl"
        starts: list[list[str]] = []
        lines: list[str] = []

        def start(words: list[str]):
            starts.append(list(words))
            if during and len(starts) == 1:
                threading.Timer(0.3, during).start()
            if between and len(starts) == 2:  # after the first wait returned, before the next one reads
                between()
            return subprocess.Popen([sys.executable, "-B", str(TOOL), "--dir", str(self.record.directory), "wait", *words],
                                    stdout=subprocess.DEVNULL)

        listener = flow.Listener(start, [*passed, *self.CALM, f"--output={output}"], output=output, log=log,
                                 follow=True, after=0, ended=lambda: len(starts) > rounds,
                                 say=lambda line, flush: lines.append(line))
        self.assertEqual(listener.wait(), 0)
        return starts, lines, log

    def test_a_stop_while_the_first_wait_reads_and_one_between_two_waits_each_wake_it(self) -> None:
        stops: list[int] = []
        stop = lambda: stops.append(self.record.journal("candidate.stopped"))
        starts, lines, log = self.listen(["--after", "0", "--timeout", "5"], rounds=2, during=stop, between=stop)
        self.assertEqual([[event["id"] for event in wake["events"]] for wake in flow.read_wakes(log)],
                         [[stops[0]], [stops[1]]])
        self.assertEqual(len(lines), 2)
        self.assertEqual(starts[1][:2], ["--after", str(stops[0])])

    def test_a_message_from_the_operator_wakes_it_as_one_event(self) -> None:
        starts, lines, log = self.listen(["--after", "0", "--timeout", "5"], rounds=1,
                                         during=lambda: self.record.journal("message.received"))
        [wake] = flow.read_wakes(log)
        self.assertEqual((wake["woke"], [event["kind"] for event in wake["events"]]), ("event", ["message.received"]))
        self.assertEqual(len(lines), 1)

    def test_a_lane_gone_quiet_is_one_wake_and_the_next_wait_has_it_seen(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.tool("focus", "--lane=lane-1", "--text", "working on it", "--state", "working", "--waiting-on=")
        time.sleep(1.1)  # past the one-second threshold
        starts, lines, log = self.listen(["--after", "0", "--timeout", "0.3", "--quiet-seconds", "1"], rounds=2)
        [wake] = flow.read_wakes(log)
        self.assertEqual((wake["woke"], [lane["id"] for lane in wake["quietLanes"]]), ("expired", ["lane-1"]))
        self.assertEqual(len(lines), 1)
        self.assertTrue(any(word.startswith("--seen-quiet=lane-1@") for word in starts[1]), starts[1])
        self.assertEqual(starts[1], wake["restart"])


@unittest.skipIf(os.name == "nt", "POSIX processes and signals")
class FollowCommandCase(unittest.TestCase):
    """The tool's command line on a one-delivery fixture repository, with a real `lead-wait --follow` to start."""

    run_quietly = True  # each case starts the tool's command line and real waits, and waits on them within bounds
    CALM = ("--load-multiple", "1000000", "--min-free-bytes", "0", "--swap-growth-bytes", str(2**60))

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "repo"
        (self.repo / ".agents/deliveries").mkdir(parents=True)
        git = lambda *words: subprocess.run(["git", *words], cwd=self.repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        quieten(self.repo)
        (self.repo / ".gitignore").write_text(".orchestration/\n")
        (self.repo / ".agents/run-delivery.json").write_text(json.dumps(
            {"schemaVersion": "delivery-flow/1", "branchPattern": "feature/{key}", "release": str(ROOT)}, indent=2) + "\n")
        (self.repo / ".agents/deliveries/FX-1.json").write_text(json.dumps(
            {"schemaVersion": "delivery-flow-delivery/1", "delivery": "FX-1", "headline": "Fixture", "baseBranch": "main",
             "plan": "docs/plan.md", "lanes": {}, "stories": {}}, indent=2) + "\n")
        git("add", "-A")
        git("-c", "user.name=f", "-c", "user.email=f@f", "commit", "-qm", "fixture")
        self.record = Record(self.repo / ".orchestration/lanes/FX-1/.orchestration/state")
        self.lease = self.record.directory / "lead-wait.json"
        self.log = self.repo / ".orchestration/lanes/FX-1/.orchestration/flow-log/FX-1.wakes.jsonl"
        self.env = host_env()

    def argv(self, *words: str) -> list[str]:
        return [sys.executable, "-B", str(RUN_DELIVERY), "--delivery", "FX-1", *words]

    def follow(self, *extra: str) -> subprocess.Popen:
        process = subprocess.Popen(self.argv("lead-wait", "--follow", "--poll", "0.05", "--timeout", "0.5", *self.CALM,
                                             *extra), cwd=self.repo, env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(lambda: process.poll() is None and (process.kill(), process.wait()))
        self.until(self.lease.exists, "the lease")
        return process

    def until(self, condition, what: str, seconds: float = 20) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"no {what} within {seconds} seconds")
            time.sleep(0.05)

    def run_tool(self, *words: str) -> subprocess.CompletedProcess:
        return subprocess.run(self.argv(*words), cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=120)


@unittest.skipIf(os.name == "nt", "POSIX processes and signals")
class FollowCommandTests(FollowCommandCase):
    """`lead-wait --follow` and `lead-wake` through the tool's command line, where the host isn't Claude Code."""

    def test_three_events_reach_its_output_as_three_lines_from_one_process(self) -> None:
        process = self.follow()
        pid = json.loads(self.lease.read_text())["pid"]
        lines = []
        for n in range(3):
            self.record.journal("blocker.recorded")
            lines.append(json.loads(process.stdout.readline()))
            time.sleep(0.6)  # across an expiry with nothing to say, which prints nothing
        self.assertEqual([(line["wake"], line["woke"]) for line in lines], [(1, "event"), (2, "event"), (3, "event")])
        self.assertEqual(json.loads(self.lease.read_text())["pid"], pid)
        self.assertEqual(pid, process.pid)
        # lead-wake reads all three, in order, and marks them; run again, it reads none.
        read = self.run_tool("lead-wake")
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual(re.findall(r"^Wake (\d+) \(event\)", read.stdout, re.M), ["1", "2", "3"])
        self.assertIn(f"lead-wait --follow keeps listening (pid {pid})", read.stdout)
        again = self.run_tool("lead-wake", "--json")
        self.assertEqual(json.loads(again.stdout), [])
        process.terminate()
        process.wait(timeout=30)

    def test_the_lease_s_limits_are_the_ones_the_wait_measures_by_across_a_restart(self) -> None:
        process = self.follow("--load-multiple", "1000001")
        lease = json.loads(self.lease.read_text())
        limits = lease["limits"]
        self.assertEqual((limits["loadMultiple"], limits["swapGrowthBytes"]), (1000001.0, 2**60))
        # The baseline is the one the wait was given, which its restart carries on, or a lower one it has read since.
        self.record.journal("blocker.recorded")
        json.loads(process.stdout.readline())
        [wake] = flow.read_wakes(self.log)
        after = lambda: json.loads(self.lease.read_text())
        self.until(lambda: after()["after"] == wake["through"], "the restarted wait's lease")
        self.assertEqual("swapBaselineBytes" in limits, "--swap-baseline" in wake["restart"])
        if "swapBaselineBytes" in limits:
            restarted = int(wake["restart"][wake["restart"].index("--swap-baseline") + 1])
            self.assertLessEqual(restarted, limits["swapBaselineBytes"])
            self.assertLessEqual(after()["limits"]["swapBaselineBytes"], restarted)
        # The machine panel reads them as limits.
        spec = importlib.util.spec_from_file_location("render_for_the_lease", TOOL.with_name("render_state.py"))
        render = importlib.util.module_from_spec(spec)
        self.enterContext(mock.patch.dict(sys.modules, {spec.name: render}))
        with mock.patch.object(sys, "path", [str(TOOL.parent), *sys.path]):
            spec.loader.exec_module(render)
        self.assertEqual(render.wait_limits(self.record.directory, 8)["load"], 8 * 1000001.0)
        process.terminate()
        process.wait(timeout=30)

    def test_sigterm_and_sighup_end_it_and_remove_the_lease(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                process = self.follow()
                process.send_signal(sig)
                process.wait(timeout=30)
                self.assertFalse(self.lease.exists())

    def test_the_process_that_started_it_ending_ends_it(self) -> None:
        argv = self.argv("lead-wait", "--follow", "--poll", "0.05", "--timeout", "0.3", *self.CALM)
        starter = subprocess.Popen(["sh", "-c", '"$@" >/dev/null & echo $!; sleep 1', "sh", *argv], cwd=self.repo,
                                   env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(starter.stdout.close)
        listener = int(starter.stdout.readline())
        self.until(self.lease.exists, "the lease")
        starter.wait(timeout=30)
        self.until(lambda: not self.lease.exists(), "end of the lease", seconds=60)
        self.until(lambda: flow.process_gone(listener), "end of the listener", seconds=60)

    def test_its_record_removed_ends_it(self) -> None:
        process = self.follow()
        shutil.rmtree(self.record.directory)
        self.assertEqual(process.wait(timeout=30), 0)

    def test_a_second_lead_wait_in_either_form_is_refused_while_it_listens(self) -> None:
        process = self.follow()
        for form in (("--follow",), ()):
            with self.subTest(form=form):
                refused = self.run_tool("lead-wait", *form, "--timeout", "0.3")
                self.assertEqual(refused.returncode, 2, refused.stdout)
                self.assertIn(f"another lead-wait is listening (pid {process.pid})", refused.stderr)
        self.assertEqual(json.loads(self.lease.read_text())["pid"], process.pid)
        process.terminate()
        process.wait(timeout=30)
        started = self.run_tool("lead-wait", "--timeout", "0.3", "--poll", "0.05", *self.CALM)
        self.assertEqual(started.returncode, 3, started.stderr)


@unittest.skipIf(os.name == "nt", "POSIX processes and signals")
class UnheardFollowTests(FollowCommandCase):
    """`--follow` where Claude Code runs the command, which reports a background command only when it ends: refused, and
    one already running counts as no listener and gives way to a one-shot wait, never leaving two."""

    def claude(self, *words: str) -> subprocess.CompletedProcess:
        return subprocess.run(self.argv(*words), cwd=self.repo, env=host_env("session-1"), capture_output=True, text=True,
                              timeout=120)

    def unheard(self, **changes: object) -> tuple[subprocess.Popen, dict]:
        """A real follow listener, its lease then as an earlier release or Claude Code would have written it. Its own
        refresh is a minute away."""
        process = self.follow("--timeout", "60")
        lease = {**json.loads(self.lease.read_text()), **changes}
        for name in [name for name, value in changes.items() if value is None and name != "session"]:
            del lease[name]
        self.lease.write_text(json.dumps(lease))
        return process, lease

    ONE_SHOT = ("lead-wait", "--timeout", "0.3", "--poll", "0.05", *FollowCommandCase.CALM)

    def test_claude_code_refuses_follow_saying_why_and_the_one_shot_to_run(self) -> None:
        before = _tree(self.record.directory)
        for variable in ({"CLAUDECODE": "1"}, {flow.SESSION_VARIABLE: "session-1"}):
            with self.subTest(variable=variable):
                refused = subprocess.run(self.argv("lead-wait", "--follow"), cwd=self.repo, env={**host_env(), **variable},
                                         capture_output=True, text=True, timeout=120)
                self.assertEqual((refused.returncode, refused.stdout), (2, ""))
                self.assertIn("this host reports a background command only when it ends", refused.stderr)
                self.assertRegex(refused.stderr, r"--delivery FX-1 lead-wait --after \d+ --output ")
                self.assertNotIn("already runs", refused.stderr)
        self.assertEqual(_tree(self.record.directory), before, "a refused lead-wait changed the record")
        self.assertFalse(self.log.exists())

    def test_the_refusal_says_how_to_stop_a_follow_listener_already_running(self) -> None:
        process, _ = self.unheard(host="claude-code")
        refused = self.claude("lead-wait", "--follow")
        self.assertEqual(refused.returncode, 2)
        self.assertIn(f"One already runs (pid {process.pid}): that command stops it and listens in its place", refused.stderr)
        self.assertIsNone(process.poll(), "the refusal stopped it")

    def test_the_refusal_names_a_listener_the_one_shot_would_be_refused_over(self) -> None:
        process = self.follow()
        refused = self.claude("lead-wait", "--follow")
        self.assertEqual(refused.returncode, 2)
        self.assertIn(f"A lead-wait already listens (pid {process.pid}), and only one can: stop that pid first",
                      refused.stderr)
        self.assertIsNone(process.poll())

    def test_a_listener_that_does_not_stop_in_time_leaves_no_second_one_beside_it(self) -> None:
        stubborn = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, "
                                     "signal.SIG_IGN); print('up', flush=True); time.sleep(60)"],
                                    stdout=subprocess.PIPE, text=True)
        self.addCleanup(stubborn.stdout.close)
        self.addCleanup(lambda: (stubborn.kill(), stubborn.wait()))
        stubborn.stdout.readline()
        lease = {"pid": stubborn.pid, "pidStarted": flow.process_started(stubborn.pid), "follow": True,
                 "updatedAt": flow.utc_stamp(time.time())}
        self.lease.write_text(json.dumps(lease))
        with mock.patch.object(flow, "LISTENER_STOP_SECONDS", 0.3), \
                self.assertRaisesRegex(flow.Stop, f"pid {stubborn.pid}.*didn't stop within"):
            flow.stop_unheard(self.record.directory, lease)
        self.assertEqual(json.loads(self.lease.read_text()), lease)

    def test_a_one_shot_stops_an_unheard_follow_listener_before_it_starts_whoever_runs_it(self) -> None:
        for changes, env in (({"host": "claude-code"}, host_env("session-1")), ({"host": None}, host_env())):
            with self.subTest(changes=changes):
                process, _ = self.unheard(**changes)
                inner = subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True, text=True).stdout.split()
                self.assertTrue(inner, "the listener had no wait of its own running")
                started = subprocess.run(self.argv(*self.ONE_SHOT), cwd=self.repo, env=env, capture_output=True, text=True,
                                         timeout=120)
                self.assertEqual(started.returncode, 3, started.stdout + started.stderr)
                self.assertIn(f"Stopped lead-wait --follow (pid {process.pid})", started.stdout)
                self.assertIsNotNone(process.poll(), "the old listener still ran once the new one had started and ended")
                self.assertEqual([pid for pid in inner if not flow.process_gone(int(pid))], [], "its wait outlived it")
                self.assertFalse(self.lease.exists())

    def test_a_listener_the_lease_cannot_prove_is_its_own_is_never_signalled(self) -> None:
        process, lease = self.unheard(host="claude-code", pidStarted=None)
        for words in (self.ONE_SHOT, ("lead-wait", "--follow")):
            with self.subTest(words=words[:2]):
                refused = self.claude(*words)
                self.assertEqual(refused.returncode, 2, refused.stdout)
                self.assertIn(f"stop pid {process.pid} yourself", refused.stderr)
        self.assertIsNone(process.poll(), "it signalled a process it can't tell is the listener")
        self.assertEqual(json.loads(self.lease.read_text()), lease, "a refused lead-wait changed the lease")

    def test_a_lease_whose_pid_another_process_took_is_taken_with_no_signal(self) -> None:
        bystander = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        process, lease = self.unheard(host="claude-code")
        process.terminate()
        process.wait(timeout=30)
        self.lease.write_text(json.dumps({**lease, "pid": bystander.pid, "pidStarted": "Thu Jan  1 00:00:00 1970"}))
        started = self.claude(*self.ONE_SHOT)
        self.assertEqual(started.returncode, 3, started.stdout + started.stderr)
        self.assertIn(f"Took the lease of lead-wait --follow (pid {bystander.pid}) without stopping it", started.stdout)
        self.assertIsNone(bystander.poll(), "it stopped another process")

    def test_a_live_pid_whose_start_time_cannot_be_read_proves_nothing_and_one_that_ended_does(self) -> None:
        with mock.patch.object(flow, "process_started", lambda pid: None):
            for pid, proven in ((os.getpid(), False), (_dead_pid(), True)):
                with self.subTest(proven=proven):
                    self.assertIs(flow.provable({"pid": pid, "pidStarted": "then"}), proven)

    def test_on_another_host_follow_takes_over_from_an_earlier_releases_listener_and_leaves_one(self) -> None:
        old, _ = self.unheard(host=None)
        new = subprocess.Popen(self.argv("lead-wait", "--follow", "--poll", "0.05", "--timeout", "60", *self.CALM),
                               cwd=self.repo, env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(new.stdout.close)
        self.addCleanup(lambda: new.poll() is None and (new.terminate(), new.wait()))

        def taken() -> bool:
            with contextlib.suppress(OSError, ValueError):
                return json.loads(self.lease.read_text())["pid"] == new.pid
            return False
        self.until(taken, "the new listener's lease")
        self.assertIsNotNone(old.poll(), "two listeners write one output")
        self.assertIn(f"Stopped lead-wait --follow (pid {old.pid})", new.stdout.readline())

    def test_a_wait_started_once_an_overdue_wake_is_read_does_not_wake_for_it_again(self) -> None:
        now = time.time()
        # The supervisor's list as its last pass left it, the unread wake overdue in it.
        (self.record.directory / "needs-you.json").write_text(json.dumps(
            {"running": True, "staleAfter": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + 600)),
             "items": [{"kind": "listener", "who": "lead", "text": "unread", "since": flow.utc_stamp(now - 1900),
                        "source": f"{self.log.name} beside the flow logs",
                        "overdue": {"level": "operator", "seconds": 1900, "limit": 1800}}]}))
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]), at=now - 1900)
        # Unread, it wakes the wait. Read, with the list not yet drawn again, it doesn't.
        woke = self.claude(*self.ONE_SHOT)
        self.assertEqual((woke.returncode, json.loads(woke.stdout)["woke"]), (0, "attention"), woke.stderr)
        self.assertEqual(self.claude("lead-wake").returncode, 0)
        self.log.with_name("FX-1.wait.json").unlink()  # its restart would name the item as seen by itself
        quiet = self.claude(*self.ONE_SHOT)
        self.assertEqual((quiet.returncode, json.loads(quiet.stdout)["woke"]), (3, "expired"), quiet.stderr)

    def test_a_one_shot_refused_over_its_own_arguments_stops_nothing(self) -> None:
        process, lease = self.unheard(host="claude-code")
        refused = self.claude("lead-wait", "--target-quiet", "soon")
        self.assertEqual(refused.returncode, 2)
        self.assertIsNone(process.poll())
        self.assertEqual(json.loads(self.lease.read_text()), lease)


class ListenerHostTests(FollowCase):
    """The lease says which host started its listener, and every reader judges by that, not by where it runs itself."""

    def leases_from(self, env: dict[str, str], follow: bool) -> list[dict]:
        self.leases.clear()
        with mock.patch.dict(os.environ, env, clear=True):
            self.listen([STOP], follow=follow)
        return self.leases

    def test_the_lease_records_the_host_that_started_it(self) -> None:
        for env, host in ((host_env("session-1"), "claude-code"), ({**host_env(), "CLAUDECODE": "1"}, "claude-code"),
                          ({**host_env(), flow.SESSION_VARIABLE: "session-1"}, "claude-code"), (host_env(), None)):
            for follow in (True, False):
                with self.subTest(host=host, follow=follow):
                    self.assertEqual({lease["host"] for lease in self.leases_from(env, follow)}, {host})

    def test_a_reader_judges_by_the_lease_wherever_it_runs(self) -> None:
        now = time.time()
        for fields, heard in (({"follow": True, "host": "claude-code"}, False), ({"follow": True}, False),
                              ({"follow": True, "host": None}, True), ({"follow": False, "host": "claude-code"}, True),
                              ({"follow": False}, True), ({"follow": False, "host": None}, True)):
            for reader in (host_env(), host_env("session-1")):
                with self.subTest(fields=fields, claude="CLAUDECODE" in reader), \
                        mock.patch.dict(os.environ, reader, clear=True):
                    lease = {"pid": os.getpid(), "updatedAt": flow.utc_stamp(now), "session": "session-1", **fields}
                    (self.state / "lead-wait.json").write_text(json.dumps(lease))
                    self.assertEqual(flow.lead_listener(self.state), lease if heard else None)
                    self.assertEqual(flow.lease_reach(self.state, "session-1"), (lease, None if heard else "unheard"))


class ListenerEndedTests(unittest.TestCase):
    """What ends a follow listener besides a signal and its parent: its record gone, or its close finished."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.record = Record(folder / "state")
        self.c = types.SimpleNamespace(state=folder / "state", release=ROOT, root=folder, delivery="FX-1",
                                       flow_log=folder / "flow-log")

    def test_a_finished_close_ends_it_and_a_close_not_finished_does_not(self) -> None:
        self.assertFalse(flow.listener_ended(self.c))
        closed = {"kind": "delivery.closed", "id": 7}
        with mock.patch.object(flow, "latest_close", lambda journal: closed), \
                mock.patch.object(flow, "close_progress", lambda doc: "finished"):
            self.assertTrue(flow.listener_ended(self.c))
        with mock.patch.object(flow, "latest_close", lambda journal: closed), \
                mock.patch.object(flow, "close_progress", lambda doc: "started"), \
                mock.patch.object(flow, "kept_close", lambda c, entry: None):
            self.assertFalse(flow.listener_ended(self.c))

    def test_its_record_gone_ends_it(self) -> None:
        shutil.rmtree(self.c.state)
        self.assertTrue(flow.listener_ended(self.c))


class OneListenerTests(unittest.TestCase):
    """A lease another process holds and is live refuses lead-wait; a stale one does not."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(mock.patch.object(flow, "swap_in_use", lambda state: None))
        self.enterContext(mock.patch.dict(os.environ, host_env(), clear=True))
        self.folder = Path(temporary.name)
        self.state = self.folder / "state"
        Record(self.state)
        self.c = types.SimpleNamespace(state=self.state, release=ROOT, root=self.folder, delivery="FX-1",
                                       flow_log=self.folder / "flow-log")

    def lease(self, **fields) -> None:
        now = time.time()
        (self.state / "lead-wait.json").write_text(json.dumps(
            {"pid": os.getppid(), "startedAt": flow.utc_stamp(now), "updatedAt": flow.utc_stamp(now), "after": 0,
             "checkout": "/other", "follow": True, "host": None, **fields}))

    def lead_wait(self, *, follow: bool) -> list:
        held = []
        with mock.patch.object(flow, "cfg", lambda: self.c), mock.patch.object(flow, "record_session", lambda *a: None), \
                mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: argv), \
                mock.patch.object(flow, "hold_lease", lambda *a, **k: held.append(k) or 0), \
                self.assertRaises(SystemExit):
            flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=follow))
        return held

    def test_a_live_lease_of_another_process_refuses_both_forms_naming_its_pid(self) -> None:
        for held, follow in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(held_follow=held, follow=follow), self.assertRaisesRegex(flow.Stop, f"pid {os.getppid()}"):
                self.lease(follow=held)
                # A refusal that doesn't happen fails here at once, not on a real wait.
                with mock.patch.object(flow, "cfg", lambda: self.c), \
                        mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: self.fail("the wait started")), \
                        mock.patch.object(flow, "hold_lease", lambda *a, **k: self.fail("the lease was taken")):
                    flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=follow))

    def test_a_refused_lead_wait_changes_nothing(self) -> None:
        self.lease()
        before = _tree(self.state)
        with mock.patch.object(flow, "cfg", lambda: self.c), self.assertRaises(flow.Stop):
            flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0", "--target-quiet", "600"], follow=False))
        self.assertEqual(_tree(self.state), before, "a refused lead-wait wrote to the record")

    def test_a_lease_whose_pid_ended_or_whose_stamp_is_too_old_is_taken(self) -> None:
        for fields in ({"pid": _dead_pid()}, {"updatedAt": flow.utc_stamp(time.time() - flow.LEAD_WAIT_LIVE_SECONDS)}):
            with self.subTest(fields=list(fields)):
                self.lease(**fields)
                self.assertEqual([held["follow"] for held in self.lead_wait(follow=True)], [True])

    def test_a_lease_whose_starting_process_is_gone_is_taken_as_the_detached_hold_says(self) -> None:
        # The stop hold over a detached wait names the lead-wait to start: that start takes the lease, refusing nothing.
        # From the lease's own session, so only a lease read as no listener lets it start: one still read as live
        # would be refused as one listener at a time.
        self.lease(parent={"pid": _dead_pid(), "started": None}, session="session-1")
        with mock.patch.dict(os.environ, host_env("session-1"), clear=True):
            self.assertEqual([held["follow"] for held in self.lead_wait(follow=False)], [False])

    def test_a_listener_whose_starter_was_gone_before_it_read_its_parent_ends(self) -> None:
        # A starter that ended at once, as a shell's `&` does, leaves the listener re-parented to pid 1 before it reads
        # its parent: that listener started detached, and its first check ends it. Pid 1 here is an init.
        listeners = []
        for ppid, ended in ((1, True), (os.getppid(), False)):
            with self.subTest(ppid=ppid), mock.patch.object(flow, "cfg", lambda: self.c), \
                    mock.patch.object(flow, "record_session", lambda *a: None), \
                    mock.patch.object(flow.os, "getppid", lambda: ppid), \
                    mock.patch.object(flow, "pid_one_name", lambda: "launchd"), \
                    mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: FakeWait(ticks=0)), \
                    mock.patch.object(flow, "hold_lease", lambda state, listener, **_: listeners.append(listener) or 0), \
                    self.assertRaises(SystemExit):
                flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=True))
            with mock.patch.object(flow.os, "getppid", lambda: ppid):
                self.assertIs(listeners[-1].ended(), ended)

    def test_a_listener_whose_starter_is_pid_1_keeps_listening_unless_pid_1_is_an_init(self) -> None:
        # In a container pid 1 can be the process that started the lead: that listener keeps listening past its first
        # check. A pid 1 named as an init, or whose name can't be read, adopted a listener whose starter had ended.
        for name, ended in (("node", False), ("/usr/local/bin/node", False), ("launchd", True), ("/sbin/launchd", True),
                            ("systemd", True), ("tini", True), (None, True), ("", True)):
            listeners, held = [], []
            with self.subTest(name=name), mock.patch.object(flow, "cfg", lambda: self.c), \
                    mock.patch.object(flow, "record_session", lambda *a: None), \
                    mock.patch.object(flow.os, "getppid", lambda: 1), \
                    mock.patch.object(flow, "pid_one_name", lambda: name), \
                    mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: FakeWait(ticks=0)), \
                    mock.patch.object(flow, "hold_lease",
                                      lambda state, listener, **k: listeners.append(listener) or held.append(k) or 0):
                with self.assertRaises(SystemExit):
                    flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=True))
                self.assertIs(listeners[-1].ended(), ended)
                self.assertIs(held[-1].get("starter", False), not ended)
        # A listener whose parent isn't pid 1 never reads pid 1's name.
        with mock.patch.object(flow, "cfg", lambda: self.c), mock.patch.object(flow, "record_session", lambda *a: None), \
                mock.patch.object(flow, "pid_one_name", lambda: self.fail("read pid 1's name")), \
                mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: FakeWait(ticks=0)), \
                mock.patch.object(flow, "hold_lease", lambda state, listener, **k: held.append(k) or 0), \
                self.assertRaises(SystemExit):
            flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=True))
        self.assertIs(held[-1].get("starter", False), False)

    def test_the_init_names_are_the_decided_ones_read_by_their_basename(self) -> None:
        names = ("launchd", "init", "systemd", "tini", "dumb-init", "catatonit", "docker-init")
        self.assertEqual(flow.INIT_NAMES, frozenset(names))
        # The guide names the rule and the list where it says how a listener's starter is read.
        guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
        for phrase in ("A listener whose parent is pid 1 when it starts reads pid 1's command name once, with "
                       "`ps -o comm= -p 1`, by its basename. `launchd`, `init`, `systemd`, `tini`, `dumb-init`, "
                       "`catatonit` and `docker-init` are an init's names",
                       "So does one whose pid 1 name can't be read",
                       "its lease's `parent` adds `starter: true`, and it is judged by pid 1's start time"):
            self.assertIn(phrase, guide)
        for name in (*names, "/sbin/launchd", "/usr/lib/systemd/systemd", " tini\n"):
            with self.subTest(name=name):
                self.assertTrue(flow.init_name(name))
                self.assertFalse(flow.pid_one_starts(read=lambda: name))
        for name in ("node", "/usr/bin/node", "python3", "bash", "sh", "initd", "my-init"):
            with self.subTest(name=name):
                self.assertFalse(flow.init_name(name))
                self.assertTrue(flow.pid_one_starts(read=lambda: name))
        for name in (None, "", "  "):
            with self.subTest(name=name):
                self.assertFalse(flow.pid_one_starts(read=lambda: name), "an unreadable name is read as an init")
        if sys.platform == "darwin":  # this machine's pid 1 is launchd, read through ps
            self.assertTrue(flow.init_name(flow.pid_one_name()))
            self.assertFalse(flow.pid_one_starts())

    def test_a_listener_says_its_starter_is_gone_and_says_nothing_when_its_close_finished(self) -> None:
        listeners = []
        for ppid in (4321, 1):
            with mock.patch.object(flow, "cfg", lambda: self.c), mock.patch.object(flow, "record_session", lambda *a: None), \
                    mock.patch.object(flow.os, "getppid", lambda: ppid), \
                    mock.patch.object(flow, "pid_one_name", lambda: "launchd"), \
                    mock.patch.object(flow.subprocess, "Popen", lambda argv, **_: FakeWait(ticks=0)), \
                    mock.patch.object(flow, "hold_lease", lambda state, listener, **_: listeners.append(listener) or 0), \
                    self.assertRaises(SystemExit):
                flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0"], follow=True))
        gone, detached = listeners
        self.assertEqual(gone.why(), "the process that started it, pid 4321, is gone")
        self.assertEqual(detached.why(), "it started detached: what started it had ended before it read its "
                                         "parent, and pid 1 took it in")
        with mock.patch.object(flow, "listener_ended", lambda c: True):
            self.assertEqual((gone.why(), detached.why()), (None, None))
        # A listener pid 1 started, should pid 1 go, names it as any starter.
        self.assertEqual(flow.starter_gone(1, True), "the process that started it, pid 1, is gone")

    def replace(self, lease: dict, session: str | None, now_started: str | None) -> tuple[list, list, str]:
        """lead-wait from session `session` over `lease`, a one-shot wait's, the lease's pid now started at
        `now_started`: the signals it sent, the leases it went on to hold, and what it printed."""
        self.lease(**{"follow": False, **lease})
        env = host_env(session)
        signals, out = [], io.StringIO()
        real_kill = os.kill

        def kill(pid, sig):
            if sig:
                signals.append((pid, sig))
                return None
            return real_kill(pid, sig)

        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(flow, "process_started", lambda pid: now_started if pid == os.getppid() else None), \
                mock.patch.object(flow.os, "kill", kill), contextlib.redirect_stdout(out):
            held = self.lead_wait(follow=False)
        return signals, held, out.getvalue()

    def test_another_known_sessions_live_listener_is_stopped_by_its_pid_and_its_lease_taken(self) -> None:
        signals, held, out = self.replace({"session": "session-1", "pidStarted": "then"}, "session-2", "then")
        self.assertEqual(signals, [(os.getppid(), signal.SIGTERM)])
        self.assertEqual(len(held), 1, "the new listener took no lease")
        self.assertIn(f"Replaced lead-wait pid {os.getppid()}, which listened for session session-1", out)

    def test_another_sessions_lease_whose_pid_started_at_another_time_or_isnt_recorded_is_taken_as_stale(self) -> None:
        for lease, now, why in (({"pidStarted": "then"}, "later", "that pid now names a process that started at another time"),
                                ({"pidStarted": "then"}, None, "that pid now names a process that started at another time"),
                                ({}, "then", "the lease records no start time")):
            with self.subTest(lease=lease, now=now):
                signals, held, out = self.replace({"session": "session-1", **lease}, "session-2", now)
                self.assertEqual(signals, [], "a stale lease's pid was signalled")
                self.assertEqual(len(held), 1)
                self.assertIn(f"Took the lease of lead-wait pid {os.getppid()}, from session session-1, as stale", out)
                self.assertIn(why, out)

    def test_a_replacing_lead_wait_refused_over_its_own_arguments_stops_nothing(self) -> None:
        self.lease(session="session-1", pidStarted="then", follow=False)
        before = _tree(self.state)
        env = host_env("session-2")
        signals = []
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(flow, "cfg", lambda: self.c), \
                mock.patch.object(flow, "process_started", lambda pid: "then"), \
                mock.patch.object(flow.os, "kill", lambda pid, sig: signals.append(sig) if sig else None), \
                self.assertRaises(flow.Stop):
            flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "0", "--target-quiet", "soon"], follow=False))
        self.assertEqual(signals, [], "a refused lead-wait stopped the other session's listener")
        self.assertEqual(_tree(self.state), before)

    def test_the_same_session_or_an_unknown_one_still_refuses_naming_the_pid(self) -> None:
        for theirs, mine in (("session-1", "session-1"), (None, "session-2"), ("session-1", None)):
            with self.subTest(theirs=theirs, mine=mine), self.assertRaisesRegex(flow.Stop, f"pid {os.getppid()}"):
                self.replace({"session": theirs, "pidStarted": "then"}, mine, "then")

    def test_main_lifts_follow_out_of_the_waits_arguments(self) -> None:
        taken = []

        # A configuration of the case's own, none: main() never resolves this repository's deliveries, nor asks each
        # one's tracker.
        def no_configuration(*args, **kwargs):
            raise flow.Stop("this case has no configuration")
        with mock.patch.object(flow, "lead_wait", lambda args: taken.append((args.wait_args, args.follow))), \
                mock.patch.object(flow, "Config", no_configuration):
            flow.main(["--delivery", "FX-1", "lead-wait", "--after", "3", "--follow", "--poll", "1"])
            flow.main(["lead-wait", "--after", "3"])
        self.assertEqual(taken, [(["--after", "3", "--poll", "1"], True), (["--after", "3"], False)])


class AttentionTests(unittest.TestCase):
    """A lead's item that stood too long is marked overdue, a lane gone quiet is an item, and the limits read as their
    defaults whenever they are bad, which doctor reports."""

    NOW = 1_800_000_000.0
    LIMITS = {"leadSeconds": 1800, "operatorSeconds": 3600, "laneQuietSeconds": 3600, "deafSeconds": 120,
              "unreadWakeSeconds": 1800}

    def item(self, kind: str = "stopped", ago: float | None = None, who: str = "lead") -> dict:
        return {"kind": kind, "who": who, "text": kind, "holding": False,
                **({"since": flow.utc_stamp(self.NOW - ago)} if ago is not None else {})}

    def overdue(self, item: dict, **limits) -> dict | None:
        [marked] = flow.mark_overdue([item], self.NOW, {**self.LIMITS, **limits})
        return marked.get("overdue")

    def test_a_lead_item_that_stood_too_long_is_overdue_at_the_lead_then_the_operator(self) -> None:
        self.assertIsNone(self.overdue(self.item(ago=29 * 60)))
        self.assertEqual(self.overdue(self.item(ago=31 * 60)), {"level": "lead", "seconds": 31 * 60, "limit": 1800})
        self.assertEqual(self.overdue(self.item(ago=61 * 60)), {"level": "operator", "seconds": 61 * 60, "limit": 3600})
        self.assertIsNone(self.overdue(self.item(ago=61 * 60), leadSeconds=0, operatorSeconds=0))
        self.assertIsNone(self.overdue(self.item(ago=31 * 60), leadSeconds=0))
        self.assertEqual(self.overdue(self.item(ago=61 * 60), operatorSeconds=0)["level"], "lead")
        # Overdue changes nothing else about the item.
        item = self.item(ago=61 * 60)
        [marked] = flow.mark_overdue([item], self.NOW, self.LIMITS)
        self.assertEqual({key: value for key, value in marked.items() if key != "overdue"}, item)

    def test_progress_holds_the_lead_chose_items_with_no_since_and_the_operators_never_age(self) -> None:
        for kind in ("healthRunning", "suiteRunning", "paused", "parked", "report", "stale", "feedbackOpen"):
            with self.subTest(kind=kind):
                self.assertIsNone(self.overdue(self.item(kind, ago=5 * 3600)))
        self.assertIsNone(self.overdue(self.item(ago=None)))
        # The item while no lead-wait runs has no since, so it never ages; an unread wake's has one.
        self.assertIsNone(self.overdue(self.item("listener", ago=None)))
        self.assertIsNone(self.overdue(self.item(ago=5 * 3600, who="operator")))
        self.assertEqual(flow.OVERDUE_KINDS, {
            "stopped", "baseBroken", "baseHealth", "blocker", "runnerHold", "unaccepted", "laneBlocked", "laneAsks",
            "healthFailed", "readyToStart", "assignmentStranded", "laneQuiet", "listenerDeaf", "hostedStopped"})

    def test_an_unread_wake_goes_straight_to_the_operators_level_past_its_own_limit(self) -> None:
        self.assertIsNone(self.overdue(self.item("listener", ago=1800)))
        self.assertEqual(self.overdue(self.item("listener", ago=1801)), {"level": "operator", "seconds": 1801, "limit": 1800})
        self.assertEqual(self.overdue(self.item("listener", ago=61), unreadWakeSeconds=60),
                         {"level": "operator", "seconds": 61, "limit": 60})
        self.assertIsNone(self.overdue(self.item("listener", ago=5 * 3600), unreadWakeSeconds=0))
        # The other limits are not its own.
        self.assertIsNone(self.overdue(self.item("listener", ago=1700), leadSeconds=60, operatorSeconds=60))

    def quiet(self, state: str, unmoved: float, limit: object = None) -> list[dict]:
        moved = flow.utc_stamp(self.NOW - unmoved)
        doc = {"state": {"lanes": [{"id": "lane-1", "title": "lane-1", "state": state, "focus": "on the API",
                                    "waitingOn": None, "since": moved, "focusAt": moved}]}}
        c = types.SimpleNamespace(release=ROOT, flow_raw={} if limit is None else {"attention": {"laneQuietSeconds": limit}})
        return flow.quiet_lane_needs(c, doc, self.NOW)

    def test_a_lane_at_work_unmoved_past_the_limit_is_one_item_aging_from_when_it_turned_quiet(self) -> None:
        [item] = self.quiet("working", 61 * 60)
        self.assertEqual((item["kind"], item["who"], item["holding"], item["lane"]), ("laneQuiet", "lead", False, "lane-1"))
        self.assertEqual(flow.stamp_seconds(item["since"]), self.NOW - 61 * 60 + 3600)
        self.assertIn("lane-1 (working) hasn't moved for 61 minutes: on the API", item["text"])
        for state, unmoved, limit in (("working", 59 * 60, None), ("working", 61 * 60, 0), ("idle", 5 * 3600, None)):
            with self.subTest(state=state, unmoved=unmoved, limit=limit):
                self.assertEqual(self.quiet(state, unmoved, limit), [])
        self.assertEqual([item["lane"] for item in self.quiet("reviewing", 11 * 60, 600)], ["lane-1"])

    def test_a_bad_limit_reads_as_its_default_and_doctor_reports_it(self) -> None:
        for bad in ("abc", 90000, -1, 1.5, True):
            with self.subTest(bad=bad):
                c = types.SimpleNamespace(flow_raw={"attention": {"leadSeconds": bad}})
                self.assertEqual(flow.attention_limits(c)["leadSeconds"], 1800)
        doctor = flow.Doctor.__new__(flow.Doctor)
        for raw, said in (({"attention": {"operatorSeconds": 600, "leadSeconds": 1800}}, "below `attention.leadSeconds`"),
                          ({"attention": {"leadSeconds": -1}}, "`attention.leadSeconds` is -1"),
                          ({"attention": {"deafSeconds": "abc"}}, '`attention.deafSeconds` is "abc"')):
            with self.subTest(raw=raw):
                doctor.c = types.SimpleNamespace(flow_raw=raw)
                status, detail = doctor.attention()
                self.assertEqual(status, "warn", detail)
                self.assertIn(said, detail)
        doctor.c = types.SimpleNamespace(flow_raw={"attention": {"leadSeconds": 600, "operatorSeconds": 0}})
        self.assertEqual(doctor.attention(),
                         ("ok", "leadSeconds 600, operatorSeconds 0, laneQuietSeconds 3600, deafSeconds 120, "
                               "unreadWakeSeconds 1800"))
        doctor.c = types.SimpleNamespace(flow_raw={"attention": {"leadSeconds": 1800, "operatorSeconds": 1800}})
        self.assertEqual(doctor.attention()[0], "ok")
        doctor.c = types.SimpleNamespace(flow_raw={"attention": {"leadSecond": 1800}})
        status, detail = doctor.attention()
        self.assertEqual(status, "warn")
        self.assertIn("unknown key `attention.leadSecond`", detail)

    def test_a_parked_delivery_stays_parked_while_its_lead_items_age(self) -> None:
        doc = {"state": {"queue": [], "lanes": []}}
        items = [{"holding": True, "who": "operator", "kind": "question", "text": "Ship it?"},
                 {"holding": False, "who": "lead", "kind": "hostedStopped", "text": "The hosted watcher stopped",
                  "since": flow.utc_stamp(self.NOW - 2 * 3600)}]
        marked = flow.mark_overdue(items, self.NOW, self.LIMITS)
        self.assertEqual(flow.parked_by(doc, marked), ["Ship it?"])
        self.assertEqual(marked[1]["overdue"]["level"], "operator")

    def test_a_wake_says_each_attention_item_and_how_long_an_overdue_one_has_stood(self) -> None:
        new = {"kind": "laneQuiet", "text": "lane-1 (working) hasn't moved for 61 minutes", "since": None, "level": "new"}
        # A new item's words read no configuration, so they need no delivery.
        self.assertEqual(flow.wake_words({"wake": 3, "ok": True, "woke": "attention", "through": 9,
                                          "attention": [new]})[1:],
                         ["- laneQuiet: lane-1 (working) hasn't moved for 61 minutes"])
        lines = flow.wake_words({"wake": 3, "ok": True, "woke": "attention", "through": 9, "attention": [
            new,
            {"kind": "stopped", "text": "FX-2 was stopped", "since": flow.utc_stamp(time.time() - 31 * 60),
             "level": "lead"},
            {"kind": "stopped", "text": "FX-3 was stopped", "since": flow.utc_stamp(time.time() - 61 * 60),
             "level": "operator"}]}, types.SimpleNamespace(release=ROOT))
        self.assertEqual(lines[1:], ["- laneQuiet: lane-1 (working) hasn't moved for 61 minutes",
                                     "- stopped: FX-2 was stopped. Has stood for 31 minutes, past the lead's limit",
                                     "- stopped: FX-3 was stopped. Has stood for 61 minutes, past the lead's limit and "
                                     "the operator's"])

    def test_the_passs_attention_items_raise_a_quiet_lane(self) -> None:
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        now = time.time()
        lanes = [{"id": lane, "title": lane, "state": "working", "focus": "on the API", "waitingOn": None,
                  "since": flow.utc_stamp(now - unmoved), "focusAt": flow.utc_stamp(now - unmoved)}
                 for lane, unmoved in (("lane-1", 2 * 3600), ("lane-2", 60))]
        c = types.SimpleNamespace(release=ROOT, state=Path(state.name), flow_raw={})
        items = flow.attention_needs(c, {"journal": [], "state": {"lanes": lanes}})
        self.assertEqual([(item["kind"], item["lane"]) for item in items], [("laneQuiet", "lane-1")])


class QuietByRunTests(unittest.TestCase):
    """A lane whose story has a run is judged by the run: one that advances is never quiet, one that stopped is named
    with its check, and one that ended moves the lane's clock. The wait and "Needs you" read the same rule."""

    NOW = AttentionTests.NOW
    HOUR = 3600

    @classmethod
    def setUpClass(cls) -> None:
        cls.gone = _dead_pid()
        cls.tool = flow._validator(ROOT)  # the state tool as run-delivery reads it

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        (self.state / "lane-runs").mkdir()
        self.journal: list[dict] = []
        self.doc = {"journal": self.journal, "state": {"meta": {}, "lanes": []}}
        self.row("lane-1", 3 * self.HOUR)

    def ago(self, seconds: float) -> str:
        return flow.utc_stamp(self.NOW - seconds)

    def row(self, lane: str, unmoved: float, state: str = "working") -> None:
        lanes = self.doc["state"]["lanes"]
        lanes[:] = [row for row in lanes if row["id"] != lane] + [
            {"id": lane, "title": lane, "state": state, "focus": "on the API", "waitingOn": None,
             "since": self.ago(unmoved), "focusAt": self.ago(unmoved)}]

    def entry(self, kind: str, ago: float, data: dict, **more) -> dict:
        entry = {"id": len(self.journal) + 1, "at": self.ago(ago), "kind": kind, "lane": "lane-1", "subject": "APP-1",
                 "data": data, **more}
        self.journal.append(entry)
        return entry

    def start(self, run: str = "r1", ago: float = 2 * HOUR, key: str = "APP-1", seat: str | None = None, **more) -> dict:
        return self.entry("lane.run.started", ago, {"run": run, "kind": "check", "head": HEAD, "total": 9,
                                                    **({"seat": seat} if seat else {})}, subject=key, **more)

    def finish(self, start: dict, ago: float, stopped: bool = False) -> None:
        facts = {name: start["data"][name] for name in ("run", "kind", "head")}
        self.entry("lane.run.finished", ago, {**facts, "result": "stopped" if stopped else "passed", "results": [],
                                              **({"stopped": True} if stopped else {})}, answers=[start["id"]],
                   subject=start["subject"])

    def file(self, run: str = "r1", advanced: float = 60, key: str = "APP-1", check: str | None = "suite",
             usual: float | None = None, **more) -> dict:
        document = {"version": "lane-run/1", "run": run, "story": key, "kind": "check", "head": HEAD, "pid": os.getpid(),
                    "pidStarted": flow.process_started(os.getpid()), "startedAt": self.ago(2 * self.HOUR), "total": 9,
                    "done": 0, "results": [], "preparing": False, "waiting": None, "advancedAt": self.ago(advanced),
                    "check": {"id": check, "startedAt": self.ago(advanced),
                              **({"usualSeconds": usual} if usual else {})} if check else None, **more}
        (self.state / f"lane-runs/{key}.json").write_text(json.dumps(document))
        return document

    def wait(self, limit: float = HOUR, after: float = 0) -> dict[str, dict]:
        """The lanes the wait reports quiet, by token, `after` seconds from now."""
        facts = state_tool.lane_run_facts(self.state, self.doc["state"], self.journal)
        return state_tool.quiet_lanes(self.doc["state"], limit, self.NOW + after, facts)

    def needs(self, limit: float = HOUR, after: float = 0) -> list[dict]:
        c = types.SimpleNamespace(release=ROOT, state=self.state,
                                  flow_raw={"attention": {"laneQuietSeconds": int(limit)}})
        return flow.quiet_lane_needs(c, self.doc, self.NOW + after)

    def assert_quiet(self, quiet: bool, limit: float = HOUR, after: float = 0) -> None:
        self.assertEqual((len(self.wait(limit, after)), len(self.needs(limit, after))), (int(quiet), int(quiet)))

    def drawn(self, item: dict) -> dict:
        document = {"state": {"meta": {}, "lanes": self.doc["state"]["lanes"], "queue": [], "planned": []},
                    "journal": self.journal}
        [said] = flow.say_needs(types.SimpleNamespace(release=ROOT, state=self.state), document, [item])
        return said["said"]

    def test_a_run_that_advances_for_two_hours_is_never_quiet(self) -> None:
        self.start()
        self.file(advanced=60)
        self.assert_quiet(False)
        # At each hour of it the file had moved a minute before.
        for hours in (1, 2, 3):
            self.file(advanced=60 - hours * self.HOUR)
            self.assert_quiet(False, after=hours * self.HOUR)

    def test_a_lane_whose_run_ended_is_quiet_once_the_limit_has_passed_since_that_end(self) -> None:
        self.finish(self.start(ago=2 * self.HOUR + 60), 60)
        self.assert_quiet(False)
        self.assert_quiet(False, after=self.HOUR - 60)
        self.assert_quiet(True, after=self.HOUR - 59)
        [item] = self.needs(after=self.HOUR)
        self.assertEqual((item["text"], item["clears"]),
                         ("lane-1 (working) hasn't moved for 61 minutes: on the API", "lane-1's row moves"))
        self.assertEqual(item["since"], flow.utc_stamp(self.NOW - 60 + self.HOUR))
        # The later of the two moves it: a row moved after the run ended is judged from the row.
        self.row("lane-1", 30)
        self.assert_quiet(False, after=self.HOUR - 30)
        self.assert_quiet(True, after=self.HOUR - 29)

    def test_a_run_stopped_on_a_check_is_one_item_naming_it_how_long_and_what_clears_it(self) -> None:
        self.start()
        self.file(advanced=61 * 60)
        [lane] = self.wait().values()
        self.assertEqual((lane["id"], lane["quietSeconds"], lane["run"]),
                         ("lane-1", 61 * 60, {"story": "APP-1", "kind": "check", "stoppedAt": "checking", "check": "suite",
                                              "advancedAt": self.ago(61 * 60), "limitSeconds": self.HOUR}))
        [item] = self.needs()
        self.assertEqual((item["kind"], item["who"], item["holding"], item["lane"]), ("laneQuiet", "lead", False, "lane-1"))
        self.assertEqual(item["text"], "lane-1 (working): APP-1's check run hasn't moved for 61 minutes, on suite: on the API")
        self.assertEqual(item["clears"], "APP-1's check run advances or ends")
        self.assertEqual(item["since"], self.ago(60))
        said = self.drawn(item)
        self.assertEqual((said["headline"], said["why"], said["clears"]),
                         ("Lane 1's run has stopped on suite", "APP-1's run has stood on suite for 61 minutes.",
                          "Clears when the run advances or ends."))
        # The row moving doesn't clear it: the run still stands.
        self.row("lane-1", 60)
        self.assert_quiet(True)
        self.assertEqual(flow.wake_words({"wake": 1, "ok": True, "woke": "expired", "through": 2, "quietLanes": [lane]})[1:],
                         ["- lane-1 has gone quiet (working): APP-1's check run hasn't moved for 61 minutes, on suite: "
                          "on the API"])

    def test_a_check_is_given_twice_its_usual_time_when_that_is_longer_than_the_limit(self) -> None:
        self.start()
        for usual, minutes, quiet in ((50 * 60, 61, False), (50 * 60, 99, False), (50 * 60, 100, False), (50 * 60, 101, True),
                                      (10 * 60, 60, False), (10 * 60, 61, True), (None, 60, False), (None, 61, True)):
            with self.subTest(usual=usual, minutes=minutes):
                self.file(advanced=minutes * 60, usual=usual)
                self.assert_quiet(quiet)
        self.file(advanced=101 * 60, usual=50 * 60)
        [item] = self.needs()
        self.assertEqual(item["since"], self.ago(60))  # from when it was past twice its usual time
        # Each caller judges by its own limit.
        self.file(advanced=11 * 60)
        self.assert_quiet(True, limit=600)
        self.assert_quiet(False, limit=self.HOUR)
        # A usual time that isn't one is none.
        for odd in ("50", True, -5, None):
            self.file(advanced=61 * 60, usual=1)
            document = json.loads((self.state / "lane-runs/APP-1.json").read_text())
            document["check"]["usualSeconds"] = odd
            (self.state / "lane-runs/APP-1.json").write_text(json.dumps(document))
            with self.subTest(odd=odd):
                self.assert_quiet(True)

    def test_a_run_that_stopped_while_preparing_or_between_checks_says_so(self) -> None:
        self.start()
        self.file(advanced=61 * 60, check=None, preparing=True)
        [item] = self.needs()
        self.assertIn("APP-1's check run hasn't moved for 61 minutes, while preparing", item["text"])
        said = self.drawn(item)
        self.assertEqual((said["headline"], said["why"], said["clears"]),
                         ("Lane 1's run has stopped while preparing", "APP-1's run has stood preparing for 61 minutes.",
                          "Clears when the run advances or ends."))
        self.file(advanced=61 * 60, check=None)
        [item] = self.needs()
        self.assertIn("APP-1's check run hasn't moved for 61 minutes, between checks", item["text"])
        self.assertEqual(self.drawn(item)["headline"], "Lane 1's run has stopped between checks")

    def test_a_run_waiting_for_slots_is_not_quiet(self) -> None:
        self.start()
        self.file(advanced=5 * self.HOUR, check=None, waiting={"check": "suite", "slots": 4, "since": self.ago(5 * self.HOUR)})
        self.assert_quiet(False)

    def test_a_run_whose_process_is_gone_counts_to_its_last_advance_before_and_after_it_is_closed(self) -> None:
        start = self.start()
        for name, process in (("gone", {"pid": self.gone}), ("the pid is another process's", {"pidStarted": "Thu Jan  1 00:00:00 1970"})):
            with self.subTest(name):
                self.file(advanced=600, **process)
                self.assert_quiet(False)
                self.assert_quiet(False, after=self.HOUR - 600)
                self.assert_quiet(True, after=self.HOUR - 599)
        before = self.wait(after=self.HOUR), self.needs(after=self.HOUR)
        self.assertNotIn("run", next(iter(before[0].values())))
        self.assertEqual(before[1][0]["text"], "lane-1 (working) hasn't moved for 70 minutes: on the API")
        self.finish(start, 0, stopped=True)
        self.assertEqual((self.wait(after=self.HOUR), self.needs(after=self.HOUR)), before)

    def test_only_the_seat_that_started_a_run_judges_it_while_it_goes(self) -> None:
        mine, theirs = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb"
        self.doc["state"]["meta"]["collab"] = {"key": "APP", "seats": {}}
        start = self.start(seat=theirs)
        self.file(advanced=5 * self.HOUR)  # a disk both seats read: the pid is another machine's all the same

        def seat(value: str | None) -> None:
            for tool in (state_tool, self.tool):
                self.enterContext(mock.patch.object(tool, "local_seat", lambda directory, key: value))
        for reader in (mine, None):
            with self.subTest(reader=reader):
                seat(reader)
                self.assert_quiet(False)
        seat(theirs)
        self.assert_quiet(True)
        # A run journaled before the record was shared is the seat's its entry came to name.
        del start["data"]["seat"]
        start["origin"] = {"seat": theirs, "seq": 1, "seen": {}}
        self.assert_quiet(True)
        seat(mine)
        self.assert_quiet(False)
        # Only the latest run decides: one the other seat never closed doesn't keep this seat's own from being judged.
        self.finish(self.start("r2", ago=90 * 60, seat=mine), 61 * 60)
        self.assert_quiet(True)
        del self.journal[1:]
        self.assert_quiet(False)
        # Ended, it moves the lane's clock for every seat: a stopped one to its end where no file says when it advanced.
        (self.state / "lane-runs/APP-1.json").unlink()
        self.finish(start, 60, stopped=True)
        self.assert_quiet(False)
        self.assert_quiet(True, after=self.HOUR)

    def test_a_lane_that_ran_nothing_is_judged_as_before(self) -> None:
        self.row("lane-2", 61 * 60)
        self.finish(self.start(key="APP-1", ago=4 * self.HOUR), 3.5 * self.HOUR)  # both before lane-1's row moved
        facts = state_tool.lane_run_facts(self.state, self.doc["state"], self.journal)
        self.assertEqual(state_tool.quiet_lanes(self.doc["state"], self.HOUR, self.NOW, facts),
                         state_tool.quiet_lanes(self.doc["state"], self.HOUR, self.NOW))
        self.assertEqual([(item["lane"], item["text"], item["clears"], item["fields"], item["source"]) for item in self.needs()],
                         [("lane-1", "lane-1 (working) hasn't moved for 180 minutes: on the API", "lane-1's row moves",
                           {"focus": "on the API", "minutes": 180}, "lane-1's row in the record"),
                          ("lane-2", "lane-2 (working) hasn't moved for 61 minutes: on the API", "lane-2's row moves",
                           {"focus": "on the API", "minutes": 61}, "lane-2's row in the record")])

    def test_two_stops_of_one_run_are_two_stretches_with_the_row_unmoved(self) -> None:
        self.start()
        self.file(advanced=61 * 60)
        first, item = self.wait(), self.needs()[0]
        # The same stop later is the same stretch and the same item.
        for after in (0.4, 600.7):
            later = self.needs(after=after)[0]
            self.assertEqual((set(self.wait(after=after)), later["source"], later["since"]),
                             (set(first), item["source"], item["since"]))
        self.file(advanced=-1 * self.HOUR, check="lint")
        self.assert_quiet(False, after=self.HOUR + 60)
        second, again = self.wait(after=2 * self.HOUR + 60), self.needs(after=2 * self.HOUR + 60)[0]
        self.assertEqual(len(second), 1)
        self.assertEqual(set(first) & set(second), set())
        self.assertNotEqual(again["source"], item["source"])
        # So are two quiet stretches after two runs that ended.
        ended = []
        for run, end in (("r2", 5 * self.HOUR), ("r3", 2 * self.HOUR)):
            self.journal.clear()
            self.row("lane-1", 9 * self.HOUR)
            self.finish(self.start(run, 6 * self.HOUR), end)
            ended.append(set(self.wait()))
        self.assertEqual([len(tokens) for tokens in ended], [1, 1])
        self.assertEqual(ended[0] & ended[1], set())

    def test_a_lane_with_two_runs_going_is_quiet_only_when_neither_advances(self) -> None:
        self.start("r1")
        self.start("r2", key="APP-2")
        self.file("r1", advanced=2 * self.HOUR)
        self.file("r2", advanced=60, key="APP-2")
        self.assert_quiet(False)
        self.file("r2", advanced=61 * 60, key="APP-2", check="lint")
        [lane] = self.wait().values()
        self.assertEqual((lane["run"]["story"], lane["run"]["check"]), ("APP-2", "lint"))
        # One a later run of the same story took the file from is read from there.
        displaced = self.file("r1", advanced=60)
        self.journal.clear()
        self.start("r1")
        later = self.start("r3")
        self.file("r3", advanced=2 * self.HOUR, displaced=[displaced])
        self.assert_quiet(False)
        # Nor when the later run has itself stopped: the earlier one may still advance.
        self.file("r3", advanced=2 * self.HOUR, displaced=[{**displaced, "advancedAt": self.ago(3 * self.HOUR)}])
        self.assert_quiet(False)
        # That copy stopped moving when it was taken, so it can't say its run stopped: the lane isn't judged while the
        # process lives, however old the copy, and a process that is gone counts to it.
        self.finish(later, 2 * self.HOUR)
        for process, quiet in (({}, False), ({"pid": self.gone}, True)):
            with self.subTest(process=process):
                self.file("r3", advanced=2 * self.HOUR, displaced=[{**displaced, "advancedAt": self.ago(2 * self.HOUR), **process}])
                self.assert_quiet(quiet)

    def test_a_run_counts_for_its_own_lane_alone(self) -> None:
        self.row("lane-2", 2 * self.HOUR)
        self.start()
        self.file(advanced=60)
        self.assertEqual([lane["id"] for lane in self.wait().values()], ["lane-2"])
        self.assertEqual([item["lane"] for item in self.needs()], ["lane-2"])

    def test_a_lane_whose_runs_ended_in_another_order_is_judged_from_the_latest_end(self) -> None:
        first, second = self.start("r1"), self.start("r2", key="APP-2")
        self.finish(second, 90 * 60)
        self.finish(first, 60)
        self.assert_quiet(False)
        self.assert_quiet(True, after=self.HOUR)

    def test_a_live_run_whose_start_cannot_be_read_counts_as_going(self) -> None:
        self.start()
        self.file(advanced=61 * 60)
        with mock.patch.object(subprocess, "run", side_effect=OSError("no ps")):
            [unread] = self.wait().values()
        self.file(advanced=61 * 60, pidStarted=None)
        [unnamed] = self.wait().values()
        self.assertEqual((unread["run"]["check"], unnamed["run"]["check"]), ("suite", "suite"))

    def test_an_unanswered_run_with_no_file_or_an_unreadable_one_counts_from_its_start(self) -> None:
        self.start(ago=600)
        for text in (None, "{", json.dumps({"version": "lane-run/1", "run": "other", "results": []})):
            with self.subTest(text=text):
                if text is not None:
                    (self.state / "lane-runs/APP-1.json").write_text(text)
                self.assert_quiet(False)
                self.assert_quiet(True, after=self.HOUR)
        self.file(advanced=5 * self.HOUR, advancedAt="x")
        self.assert_quiet(False)

    def test_a_lane_that_is_not_at_work_is_not_judged_by_its_run(self) -> None:
        self.start()
        self.file(advanced=2 * self.HOUR)
        for state in ("idle", "blocked", "done", "waiting"):
            with self.subTest(state=state):
                self.row("lane-1", 3 * self.HOUR, state=state)
                self.assert_quiet(False)


class QuietRunWaitTests(RecordCase):
    """The real wait, over a real record, reads a lane's run."""

    def test_the_wait_reports_a_stopped_run_once_and_an_advancing_one_never(self) -> None:
        self.record.add_lanes("lane-1")
        self.record.tool("patch", "--writer", "lead", "--version", str(self.record.tool("show")["state"]["version"]), "--patch",
                         json.dumps({"planned": [{"subject": "APP-1", "title": "A story", "lane": "lane-1", "stage": "planned"}]}))
        self.record.tool("focus", "--lane=lane-1", "--text", "checking", "--state", "working", "--waiting-on=")
        self.record.tool("journal", "--writer", "lane", "--kind", "lane.run.started", "--subject", "APP-1", "--lane", "lane-1",
                         "--data", json.dumps({"run": "r1", "kind": "check", "head": HEAD, "total": 2}))
        folder = self.record.directory / "lane-runs"
        folder.mkdir()

        def advanced(ago: float) -> None:
            at = flow.utc_stamp(time.time() - ago)
            (folder / "APP-1.json").write_text(json.dumps({
                "version": "lane-run/1", "run": "r1", "story": "APP-1", "kind": "check", "head": HEAD, "pid": os.getpid(),
                "pidStarted": flow.process_started(os.getpid()), "startedAt": at, "total": 2, "done": 0, "results": [],
                "preparing": False, "waiting": None, "check": {"id": "suite", "startedAt": at}, "advancedAt": at}))
        time.sleep(0.6)  # the row has stood still past the half second the wait is given
        advanced(-60)
        code, result = self.record.wait("--quiet-seconds", "0.5")
        self.assertEqual((code, result["quietLanes"]), (state_tool.WAIT_EXPIRED_EXIT, []))
        advanced(2 * 3600)
        code, result = self.record.wait("--quiet-seconds", "3600")
        self.assertEqual([(lane["id"], lane["run"]["check"]) for lane in result["quietLanes"]], [("lane-1", "suite")])
        code, again = self.record.wait(*result["restart"])
        self.assertEqual(again["quietLanes"], [])


class DeafListenerTests(unittest.TestCase):
    """A live listener whose wait sits behind an entry it should have woken for, for longer than
    `attention.deafSeconds`, is named in "Needs you"."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.record = Record(self.folder / "state")
        while ([0] + [e["id"] for e in self.record.tool("show")["journal"]])[-1] < 10:
            self.record.tool("journal", "--kind", "decision.recorded", "--data", json.dumps({"text": "On.", "why": "A fixture."}))

    def item(self, entry: int, ago: float, *, after: int = 10, deaf: object = None) -> dict | None:
        """`deaf_listener` `ago` seconds after journal entry `entry` was written, over a live lease at `after`."""
        raw = {} if deaf is None else {"attention": {"deafSeconds": deaf}}
        c = types.SimpleNamespace(state=self.record.directory, release=ROOT, flow_raw=raw, delivery="FX-1",
                                  root=self.folder, flow_log=self.folder / "flow-log")
        doc = flow.shown_record(ROOT, self.record.directory)
        written = flow.stamp_seconds(next(e for e in doc["journal"] if e["id"] == entry)["at"])
        lease = {"pid": 4242, "after": after}
        return flow.deaf_listener(c, doc, lease, written + ago)

    def test_a_stop_heard_by_nobody_for_past_deaf_seconds_is_one_item_naming_the_entry_and_the_pid(self) -> None:
        stop = self.record.journal("candidate.stopped")
        item = self.item(stop, 200)
        self.assertEqual((item["kind"], item["who"], item["holding"]), ("listenerDeaf", "lead", False))
        self.assertIn(f"journal entry {stop} (candidate.stopped)", item["text"])
        self.assertIn("pid 4242", item["text"])
        self.assertIn("lead-wake", item["text"])
        self.assertEqual(item["since"], next(e for e in flow.shown_record(ROOT, self.record.directory)["journal"]
                                             if e["id"] == stop)["at"])
        self.assertEqual((item["fields"]["entry"], item["fields"]["pid"]), (stop, 4242))
        # Not yet past the limit, heard already, or the rule turned off: none.
        self.assertIsNone(self.item(stop, 60))
        self.assertIsNone(self.item(stop, 200, after=stop))
        self.assertIsNone(self.item(stop, 200, deaf=0))
        # The limit is configurable, and a bad value reads as the default, 120 seconds.
        self.assertIsNone(self.item(stop, 200, deaf=300))
        self.assertIsNotNone(self.item(stop, 200, deaf=150))
        for bad in (-1, 86401, "soon", True, 1.5):
            with self.subTest(bad=bad):
                self.assertIsNotNone(self.item(stop, 121, deaf=bad))
                self.assertIsNone(self.item(stop, 119, deaf=bad))
        # With two stops unheard it names the first, the one the listener missed first.
        later = self.record.journal("candidate.stopped")
        item = self.item(stop, 200)
        self.assertEqual((item["fields"]["entry"], item["since"]), (stop, next(
            e for e in flow.shown_record(ROOT, self.record.directory)["journal"] if e["id"] == stop)["at"]))
        self.assertGreater(later, stop)

    def test_an_entry_no_wait_wakes_for_or_a_pause_names_no_listener(self) -> None:
        decision = self.record.tool("journal", "--kind", "decision.recorded",
                                    "--data", json.dumps({"text": "On.", "why": "A fixture."}))["entry"]["id"]
        self.assertIsNone(self.item(decision, 200))
        paused = self.record.journal("candidate.stopped", reason="check_failed", detail="Paused.", requeued=True)
        self.assertIsNone(self.item(paused, 200))

    def test_with_no_live_lease_there_is_none(self) -> None:
        stop = self.record.journal("candidate.stopped")
        c = types.SimpleNamespace(state=self.record.directory, release=ROOT, flow_raw={}, delivery="FX-1",
                                  root=self.folder, flow_log=self.folder / "flow-log")
        doc = flow.shown_record(ROOT, self.record.directory)
        self.assertIsNone(flow.deaf_listener(c, doc, None, time.time() + 1000))
        self.assertEqual(flow.attention_needs(c, doc), [])
        self.assertIsNotNone(stop)


class ListenerWordsTests(unittest.TestCase):
    """What the lead commands print about the listener: the one-shot command on every host, never an offer of --follow,
    a running follow listener named as one that keeps listening, and one whose wakes reach nobody named as that."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.record = Record(folder / "state")
        self.record.add_lanes("lane-1")
        self.c = types.SimpleNamespace(state=folder / "state", release=ROOT, root=folder, delivery="FX-1",
                                       flow_log=folder / "flow-log")

    def lines(self, session: str | None) -> str:
        env = host_env(session)
        with mock.patch.dict(os.environ, env, clear=True):
            return "\n".join(flow.listener_lines(self.c))

    def test_every_host_is_given_the_one_shot_command_and_none_is_offered_follow(self) -> None:
        for session in (None, "session-1"):
            with self.subTest(session=session):
                out = self.lines(session)
                self.assertIn("The lead's wake: lane-1 (working), and no lead-wait is listening.", out)
                self.assertIn("as the host's own background command, not with a shell `&`, which the host does not track", out)
                self.assertRegex(out, r"\n  .+ --delivery FX-1 lead-wait --after \d+ --output ")
                self.assertNotIn("--follow", out)

    def hook_words(self, session: str | None) -> tuple[str, str]:
        """lead.may-stop's reason and delivery.orient's context for this record's lead, with or without the session
        variable."""
        env = host_env(session)
        self.c.flow_raw = {"hooks": {"lead.may-stop": "enforce"}}
        seat = types.SimpleNamespace(role="lead", configs=[self.c], doubted=False)
        doc = flow.shown_record(ROOT, self.c.state)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(flow, "seat_of", lambda payload: seat), \
                mock.patch.object(flow, "as_lead", lambda c: None), mock.patch.object(flow, "record_of", lambda c: doc), \
                mock.patch.object(flow, "needs_count", lambda c: "0 items"), \
                mock.patch.object(flow, "live_view_to_open", lambda c: None):
            reason = flow.lead_may_stop({"cwd": str(self.c.root), "stop_hook_active": True})["reason"]
            return reason, flow.orientation(seat)

    def test_the_stop_hook_and_the_orientation_never_offer_follow(self) -> None:
        for session in (None, "session-1"):
            with self.subTest(session=session):
                reason, context = self.hook_words(session)
                self.assertIn("as the host's own background command, not with a shell `&`", reason)
                self.assertRegex(context, r"start this in the background before you end your turn: .+ lead-wait --after ")
                self.assertNotIn("--follow", reason + context)

    def test_a_follow_listener_nobody_hears_is_named_with_the_one_shot_that_replaces_it(self) -> None:
        now = time.time()
        for host in ({"host": "claude-code"}, {}):
            (self.c.state / "lead-wait.json").write_text(json.dumps(
                {"pid": os.getpid(), "startedAt": flow.utc_stamp(now), "updatedAt": flow.utc_stamp(now), "after": 2,
                 "checkout": "/lead", "follow": True, **host}))
            why = ("its host reports a background command only when it ends" if host else
                   "its lease doesn't say which host started it")
            for reader in (None, "session-1"):
                with self.subTest(host=host, reader=reader):
                    out, (reason, context) = self.lines(reader), self.hook_words(reader)
                    with mock.patch.dict(os.environ, host_env(reader), clear=True):
                        status = flow.listener_words(self.c)
                    for words in (out, reason, context, status):
                        self.assertIn(f"lead-wait --follow (pid {os.getpid()}) runs, but its wakes may reach nobody: {why}",
                                      words)
                    for words in (out, reason, context):
                        self.assertRegex(words, r"--delivery FX-1 lead-wait --after \d+ --output ")
                        self.assertNotIn("is listening (pid", words)
                    self.assertIn("the lead isn't listening", status)

    def test_the_orientation_names_a_running_follow_listener(self) -> None:
        now = time.time()
        for follow in (True, False):
            with self.subTest(follow=follow):
                (self.c.state / "lead-wait.json").write_text(json.dumps(
                    {"pid": os.getpid(), "startedAt": flow.utc_stamp(now), "updatedAt": flow.utc_stamp(now), "after": 2,
                     "checkout": "/lead", "follow": follow, "host": None}))
                seat = types.SimpleNamespace(role="lead", configs=[self.c], doubted=False)
                doc = flow.shown_record(ROOT, self.c.state)
                with mock.patch.object(flow, "as_lead", lambda c: None), mock.patch.object(flow, "record_of", lambda c: doc), \
                        mock.patch.object(flow, "needs_count", lambda c: "0 items"), \
                        mock.patch.object(flow, "live_view_to_open", lambda c: None):
                    context = flow.orientation(seat)
                line = f"- lead-wait: listening (pid {os.getpid()})"
                self.assertIn(line + ("; it keeps listening across wakes, and lead-wake reads each one" if follow else "\n"),
                              context + "\n")

    def test_a_running_follow_listener_is_named_as_one_that_keeps_listening(self) -> None:
        now = time.time()
        for follow, words in ((True, "lead-wait --follow is listening"), (False, "lead-wait is listening")):
            with self.subTest(follow=follow):
                (self.c.state / "lead-wait.json").write_text(json.dumps(
                    {"pid": os.getpid(), "startedAt": flow.utc_stamp(now), "updatedAt": flow.utc_stamp(now), "after": 2,
                     "checkout": "/lead", "follow": follow, "host": None}))
                out = self.lines("session-1")
                self.assertIn(f"{words} (pid {os.getpid()}, after journal entry 2)", out)
                self.assertIn("lead-wake", out)


class StopHoldTests(unittest.TestCase):
    """lead.may-stop holds a stop when the listener can't tell this session, or when a wake is unread; the status line
    says the same. In this process, on the Record fixture, with the journalling of hook.held recorded, not run."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.record = Record(folder / "state")
        self.record.add_lanes("lane-1")
        self.c = types.SimpleNamespace(state=folder / "state", release=ROOT, root=folder, delivery="FX-1",
                                       flow_log=folder / "flow-log")
        self.log = self.c.flow_log / "FX-1.wakes.jsonl"
        self.at = time.time()

    def lease(self, **fields) -> None:
        (self.c.state / "lead-wait.json").write_text(json.dumps(
            {"pid": os.getpid(), "startedAt": flow.utc_stamp(self.at), "updatedAt": flow.utc_stamp(self.at), "after": 0,
             "checkout": "/lead", "follow": True, "host": None, **fields}))

    def parent(self, **fields) -> dict:
        return {"pid": os.getppid(), "started": flow.process_started(os.getppid()), **fields}

    def stop(self, session: str | None = "session-1", mode: str = "enforce", active: bool = False,
             configs: list | None = None) -> tuple[dict, list[dict]]:
        """The hook's verdict for this lead's stop with payload session `session`, and the hook.held data it
        journalled."""
        journalled = []

        def run(argv, **_):
            journalled.append(json.loads(argv[argv.index("--data") + 1]))
            return subprocess.CompletedProcess(argv, 0, "", "")

        for c in configs or [self.c]:
            c.flow_raw = {"hooks": {"lead.may-stop": mode}}
        seat = types.SimpleNamespace(role="lead", configs=configs or [self.c], doubted=False)
        payload = {"cwd": str(self.c.root), "stop_hook_active": active, **({"session_id": session} if session else {})}
        with mock.patch.object(flow, "seat_of", lambda payload: seat), mock.patch.object(flow, "as_lead", lambda c: None), \
                mock.patch.object(flow, "record_of", lambda c: flow.shown_record(ROOT, c.state)), \
                mock.patch.object(flow, "run", run):
            return flow.lead_may_stop(payload), journalled

    def test_a_wait_running_detached_holds_the_stop_saying_so_and_how_to_start_one(self) -> None:
        self.lease(parent={"pid": _dead_pid(), "started": "Thu Jan  1 00:00:00 1970"}, session="session-1")
        verdict, journalled = self.stop()
        self.assertEqual(verdict["verdict"], "block", verdict)
        self.assertIn(f"Delivery FX-1: the lead isn't listening: lead-wait pid {os.getpid()} runs detached, its starting "
                      "process gone, so no wake reaches this session, while lane-1 (working).", verdict["reason"])
        self.assertRegex(verdict["reason"], r"not with a shell `&`.*--delivery FX-1 lead-wait --after \d+ --output ")
        self.assertEqual(journalled, [{"hook": "lead.may-stop", "verdict": "block", "lanes": ["lane-1"], "pieces": []}])
        # The status line says nobody listens, as for a dead pid.
        self.assertIn("the lead isn't listening: no lead-wait runs while lane-1 (working)", flow.listener_words(self.c))

    def test_a_detached_listener_ends_itself_at_its_first_check_and_removes_its_lease(self) -> None:
        for follow in (True, False):
            with self.subTest(follow=follow):
                output = self.c.flow_log / "FX-1.wait.json"
                output.parent.mkdir(exist_ok=True)
                inner = Inner(output, 0, _result("event", 1), ticks=5)
                listener = flow.Listener(lambda words: inner, ["--after", "0"], output=output, log=self.log,
                                         follow=follow, after=0, ended=lambda: True, say=lambda *a, **k: None)
                code = flow.hold_lease(self.c.state, listener, after=0, checkout=Path("/lead"), follow=follow,
                                       every=0.01)
                self.assertEqual((code, inner.ticks, inner.terminated), (0, 4, True))
                self.assertFalse((self.c.state / "lead-wait.json").exists(), "the lease outlived its listener")
                self.assertEqual(flow.read_wakes(self.log), [], "a stopped wait was logged as a wake")
        # A one-shot wait that fails once nobody needs it, its record gone with the close, ends quietly too.
        output = self.c.flow_log / "FX-1.wait.json"
        inner = Inner(output, 1, None)
        listener = flow.Listener(lambda words: inner, ["--after", "0"], output=output, log=self.log, follow=False,
                                 after=0, ended=lambda: True, say=lambda *a, **k: None)
        self.assertEqual(flow.hold_lease(self.c.state, listener, after=0, checkout=Path("/lead"), every=0.01), 0)
        self.assertEqual(flow.read_wakes(self.log), [], "a failure nobody needed was logged as a wake")

    def test_a_live_listener_of_this_session_allows_and_another_sessions_holds_naming_its_pid(self) -> None:
        self.lease(parent=self.parent(), session="session-1")
        self.assertEqual(self.stop()[0], {"verdict": "allow"})
        verdict, _ = self.stop("session-2")
        self.assertEqual(verdict["verdict"], "block")
        self.assertIn(f"lead-wait pid {os.getpid()} listens for another session, not this one, while lane-1 (working)",
                      verdict["reason"])

    def test_a_follow_listener_claude_code_started_holds_the_stop_of_its_own_session(self) -> None:
        self.lease(parent=self.parent(), session="session-1", host="claude-code")
        verdict, journalled = self.stop()
        self.assertEqual(verdict["verdict"], "block")
        self.assertIn(f"the lead isn't listening: lead-wait --follow (pid {os.getpid()}) runs, but its wakes may reach "
                      "nobody", verdict["reason"])
        self.assertIn("while lane-1 (working)", verdict["reason"])
        self.assertEqual(len(journalled), 1)

    def test_with_either_session_unknown_or_neither_new_field_it_is_judged_by_pid_and_parent(self) -> None:
        for fields, session in (({"parent": self.parent()}, "session-2"), ({"parent": self.parent(), "session": "s"}, None),
                                ({}, "session-2")):
            with self.subTest(fields=list(fields), session=session):
                self.lease(**fields)
                self.assertEqual(self.stop(session)[0], {"verdict": "allow"})
        self.lease(pid=_dead_pid())
        self.assertEqual(self.stop()[0]["verdict"], "block")

    def test_an_unread_wake_holds_and_shows_until_lead_wake_reads_it(self) -> None:
        self.lease(parent=self.parent(), session="session-1")
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        for mode, verdict in (("enforce", "block"), ("warn", "warn")):
            with self.subTest(mode=mode):
                found, journalled = self.stop(mode=mode)
                self.assertEqual(found["verdict"], verdict)
                self.assertEqual(found["reason"], "Delivery FX-1: 1 unread wake, the latest wake 1 (event), not read: "
                                 f"read them with {flow.flow_command()} --delivery FX-1 lead-wake before you stop.")
                self.assertEqual(len(journalled), 1)
        self.assertEqual(flow.listener_words(self.c), "; 1 unread wake, the latest wake 1 (event): lead-wake reads them")
        with mock.patch.object(flow, "cfg", lambda: self.c), contextlib.redirect_stdout(io.StringIO()):
            flow.lead_wake(types.SimpleNamespace(json=False))
        self.assertEqual(self.stop()[0], {"verdict": "allow"})
        self.assertEqual(flow.listener_words(self.c), "")

    def test_an_unread_wake_holds_with_nothing_left_to_listen_for_and_two_are_counted_with_the_latest_named(self) -> None:
        self.record.lane_state("lane-1", "idle")
        self.assertEqual(self.stop()[0], {"verdict": "allow"})
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        flow.log_wake(self.log, _result("pressure", 3, pressure=[{"signal": "load", "value": 9, "limit": 8}]))
        verdict, journalled = self.stop()
        self.assertEqual(verdict["verdict"], "block")
        self.assertIn("2 unread wakes, the latest wake 2 (pressure), not read", verdict["reason"])
        self.assertNotIn("isn't listening", verdict["reason"])
        self.assertEqual(journalled, [{"hook": "lead.may-stop", "verdict": "block", "lanes": [], "pieces": []}])
        self.assertEqual(flow.listener_words(self.c), "; 2 unread wakes, the latest wake 2 (pressure): lead-wake reads them")

    def test_an_unread_failed_wait_is_named_as_one(self) -> None:
        self.lease(parent=self.parent(), session="session-1")
        flow.log_wake(self.log, {"ok": False, "code": "wait_unreadable", "error": "no result"})
        self.assertIn("1 unread wake, the latest wake 1 (a failed wait), not read", self.stop()[0]["reason"])
        self.assertEqual(flow.listener_words(self.c), "; 1 unread wake, the latest wake 1 (a failed wait): lead-wake reads them")

    def test_the_hook_reads_the_wake_log_once_and_a_wake_after_it_holds_the_next_stop(self) -> None:
        self.lease(parent=self.parent(), session="session-1")
        reads = []
        real = flow.read_wakes

        def read(path):
            reads.append(path)
            found = real(path)
            if len(reads) == 1:  # a wake that lands while the hook runs
                self.log.parent.mkdir(exist_ok=True)
                with open(self.log, "a") as log:
                    log.write(json.dumps({"wake": 1, **_result("event", 4, events=[_event(4)])}) + "\n")
            return found

        with mock.patch.object(flow, "read_wakes", read):
            self.assertEqual(self.stop()[0], {"verdict": "allow"})
        self.assertEqual(reads, [self.log])
        self.assertEqual(self.stop()[0]["verdict"], "block")

    def test_a_second_stop_journals_nothing_off_says_nothing_and_shared_deliveries_warn_naming_each(self) -> None:
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        verdict, journalled = self.stop(active=True)
        self.assertEqual((verdict["verdict"], journalled), ("block", []))
        self.assertEqual(self.stop(mode="off"), ({"verdict": "allow"}, []))
        other = types.SimpleNamespace(**{**vars(self.c), "delivery": "FX-2"})
        verdict, journalled = self.stop(configs=[self.c, other])
        self.assertEqual(verdict["verdict"], "warn")
        self.assertIn("2 open deliveries share this checkout (FX-1, FX-2)", verdict["reason"])
        self.assertIn("Delivery FX-1: 1 unread wake", verdict["reason"])
        self.assertIn("Delivery FX-2: the lead isn't listening", verdict["reason"])
        self.assertNotIn("Delivery FX-2: 1 unread wake", verdict["reason"])
        self.assertEqual(len(journalled), 2)


class LeadWakeTests(FollowCase):
    """`lead-wake` prints the wakes not yet read, oldest first, and marks them read."""

    def run_wake(self, *words: str) -> str:
        Record(self.state) if not (self.state / "state.json").exists() else None
        c = types.SimpleNamespace(state=self.state, release=ROOT, root=self.folder, delivery="FX-1",
                                  flow_log=self.folder / "flow-log")
        out = io.StringIO()
        with mock.patch.object(flow, "cfg", lambda: c), contextlib.redirect_stdout(out):
            flow.lead_wake(types.SimpleNamespace(json="--json" in words))
        return out.getvalue()

    def test_two_unread_wakes_print_in_order_and_are_marked_read(self) -> None:
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        flow.log_wake(self.log, _result("pressure", 3, pressure=[{"signal": "disk", "value": 1, "limit": 2}]))
        out = self.run_wake()
        self.assertLess(out.index("Wake 1 (event)"), out.index("Wake 2 (pressure)"))
        self.assertIn("- entry 3, blocker.recorded: entry 3", out)
        self.assertIn("- machine pressure: disk at 1, limit 2", out)
        self.assertEqual(json.loads((self.folder / "flow-log/FX-1.wakes.read").read_text()), {"read": 2})
        self.assertIn("No wake is unread.", self.run_wake())
        self.assertEqual(json.loads(self.run_wake("--json")), [])
        flow.log_wake(self.log, _result("event", 4, events=[_event(4)]))
        self.assertEqual([wake["wake"] for wake in json.loads(self.run_wake("--json"))], [3])

    def test_a_listener_that_ended_itself_is_shown_with_the_lead_wait_to_start(self) -> None:
        Record(self.state).add_lanes("lane-1")
        flow.log_wake(self.log, {"ok": False, "code": "listener_ended",
                                 "error": "the process that started it, pid 77, is gone"})
        out = self.run_wake().splitlines()
        self.assertEqual(out[0], "Wake 1: the listener ended itself: the process that started it, pid 77, is gone")
        self.assertTrue(out[-1].startswith("Start the next lead-wait: "), out)

    def test_after_a_one_shot_wake_it_names_the_exact_lead_wait_to_start_next(self) -> None:
        Record(self.state).add_lanes("lane-1")
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        c = types.SimpleNamespace(state=self.state, release=ROOT, root=self.folder, delivery="FX-1",
                                  flow_log=self.folder / "flow-log")
        out = self.run_wake().splitlines()
        with mock.patch.object(flow, "cfg", lambda: c):
            command = flow.lead_wait_command(c, flow.shown_record(ROOT, self.state))
        self.assertEqual(out[-1], f"Start the next lead-wait: {command}")
        self.assertIn("lead-wait --after ", command)
        self.assertIn(" --output ", command)


class UnreadWakeItemTests(FollowCase):
    """An unread wake's "Needs you" item ages from when the oldest unread wake was logged, whatever listens."""

    NOW = 1_800_000_000.0

    def setUp(self) -> None:
        super().setUp()
        Record(self.state).add_lanes("lane-1")
        self.c = types.SimpleNamespace(state=self.state, release=ROOT, root=self.folder, delivery="FX-1", flow_raw={},
                                       flow_log=self.folder / "flow-log")

    def since(self) -> float | None:
        return flow.stamp_seconds(flow.unread_since(self.c, flow.unread_wakes(self.c)))

    def test_a_logged_wake_says_when(self) -> None:
        before = time.time()
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]))
        [wake] = self.wakes()
        self.assertTrue(before - 1 <= flow.stamp_seconds(wake["at"]) <= time.time() + 1, wake)

    def test_it_ages_from_the_oldest_unread_wake_and_reading_starts_the_next_afresh(self) -> None:
        for ago in (7200, 60):
            flow.log_wake(self.log, _result("event", 3, events=[_event(3)]), at=self.NOW - ago)
        self.assertEqual(self.since(), self.NOW - 7200)
        with mock.patch.object(flow, "cfg", lambda: self.c), contextlib.redirect_stdout(io.StringIO()):
            flow.lead_wake(types.SimpleNamespace(json=False))
        self.assertEqual(flow.unread_wakes(self.c), [])
        flow.log_wake(self.log, _result("event", 4, events=[_event(4)]), at=self.NOW)
        self.assertEqual(self.since(), self.NOW)

    def test_wakes_an_earlier_release_logged_without_a_time_age_from_the_first_that_has_one_or_the_logs_last_write(self) -> None:
        self.log.write_text(json.dumps({"wake": 1, **_result("event", 3, events=[_event(3)])}) + "\n")
        os.utime(self.log, (self.NOW - 500, self.NOW - 500))
        self.assertEqual(self.since(), self.NOW - 500)
        flow.log_wake(self.log, _result("event", 4, events=[_event(4)]), at=self.NOW - 400)
        flow.log_wake(self.log, _result("event", 5, events=[_event(5)]), at=self.NOW - 300)
        self.assertEqual(self.since(), self.NOW - 400)

    def test_needs_you_marks_it_overdue_for_the_operator_while_a_lease_is_live_until_lead_wake(self) -> None:
        now = float(int(time.time()))  # a whole second, which a stamp holds exactly, so the age is exact too
        (self.state / "lead-wait.json").write_text(json.dumps(
            {"pid": os.getpid(), "updatedAt": flow.utc_stamp(now), "after": 9, "follow": False, "host": "claude-code"}))
        flow.log_wake(self.log, _result("event", 3, events=[_event(3)]), at=now - 1900)
        self.assertIsNotNone(flow.lead_listener(self.state))

        def listed() -> list[dict]:
            doc = flow.shown_record(ROOT, self.state)
            return [item for item in flow.mark_overdue(flow.wake_needs(self.c, doc["state"], frozenset()), now,
                                                       flow.attention_limits(self.c)) if item["kind"] == "listener"]
        [item] = listed()
        self.assertEqual((item["who"], item["holding"], item["overdue"]),
                         ("lead", False, {"level": "operator", "seconds": 1900, "limit": 1800}))
        self.assertIn("wake 1", item["text"])
        self.c.flow_raw = {"attention": {"unreadWakeSeconds": 0}}
        self.assertNotIn("overdue", listed()[0])
        with mock.patch.object(flow, "cfg", lambda: self.c), contextlib.redirect_stdout(io.StringIO()):
            flow.lead_wake(types.SimpleNamespace(json=False))
        self.assertEqual(listed(), [])

    def test_a_follow_listener_nobody_hears_leaves_the_not_listening_item_beside_the_unread_wakes(self) -> None:
        now = time.time()
        for host, count in (("claude-code", 1), (None, 0)):
            with self.subTest(host=host):
                (self.state / "lead-wait.json").write_text(json.dumps(
                    {"pid": os.getpid(), "updatedAt": flow.utc_stamp(now), "after": 9, "follow": True, "host": host}))
                items = flow.wake_needs(self.c, flow.shown_record(ROOT, self.state)["state"], frozenset())
                self.assertEqual([item["source"] for item in items], ["lead-wait.json in the record"] * count)


class FollowDocsTests(unittest.TestCase):
    """The guide and the skills say which form Claude Code uses, and nothing offers --follow there."""

    def words(self, path: Path) -> str:
        return " ".join(path.read_text(encoding="utf-8").split())

    def test_the_guide_the_skills_and_the_configuration_say_it(self) -> None:
        guide = self.words(GUIDE)
        for phrase in ("A host that sets `CLAUDECODE` or `CLAUDE_CODE_SESSION_ID` uses the one-shot form",
                       "a background `Bash` command reports only its end, `Monitor` passes each line on but ends its command "
                       "after at most 30 minutes, and nothing tells the tool which of them started it",
                       "`lead-wait --follow` refuses there, before it changes anything",
                       "The lease's `host`",
                       "A follow lease with no `host`, from an earlier release, counts as no listener"):
            self.assertIn(phrase, guide)
        skills = ROOT / "skills"
        self.assertIn("Where the host sets `CLAUDECODE` or `CLAUDE_CODE_SESSION_ID` it refuses `--follow`",
                      self.words(skills / "run-delivery/SKILL.md"))
        self.assertIn("That is the one-shot form. `lead-wait --follow` refuses on a host that sets `CLAUDECODE`",
                      self.words(skills / "orchestrate-work/SKILL.md"))
        config = self.words(skills / "run-delivery/references/config.md")
        self.assertIn('"unreadWakeSeconds": 1800', config)
        self.assertIn("On Claude Code, use the one-shot form", config)

    def test_no_skill_offers_follow_to_a_host_by_its_running_lines(self) -> None:
        withdrawn = ("add --follow", "suits a host that passes", "passes a running background command's lines to the session",
                     "whose every output line reaches you", "in-host proof", "the proven host")
        for path in sorted((ROOT / "skills").rglob("*")):
            if path.suffix in (".md", ".py", ".json") and "__pycache__" not in path.parts:
                said = self.words(path)
                self.assertEqual([phrase for phrase in withdrawn if phrase in said], [], path)


class TargetQuietTests(unittest.TestCase):
    """`lead-wait --target-quiet SECONDS` sets the record's settle window, and the wait itself never sees the option."""

    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("run_delivery_for_target_quiet",
                                                      ROOT / "skills/run-delivery/scripts/run_delivery.py")
        cls.flow = importlib.util.module_from_spec(spec)
        previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(cls.flow)
        finally:
            sys.dont_write_bytecode = previous

    def test_the_option_is_taken_out_of_the_waits_arguments_in_either_spelling(self) -> None:
        taken = self.flow.target_quiet_argument
        self.assertEqual(taken(["--after", "3", "--target-quiet", "5", "--poll", "1"]), (5.0, ["--after", "3", "--poll", "1"]))
        self.assertEqual(taken(["--target-quiet=0.5"]), (0.5, []))
        self.assertEqual(taken(["--target-quiet", "0"]), (0.0, []))
        self.assertEqual(taken(["--after", "3"]), (None, ["--after", "3"]))
        for bad in (["--target-quiet", "-1"], ["--target-quiet", "soon"], ["--target-quiet=inf"], ["--target-quiet=nan"],
                    ["--target-quiet"]):
            with self.subTest(argv=bad), self.assertRaises(self.flow.Stop):
                taken(bad)

    def test_lead_wait_keeps_the_window_in_the_record_and_starts_the_wait_without_it(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state"
            Record(state)
            c = types.SimpleNamespace(state=state, release=ROOT, root=Path(folder), delivery="FX-1",
                                      flow_log=Path(folder) / "out")
            started = []
            with mock.patch.object(self.flow, "cfg", lambda: c), mock.patch.object(self.flow, "record_session", lambda *a: None), \
                    mock.patch.object(self.flow, "wait_output", lambda _: Path(folder) / "out/wait.json"), \
                    mock.patch.object(self.flow.subprocess, "Popen", lambda argv, **_: started.append(argv)), \
                    mock.patch.object(self.flow, "swap_in_use", lambda state: None), \
                    mock.patch.object(self.flow, "hold_lease", lambda *a, **k: 0), self.assertRaises(SystemExit):
                self.flow.lead_wait(types.SimpleNamespace(wait_args=["--after", "1", "--target-quiet", "5"]))
            self.assertEqual(self.flow.target_quiet_seconds(state), 5)
            [argv] = started
            self.assertNotIn("--target-quiet", " ".join(argv))
            self.assertIn("--after", argv)


class WakeGraceTests(FollowCase):
    """A one-shot lead-wait that drops its lease because it woke leaves a dated mark; for leadWait.graceSeconds after
    it, unless a lease is written first, the views count the lead as listening while it starts the next wait. The stop
    hook ignores the mark."""

    def setUp(self) -> None:
        super().setUp()
        self.record = Record(self.state)
        self.record.add_lanes("lane-1")
        self.c = types.SimpleNamespace(state=self.state, release=ROOT, root=self.folder, delivery="FX-1",
                                       flow_log=self.folder / "flow-log", flow_raw={})

    def mark(self, at: float | str) -> None:
        stamp = flow.utc_stamp(at) if isinstance(at, (int, float)) else at
        (self.state / "lead-woke.json").write_text(json.dumps({"pid": os.getpid(), "at": stamp}))

    def test_the_mark_is_the_named_file_and_the_grace_is_two_minutes_unless_configured(self) -> None:
        self.assertEqual((flow.LEAD_WAIT_WOKE, flow.LEAD_WAIT_GRACE_SECONDS), ("lead-woke.json", 120))
        self.assertEqual(flow.listener_grace_seconds(self.c), 120.0)
        for value, seconds in ((30, 30.0), (0, 0.0), (2.5, 2.5), (-1, 120.0), (True, 120.0), ("60", 120.0),
                               (float("inf"), 120.0), (None, 120.0)):
            with self.subTest(value=value):
                self.c.flow_raw = {"leadWait": {"graceSeconds": value}}
                self.assertEqual(flow.listener_grace_seconds(self.c), seconds)
        self.c.flow_raw = {"leadWait": "soon"}
        self.assertEqual(flow.listener_grace_seconds(self.c), 120.0)

    def test_a_one_shot_wake_leaves_the_mark_as_it_drops_its_lease_stamped_by_its_clock(self) -> None:
        code = self.listen([(0, _result("event", 1, events=[_event(1)]))], follow=False, clock=lambda: 1000.0)
        self.assertEqual(code, 0)
        self.assert_no_lease()
        mark = json.loads((self.state / "lead-woke.json").read_text())
        self.assertEqual(mark, {"pid": os.getpid(), "at": flow.utc_stamp(1000.0)})
        # A quiet lane's expiry is a wake too.
        (self.state / "lead-woke.json").unlink()
        self.listen([(3, _result("expired", 1, quietLanes=[{"id": "lane-1"}]))], follow=False)
        self.assertTrue((self.state / "lead-woke.json").exists(), "a quiet lane's wake left no mark")

    def test_a_timeout_a_stop_a_failure_or_a_follow_listener_leaves_no_mark(self) -> None:
        cases = {"an expiry with nothing to say": ([(3, _result("expired", 0))], False),
                 "a stop by signal": ([STOP], False),
                 "a failed wait": ([(1, {"ok": False, "code": "journal_invalid", "error": "bad"})], False),
                 "a follow listener's wakes, then its stop": ([(0, _result("event", 1, events=[_event(1)])), STOP], True)}
        for name, (steps, follow) in cases.items():
            with self.subTest(name):
                self.listen(steps, follow=follow)
                self.assert_no_lease()
                self.assertFalse((self.state / "lead-woke.json").exists(), f"{name} left a wake's mark")

    def test_a_fresh_mark_counts_as_listening_until_the_grace_passes(self) -> None:
        now = time.time()
        self.assertIn("the lead isn't listening", flow.listener_words(self.c))
        self.mark(now - 10)
        self.assertTrue(flow.woke_recently(self.c))
        self.assertEqual(flow.listener_words(self.c), "")
        self.mark(now - 121)
        self.assertFalse(flow.woke_recently(self.c))
        self.assertEqual(flow.listener_words(self.c),
                         "; the lead isn't listening: no lead-wait runs while lane-1 (working)")
        # On the boundary, to the second, on an injected clock; and a configured grace.
        self.mark(1000.0)
        self.assertTrue(flow.woke_recently(self.c, 1119.5))
        self.assertFalse(flow.woke_recently(self.c, 1120.0))
        self.c.flow_raw = {"leadWait": {"graceSeconds": 5}}
        self.assertTrue(flow.woke_recently(self.c, 1004.9))
        self.assertFalse(flow.woke_recently(self.c, 1005.0))

    def test_the_grace_keeps_the_unread_wakes_on_the_status_line(self) -> None:
        # The wake that started the grace is usually unread: the grace drops only the "isn't listening" clause.
        self.c.flow_log.mkdir(exist_ok=True)
        (self.c.flow_log / "FX-1.wakes.jsonl").write_text(json.dumps({"wake": 1, "ok": True, "woke": "event"}) + "\n")
        self.mark(time.time() - 10)
        self.assertEqual(flow.listener_words(self.c), "; 1 unread wake, the latest wake 1 (event): lead-wake reads them")

    def test_a_wake_as_the_record_goes_leaves_no_mark_and_raises_nothing(self) -> None:
        gone = self.folder / "gone"
        flow.write_woke(gone, 1000.0)
        self.assertFalse(gone.exists())

    def test_a_lease_written_inside_the_grace_clears_the_mark_so_a_later_drop_has_none(self) -> None:
        self.mark(time.time() - 5)
        flow.write_lease(self.state, {"pid": os.getpid(), "updatedAt": flow.utc_stamp(time.time())})
        self.assertFalse((self.state / "lead-woke.json").exists())
        self.assertFalse(flow.woke_recently(self.c))
        # That lease listens; once it goes without a wake, nothing is left to count as listening.
        self.assertEqual(flow.listener_words(self.c), "")
        (self.state / "lead-wait.json").unlink()
        self.assertIn("the lead isn't listening", flow.listener_words(self.c))

    def test_a_mark_in_the_future_or_malformed_is_ignored(self) -> None:
        now = time.time()
        for name, text in {"in the future": json.dumps({"at": flow.utc_stamp(now + 30)}), "not json": "{",
                           "a list": "[]", "no stamp": json.dumps({"pid": 1}), "a bad stamp": json.dumps({"at": "soon"})}.items():
            with self.subTest(name):
                (self.state / "lead-woke.json").write_text(text)
                self.assertFalse(flow.woke_recently(self.c, now))
                self.assertIn("the lead isn't listening", flow.listener_words(self.c))

    def test_the_guide_and_the_configuration_reference_say_the_grace(self) -> None:
        guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
        for phrase in ("A one-shot `lead-wait` that ends on a wake leaves a mark in the record as it drops its lease, "
                       "`<state>/lead-woke.json`, stamped when it woke.",
                       "For `leadWait.graceSeconds` after that stamp, 120 seconds by default, the status line and \"Needs "
                       "you\" count the lead as listening while it reads the wake and starts the next wait",
                       "a lease written in that time removes the mark, so a later wake starts a fresh grace",
                       "A wait that ended on its timeout, failed or was stopped leaves no mark, and the item shows at once.",
                       "The `lead.may-stop` hook ignores the mark"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, guide)
        config = " ".join((ROOT / "skills/run-delivery/references/config.md").read_text(encoding="utf-8").split())
        self.assertIn('"leadWait": { "graceSeconds": 120 }, // optional: how long after a one-shot lead-wait wakes the '
                      "views still // count the lead as listening, until its next lease (default 120)", config)

    def test_the_stop_hook_holds_the_stop_whatever_the_mark_says(self) -> None:
        self.c.flow_raw = {"hooks": {"lead.may-stop": "enforce"}}
        seat = types.SimpleNamespace(role="lead", configs=[self.c], doubted=False)
        doc = flow.shown_record(ROOT, self.c.state)
        verdicts = []
        for mark in (None, time.time() - 5):
            if mark is not None:
                self.mark(mark)
            with mock.patch.object(flow, "seat_of", lambda payload: seat), mock.patch.object(flow, "as_lead", lambda c: None), \
                    mock.patch.object(flow, "record_of", lambda c: doc):
                verdicts.append(flow.lead_may_stop({"cwd": str(self.c.root), "stop_hook_active": True}))
        self.assertTrue(flow.woke_recently(self.c))
        self.assertEqual(verdicts[0]["verdict"], "block")
        self.assertEqual(verdicts[1], verdicts[0], "the wake's mark changed the stop hook's verdict")


if __name__ == "__main__":
    unittest.main()
