#!/usr/bin/env python3
r"""Run the corpus test suite across worker processes, with the same verdict as ``unittest discover``.

Tests are discovered as ``unittest discover`` finds them, then split into
units of at most ``--chunk`` tests of one class. A class with its own
``setUpClass``/``tearDownClass`` is one unit, and a module with its own
``setUpModule``/``tearDownModule`` or ``load_tests``, or that marks itself
``RUN_SERIALLY = True``, is one unit, loaded as discover loads it, so no
fixture runs more often than under discover and every test is the one
discover built. A module that skips itself as it is imported counts as one
skipped test, as under discover. A test class imported into a module that
has module fixtures runs again inside that module's unit, wherever the class
is defined. A
class that sets ``run_serially = True``, or a module marked ``RUN_SERIALLY``,
runs alone: no other worker is running while it does. A class that sets
``run_quietly = True``, or a module marked ``RUN_QUIETLY``, needs a quiet
machine rather than an empty one: while one of its units runs, at most
``--quiet-workers`` units run in all. The quiet units start first, and the
others fill in as they finish. A quiet module still splits into a unit per
class. Every unit runs in its
own process, so a crash or a hang ends that unit only; the run then fails,
naming it. On macOS a worker's ``PATH`` starts with git's own programs, since
``/usr/bin/git`` looks them up again on every call. With ``--timings-from``,
the slowest units start first. Without it, the units that cannot be split
start before the chunks: the long units are among them, and the chunks, a few
tests each, fill the workers evenly at the end.

A unit that runs longer than ``--unit-timeout`` seconds is stopped with its
whole process group, as an interrupt stops it, and reported as timed out with
its tests named; the rest of the run carries on and the run fails. The limit
defaults to five times the slowest unit an earlier ``--timings-from`` file
records, at least 300 seconds, or to 1800 seconds without one or when it
records none of the current tests; 0 sets none. Only the unit's own process
group is stopped: a child a test moved into a session of its own is not.

    .venv/bin/python scripts/run-tests.py                 # cores / 2 workers
    .venv/bin/python scripts/run-tests.py --workers 1     # one at a time
    .venv/bin/python scripts/run-tests.py --quiet-workers 4
    .venv/bin/python scripts/run-tests.py --timings timings.json
    .venv/bin/python scripts/run-tests.py --timings-from timings.json
    .venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json

With ``--budget``, the run is checked against a ``suite-budget/1`` file: how
long the whole run, the units that run alone and the slowest unit may take, at
the worker count the file names. What each took is printed beside its limit.
A budget is for the whole suite, so it is refused with any ``-p``.

``-p`` may be given more than once: each pattern's modules run, and a module
two patterns match runs once. Without it, the pattern is ``test_*.py``.

The exit code is 0 when every test passed, 1 when any failed, errored, passed
unexpectedly, timed out or its unit crashed, 2 on a usage error, 3 when every
test passed and the run went over its budget, 5 when no test ran, as
under discover, and 130 when the run was interrupted, after every worker and
whatever it started is stopped. ``--list-ids`` prints every test id discovery
finds, one a line and sorted, and runs nothing. ``--timings`` writes the total,
per-unit, per-module and per-test wall times. Standard library only.

It records where it ran: ``commit`` is the checkout's ``HEAD`` as the run
started and ``clean`` whether its tree had no change then, both ``null``
outside a git checkout, so a reader can tell a file from another commit, or
from a tree that wasn't committed, from one of its own.

It also names every test: ``discoveredTests`` holds each id discovery found,
or with named ids each one they select, whatever became of it.
``skippedTests`` holds each skipped id with its reason, those under a class or
module skipped whole included. ``unreportedTests`` holds each id with no result,
with its unit's failure: a class or module fixture that failed, or a worker that
crashed or timed out, whose tests are all listed, those that had started among
them. The ids that ran are those in ``testTimes`` and not in ``skippedTests``. A
test that skipped only a subtest ran, and so did one that any unit ran. An id
that one unit both ran and skipped is listed as skipped. A module that
skipped itself or failed as it was imported is listed by its own id, and a
failed one's ``testTimes`` entry is the loader's stand-in for it.

Each failure is printed on a ``FAIL: <id>`` or ``ERROR: <id>`` line, a
crashed unit, a timed-out unit and an unexpected success among them, so a
binding's ``^(?:FAIL|ERROR): (?P<id>\S+)`` reads every one. ``--failures PATH``
also writes what failed as ``check-failures/1``, the shape the merge queue
reads from a check's declared report: each failing test by its dotted id, with
the first line of its message, where it failed, its failed subtests as cases
and a command that runs it again, and the run's totals. It writes nothing on a
pass, nor when no test ran (exit 5), and a path it cannot write fails the
option, never the run's verdict. An interrupted run writes what the units that
finished found, its totals over those units, and ``"stopped": true``, before it
exits 130; when no unit finished, it writes nothing.

Test ids after the options run only those tests, each a test, class or module
id as unittest names it, with the same verdict and exit codes as a whole run:

    .venv/bin/python scripts/run-tests.py --failures failures.json tests.test_x.Case.test_one

An id that names no discovered test fails the run on an ``ERROR: <id> (no such
test)`` line, so a run of named ids never passes without running them. With
named ids, ``--failures`` writes the run's totals on a pass too, so a caller can
tell that every id ran. A budget is for the whole suite, so it is refused with
named ids.

``--progress PATH``, or the ``RUN_DELIVERY_SUITE_PROGRESS`` variable that
run-delivery's ``lead-suite`` sets, keeps a ``suite-progress/1`` record there
while the run goes, replaced whole as each unit finishes: units done of all,
the tests that passed, and what has failed so far in the ``check-failures/1``
shape, each failure with its unit's log, kept beside the record in
``PATH.logs/``. A ``commit`` the file already names is kept. The run's end
marks it ``final``, and an interrupt marks it ``final`` and ``stopped``. The
variable is not passed on to the units, so a suite that runs this runner in
its own tests writes nothing there. A record that can't be written is said
once, and changes nothing else.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

# The modules discovered without -p.
DEFAULT_PATTERN = "test_*.py"
SERIAL_MODULE = "RUN_SERIALLY"
SERIAL_CLASS = "run_serially"
QUIET_MODULE = "RUN_QUIETLY"
QUIET_CLASS = "run_quietly"
# How long a stopped worker gets to exit before it is killed.
STOP_GRACE_SECONDS = 3
# Tests per unit, when a class may be split.
CHUNK = 4
# A unit's limit: this many times the slowest unit an earlier run recorded, never less than the floor.
UNIT_TIMEOUT_FACTOR = 5
UNIT_TIMEOUT_FLOOR = 300
# Without earlier timings.
UNIT_TIMEOUT_DEFAULT = 1800
# A budget file's schema, and the limits it sets, in seconds.
BUDGET_SCHEMA = "suite-budget/1"
BUDGET_LIMITS = ("wallSeconds", "serialSeconds", "unitSeconds")
# What --failures writes: the format, and the bounds check_failures.py holds a report to.
FAILURES_FORMAT = "check-failures/1"
FAILURES_LISTED = 10
FAILURES_LIMITS = {"id": 2048, "message": 500, "case": 500, "rerun": 2048, "file": 4096}
# What --progress writes, and the variable that names its path when the option doesn't.
PROGRESS_FORMAT = "suite-progress/1"
PROGRESS_VARIABLE = "RUN_DELIVERY_SUITE_PROGRESS"
# A traceback's frame, and the setUpClass-style error a fixture leaves: "setUpClass (suite.test_x.Class)".
FRAME = re.compile(r'^  File "(?P<file>.+)", line (?P<line>\d+)')
FIXTURE_ERROR = re.compile(r"^(?P<fixture>\w+) \((?P<owner>[^()\s]+)\)$")
# The fixtures that keep a test from starting.
SETUP_FIXTURES = ("setUpClass", "setUpModule")
# A split unit's part, as a crashed or timed-out unit is named: "suite.test_x.Class[2/3]".
UNIT_PART = re.compile(r"\[\d+/\d+\]$")
# macOS's git: a launcher that looks the real one up on every call.
MACOS_GIT_LAUNCHER = "/usr/bin/git"


def _flatten(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _own(cls: type, name: str) -> bool:
    return any(name in vars(klass) for klass in cls.__mro__ if klass not in (unittest.TestCase, object))


def _named(test_id: str, named: list[str]) -> bool:
    return any(test_id == name or test_id.startswith(name + ".") for name in named)


def discover_units(start: str, top: str, patterns: str | list[str], chunk: int = CHUNK,
                   named: list[str] | None = None) -> tuple[list[dict], list[str]]:
    """The units to run, in discovery order: ``{name, names, serial, quiet, split, tests}``, and the named ids that
    name no discovered test.

    Each pattern, one or a list, is discovered in turn, and a test two patterns find is taken once, from the first.
    With ``named``, only the tests those ids name run, each loaded by its own id, in the units they would run in. A
    split unit's name, as a crashed or timed-out unit is reported, names its whole class.
    """
    if named is not None:
        named = [UNIT_PART.sub("", name) for name in named]
    sys.path.insert(0, os.path.abspath(top))
    if isinstance(patterns, str):
        patterns = [patterns]
    found: list[tuple[unittest.TestCase, str]] = []
    seen: set[str] = set()
    for pattern in patterns:
        for test in _flatten(unittest.defaultTestLoader.discover(start, pattern=pattern, top_level_dir=top)):
            if test.id() not in seen:
                seen.add(test.id())
                found.append((test, pattern))
    groups: dict[str, dict] = {}
    discovered: list[str] = []
    # Modules that failed to import or skipped themselves: an id inside one is theirs to say.
    unloaded: list[str] = []
    for test, pattern in found:
        if type(test).__name__ in ("_FailedTest", "ModuleSkipped"):
            # A module that failed to import, or skipped itself as it was: its worker imports it again.
            name = test.id().rsplit(f"{type(test).__name__}.", 1)[-1]
            unloaded.append(name)
            if named is not None and not any(name == wanted or wanted.startswith(name + ".") for wanted in named):
                continue
            groups.setdefault(name, {"name": name, "whole": True, "serial": False, "quiet": False,
                                     "ids": [], "pattern": pattern})["ids"].append(name)
            continue
        discovered.append(test.id())
        if named is not None and not _named(test.id(), named):
            continue
        cls = type(test)
        module = sys.modules.get(cls.__module__)
        module_whole = module is not None and (hasattr(module, "setUpModule") or hasattr(module, "tearDownModule")
                                               or hasattr(module, "load_tests")
                                               or getattr(module, SERIAL_MODULE, False))
        name = cls.__module__ if module_whole else f"{cls.__module__}.{cls.__qualname__}"
        group = groups.setdefault(name, {"name": name, "whole": module_whole or _own(cls, "setUpClass")
                                         or _own(cls, "tearDownClass"), "serial": False, "quiet": False,
                                         "ids": [], "pattern": pattern})
        group["serial"] = group["serial"] or bool(getattr(module, SERIAL_MODULE, False)
                                                  or getattr(cls, SERIAL_CLASS, False))
        group["quiet"] = group["quiet"] or bool(getattr(module, QUIET_MODULE, False)
                                                or getattr(cls, QUIET_CLASS, False))
        group["ids"].append(test.id())
    units = []
    for group in groups.values():
        # Alone is the stronger need.
        group["quiet"] = group["quiet"] and not group["serial"]
    for group in groups.values():
        if group["whole"] or len(group["ids"]) <= chunk:
            # A named run loads only the named tests, whole groups included.
            names = [group["name"]] if group["whole"] and named is None else group["ids"]
            units.append({"name": group["name"], "names": names, "serial": group["serial"],
                          "quiet": group["quiet"], "split": False, "tests": len(group["ids"]), "ids": group["ids"],
                          "pattern": group["pattern"]})
            continue
        parts = [group["ids"][index:index + chunk] for index in range(0, len(group["ids"]), chunk)]
        for number, part in enumerate(parts, start=1):
            units.append({"name": f"{group['name']}[{number}/{len(parts)}]", "names": part,
                          "serial": group["serial"], "quiet": group["quiet"], "split": True, "tests": len(part),
                          "ids": part, "pattern": group["pattern"]})
    unknown = [] if named is None else [
        name for name in named
        if not any(_named(found, [name]) for found in discovered)
        and not any(name == found or name.startswith(found + ".") or found.startswith(name + ".") for found in unloaded)]
    return units, unknown


class _TimedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timings: dict[str, float] = {}
        self._started: dict[str, float] = {}

    def startTest(self, test):
        self._started[test.id()] = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        started = self._started.pop(test.id(), None)
        if started is not None:
            self.timings[test.id()] = time.perf_counter() - started


def _load(name: str, pattern: str) -> unittest.TestSuite:
    """A test id or class by name; a whole module as discover loads it, through its own load_tests."""
    loader = unittest.defaultTestLoader
    try:
        module = importlib.import_module(name)
    except ImportError:
        return loader.loadTestsFromName(name)
    return loader.loadTestsFromModule(module, pattern=pattern)


def not_run(tests: list[tuple[str, str, str]], ids: list[str], result: _TimedResult,
            errors: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """The unit's skipped tests, each with its reason, and those that never started, each with the failure that
    kept it from starting.

    ``tests`` holds each loaded test's id, class and module, ``ids`` the ids discovery gave the unit, and ``errors``
    the result's errors as described. A subtest's skip is under the subtest's own id, so its test is not skipped. A
    skip's reason may be any object, an exception among them.
    """
    skipped, fixture_skips = {}, {}
    for test, reason in result.skipped:
        fixture = FIXTURE_ERROR.match(test.id())
        if fixture is None:
            skipped[test.id()] = str(reason)
        elif fixture["fixture"] in SETUP_FIXTURES:
            fixture_skips[fixture["owner"]] = str(reason)
    failed = {}
    for error in errors:
        fixture = FIXTURE_ERROR.match(error["test"])
        if fixture and fixture["fixture"] in SETUP_FIXTURES:
            failed.setdefault(fixture["owner"], error["message"])
    unreported = {}
    for test, *owners in tests:
        if test in result.timings or test in skipped:
            continue
        for owner in owners:
            if owner in failed:
                unreported[test] = failed[owner]
            elif owner in fixture_skips:
                skipped[test] = fixture_skips[owner]
    # A module the loader could not build: its own id, which no loaded test has.
    unloaded = next((error["message"] for error in errors if "._FailedTest." in error["test"]), None)
    if unloaded is not None:
        loaded = {test for test, *_owners in tests}
        unreported.update((test, unloaded) for test in ids if test not in loaded)
    return skipped, unreported


def run_unit(spec_path: Path, result_path: Path, top: str) -> int:
    """Worker mode: run one unit's tests, named in ``spec_path``, and write its result as JSON."""
    sys.path.insert(0, os.path.abspath(top))
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    runner = unittest.TextTestRunner(resultclass=_TimedResult, stream=sys.stderr, verbosity=0)
    try:
        suite = unittest.TestSuite(_load(name, spec["pattern"]) for name in spec["names"])
    except unittest.SkipTest as skipped:
        # A module that skips itself as it is imported: one skipped test, as under discover.
        Path(result_path).write_text(json.dumps({
            "testsRun": 1, "failures": [], "errors": [], "skipped": 1, "expectedFailures": 0,
            "unexpectedSuccesses": [], "timings": {}, "note": str(skipped),
            "skippedTests": dict.fromkeys(spec["ids"], str(skipped)), "unreportedTests": {},
        }), encoding="utf-8")
        return 0
    # Read before the run, which drops each test as it finishes.
    tests = [(test.id(), unittest.util.strclass(type(test)), type(test).__module__) for test in _flatten(suite)]
    result = runner.run(suite)

    def described(pairs) -> list[dict]:
        return [{"test": test.id(), "detail": detail, **failure_facts(test, detail, top)} for test, detail in pairs]

    errors = described(result.errors)
    skipped_tests, unreported = not_run(tests, spec["ids"], result, errors)
    Path(result_path).write_text(json.dumps({
        "testsRun": result.testsRun,
        "failures": described(result.failures),
        "errors": errors,
        "skipped": len(result.skipped),
        "expectedFailures": len(result.expectedFailures),
        "unexpectedSuccesses": [test.id() for test in result.unexpectedSuccesses],
        "timings": result.timings,
        "skippedTests": skipped_tests,
        "unreportedTests": unreported,
    }), encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def exception_line(detail: str) -> str:
    """The first line of what a failure raised: the first unindented line after a traceback's last frame."""
    lines = detail.splitlines()
    last = max((index for index, text in enumerate(lines) if FRAME.match(text)), default=-1)
    for text in lines[last + 1:]:
        if text.strip() and not text.startswith(" "):
            return text.strip()
    return next((text.strip() for text in reversed(lines) if text.strip()), "")


def failure_facts(test: unittest.TestCase, detail: str, top: str) -> dict:
    """What --failures says of one failure: the test it belongs to, its subtest as a case, its message and where.

    A subtest belongs to its test, so a test's failed subtests are one failure. An error a class or module fixture
    raised belongs to that class or module.
    """
    facts: dict = {"message": exception_line(detail)}
    case = test
    if isinstance(test, unittest.case._SubTest):
        case = test.test_case
        facts["base"] = case.id()
        described = test._subDescription()
        facts["case"] = described[1:-1] if described.startswith("(") and described.endswith(")") else described
    elif FIXTURE_ERROR.match(test.id()):
        fixture = FIXTURE_ERROR.match(test.id())
        facts["base"] = fixture["owner"]
        facts["message"] = f"{fixture['fixture']} failed: {facts['message']}"
        return facts
    module = sys.modules.get(type(case).__module__)
    source = os.path.realpath(getattr(module, "__file__", "") or "")
    frames = [match for match in map(FRAME.match, detail.splitlines()) if match and source
              and os.path.realpath(match["file"]) == source]
    if frames:
        relative = os.path.relpath(source, os.path.realpath(top))
        if not relative.startswith(".."):
            facts["where"] = {"file": Path(relative).as_posix(), "line": int(frames[-1]["line"])}
    return facts


def crash_message(code: int) -> str:
    return f"its worker crashed, exit {code}"


def timeout_message(seconds: float) -> str:
    return f"it timed out after {seconds:g}s"


def failures_document(combined: dict, top: str) -> dict:
    """A failed run as check-failures/1: every failure under its id, bounded as a report is read, with totals.

    A crashed unit and a timed-out unit are failures under the unit's own id, and so is an unexpected success under
    its test's. ``totals.failed`` counts every failure, listed or not.
    """
    python = os.path.relpath(sys.executable, top) if not os.path.relpath(sys.executable, top).startswith("..") \
        else "python3"
    failures: dict[str, dict] = {}

    def add(identifier: str, message: str, rerun: bool = True) -> dict:
        failure = failures.setdefault(identifier, {"id": _cut(identifier, FAILURES_LIMITS["id"])})
        if message and "message" not in failure:
            failure["message"] = _cut(message, FAILURES_LIMITS["message"])
        if rerun and "rerun" not in failure:
            failure["rerun"] = _cut(f"{Path(python).as_posix()} -B -m unittest {identifier}", FAILURES_LIMITS["rerun"])
        return failure

    for kind in ("failures", "errors"):
        for entry in combined[kind]:
            failure = add(entry.get("base", entry["test"]), entry.get("message", ""))
            if entry.get("where") and "where" not in failure:
                failure["where"] = {**entry["where"], "file": _cut(entry["where"]["file"], FAILURES_LIMITS["file"])}
            if entry.get("case"):
                failure.setdefault("cases", []).append(_cut(entry["case"], FAILURES_LIMITS["case"]))
    for test in combined["unexpectedSuccesses"]:
        add(test, "an unexpected success: it passed, and it is marked as an expected failure")
    for crash in combined["crashed"]:
        add(crash["unit"], crash_message(crash["exit"]), rerun="[" not in crash["unit"])
    for late in combined["timedOut"]:
        add(late["unit"], timeout_message(late["seconds"]), rerun="[" not in late["unit"])
    for name in combined.get("unknown", []):
        add(name, "no test has this id", rerun=False)
    listed = list(failures.values())
    for failure in listed:
        cases = failure.get("cases", [])
        if len(cases) > FAILURES_LISTED:
            failure["cases"], failure["moreCases"] = cases[:FAILURES_LISTED], len(cases) - FAILURES_LISTED
    document = {"version": FAILURES_FORMAT, "failures": listed[:FAILURES_LISTED]}
    if len(listed) > FAILURES_LISTED:
        document["more"] = len(listed) - FAILURES_LISTED
    document["totals"] = {"ran": combined["testsRun"], "failed": len(listed), "skipped": combined["skipped"]}
    return document


def write_failures(path: Path, combined: dict, top: str, stopped: bool = False) -> None:
    """Write a run's check-failures/1 to ``path``, marked ``stopped`` for an interrupted run; a path that can't be
    written is said, and changes nothing."""
    try:
        document = failures_document(combined, top)
        if stopped:
            document["stopped"] = True
        text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        print(f"--failures: could not write {path}: {error.strerror or error}", file=sys.stderr, flush=True)


def _exited(process: subprocess.Popen) -> bool:
    """Whether a worker has exited, without reaping it: its pid keeps its group's id reserved."""
    if hasattr(os, "waitid"):
        try:
            return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            return True
    return False


def _stop_all(processes: list[subprocess.Popen], *, ignore_interrupts: bool = True) -> None:
    """Stop every worker and everything each started; each leads its own process group.

    By default further interrupts are ignored until it is done, as when an
    interrupt is what is being handled. Every group is asked to stop, given
    one shared grace, then killed whatever its leader did, before any worker
    is reaped, so a child left in a group is killed too. A child a test moved
    into a session of its own is outside the group and is not stopped.
    """
    ignored = {}
    for signum in (signal.SIGINT, getattr(signal, "SIGTERM", None)) if ignore_interrupts else ():
        if signum is not None:
            try:
                ignored[signum] = signal.signal(signum, signal.SIG_IGN)
            except ValueError:
                pass  # not the main thread
    try:
        for process in processes:
            try:
                if os.name == "nt":
                    process.terminate()
                else:
                    os.killpg(process.pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.monotonic() + STOP_GRACE_SECONDS
        while time.monotonic() < deadline and not all(_exited(process) for process in processes):
            time.sleep(0.05)
        for process in processes:
            try:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
        for process in processes:
            try:
                process.wait(timeout=STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                pass
    finally:
        for signum, handler in ignored.items():
            signal.signal(signum, handler)


def _direct_git(environment: dict[str, str]) -> dict[str, str]:
    """``environment`` with git's own programs first on ``PATH``, where ``git`` is only a launcher for them.

    macOS's ``/usr/bin/git`` finds the real one again on every call, which
    takes longer than most of the calls the suite makes, and the suite makes
    hundreds in a test. Anywhere else, or when the real one cannot be found,
    the environment is returned as it was.
    """
    if sys.platform != "darwin" or shutil.which("git", path=environment.get("PATH")) != MACOS_GIT_LAUNCHER:
        return environment
    try:
        programs = subprocess.run([MACOS_GIT_LAUNCHER, "--exec-path"], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=60, env=environment).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return environment
    if not programs or not os.access(os.path.join(programs, "git"), os.X_OK):
        return environment
    return {**environment, "PATH": os.pathsep.join([programs, environment.get("PATH", "")])}


def empty_result() -> dict:
    """A run's combined result before any unit has finished."""
    return {"testsRun": 0, "failures": [], "errors": [], "skipped": 0, "expectedFailures": 0,
            "unexpectedSuccesses": [], "crashed": [], "timedOut": [], "timings": {}, "units": {}, "unitTemp": {},
            "ranTests": set(), "skippedTests": {}, "unreportedTests": {}}


class Progress:
    """A run's suite-progress/1 record at ``path``, replaced whole as each unit finishes."""

    def __init__(self, path: Path, total: int, top: str):
        # Absolute, so each log a failure names can be opened from wherever the record is read.
        self.path, self.total, self.top = Path(os.path.abspath(path)), total, top
        self.logs = self.path.parent / f"{self.path.name}.logs"
        # Which unit each failure came from, so its row names that unit's log.
        self.unit_of: dict[str, str] = {}
        self.kept: dict[str, str] = {}
        self.last = empty_result()
        self.said = False
        try:
            written = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            written = None
        commit = written.get("commit") if isinstance(written, dict) else None
        self.commit = commit if isinstance(commit, str) and commit else None
        shutil.rmtree(self.logs, ignore_errors=True)

    def unit(self, combined: dict, name: str, log: Path, failed: list[str]) -> None:
        """Record a finished unit: what failed in it, with a copy of its log, then the record."""
        if failed:
            kept = self.logs / f"{len(combined['units']):04d}-{re.sub(r'[^A-Za-z0-9_.-]', '-', name)}.log"
            try:
                self.logs.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(log, kept)
                self.kept[name] = str(kept)
            except OSError:
                pass
            for identifier in failed:
                self.unit_of.setdefault(identifier, name)
        self.write(combined)

    def document(self, combined: dict, final: bool, stopped: bool) -> dict:
        found = failures_document(combined, self.top)
        for failure in found["failures"]:
            log = self.kept.get(self.unit_of.get(failure["id"], ""))
            if log:
                failure["log"] = log
        # A class or module fixture's error is a failure, but no test of its ran, so it takes none from those that passed.
        failing = {entry.get("base", entry["test"]) for kind in ("failures", "errors") for entry in combined[kind]
                   if not FIXTURE_ERROR.match(entry["test"])}
        failing |= set(combined["unexpectedSuccesses"])
        passed = max(0, combined["testsRun"] - combined["skipped"] - len(failing))
        return {"version": PROGRESS_FORMAT, **({"commit": self.commit} if self.commit else {}),
                "units": {"done": len(combined["units"]), "total": self.total}, "passed": passed,
                "found": found, "final": final, **({"stopped": True} if stopped else {})}

    def write(self, combined: dict, final: bool = False, stopped: bool = False) -> None:
        """Replace the record whole; one that can't be written is said once, and the run goes on."""
        self.last = combined
        try:
            text = json.dumps(self.document(combined, final, stopped), indent=2, ensure_ascii=False) + "\n"
            handle, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=self.path.parent)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as written:
                    written.write(text)
                os.replace(temporary, self.path)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        except OSError as error:
            if not self.said:
                self.said = True
                print(f"--progress: could not write {self.path}: {error.strerror or error}", file=sys.stderr, flush=True)


def run_suite(units: list[dict], *, workers: int, top: str, unit_timeout: float | None = None,
              out=sys.stdout, unit_temp: Path | None = None, quiet_workers: int = 1,
              progress: Progress | None = None) -> dict:
    """Run every unit, at most ``workers`` at once, serial units alone; return the combined result.

    While a quiet unit runs, at most ``quiet_workers`` units run in all. The
    quiet units start first, since they are the long ones, and the others
    take their places as they finish, so no worker waits for a phase to end.

    A unit still running after ``unit_timeout`` seconds is stopped, with
    everything it started, and recorded as timed out. With ``unit_temp``, each
    unit gets a temp folder of its own under it, named in the result's
    ``unitTemp``, so what a unit writes there can be told from another's.
    """
    scratch = Path(tempfile.mkdtemp(prefix="run-tests-"))
    # The code every unit's tool starts keep compiled, shared by the run's units and removed with the rest of the run's
    # folder: a run never shares it with another, nor removes another's.
    kept_code = scratch / "code"
    kept_code.mkdir()
    # The releases its units build once and share, kept read-only, and removed with it the same way.
    shared_releases = scratch / "releases"
    shared_releases.mkdir()
    environment = {**_direct_git(dict(os.environ)), CODE_VARIABLE: str(kept_code),
                   RELEASES_VARIABLE: str(shared_releases)}
    # A unit that runs this runner in its own tests writes no progress of its own over this run's.
    environment.pop(PROGRESS_VARIABLE, None)
    serial = [unit for unit in units if unit["serial"]]
    quiet = [unit for unit in units if not unit["serial"] and unit.get("quiet")]
    pending = [unit for unit in units if not unit["serial"] and not unit.get("quiet")]
    running: dict[str, tuple[subprocess.Popen, Path, Path, float, dict]] = {}
    combined = empty_result()

    def start(unit: dict) -> None:
        index = len(combined["units"]) + len(running)
        result_path, log_path = scratch / f"{index}.json", scratch / f"{index}.log"
        names_path = scratch / f"{index}.names.json"
        names_path.write_text(json.dumps({"names": unit["names"], "ids": unit["ids"], "pattern": unit["pattern"]}),
                              encoding="utf-8")
        unit_environment = environment
        if unit_temp is not None:
            temp = unit_temp / str(index)
            temp.mkdir()
            combined["unitTemp"][unit["name"]] = str(temp)
            unit_environment = {**environment, "TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp)}
        # An interrupt must not land between starting a worker and recording it: it would be left running.
        blocked = hasattr(signal, "pthread_sigmask")
        if blocked:
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
        try:
            with open(log_path, "wb") as log:
                process = subprocess.Popen(
                    [sys.executable, "-B", os.path.abspath(__file__), "--unit", str(names_path),
                     "--result", str(result_path), "--top-level-dir", top],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=top, env=unit_environment,
                    **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                       else {"start_new_session": True}))
            running[unit["name"]] = (process, result_path, log_path, time.perf_counter(), unit)
        finally:
            if blocked:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGTERM})

    def finish(name: str) -> None:
        # Held across the bookkeeping: an interrupt must never find a unit counted done without what it found.
        held = hasattr(signal, "pthread_sigmask")
        if held:
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
        try:
            record(name)
        finally:
            if held:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGTERM})

    def record(name: str) -> None:
        process, result_path, log_path, started, unit = running.pop(name)
        combined["units"][name] = round(time.perf_counter() - started, 3)
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            combined["crashed"].append({"unit": name, "exit": process.returncode, "log": tail})
            combined["unreportedTests"].update(dict.fromkeys(unit["ids"], crash_message(process.returncode)))
            print(f"CRASHED {name} (exit {process.returncode})", file=out, flush=True)
            if progress is not None:
                progress.unit(combined, name, log_path, [name])
            return
        for key in ("testsRun", "skipped", "expectedFailures"):
            combined[key] += result[key]
        for key in ("failures", "errors", "unexpectedSuccesses"):
            combined[key] += result[key]
        for key in ("timings", "skippedTests", "unreportedTests"):
            combined[key].update(result[key])
        combined["ranTests"].update(set(result["timings"]) - set(result["skippedTests"]))
        bad = len(result["failures"]) + len(result["errors"]) + len(result["unexpectedSuccesses"])
        print(f"{'FAIL' if bad else 'ok  '} {name} ({result['testsRun']} tests, {combined['units'][name]:.1f}s)",
              file=out, flush=True)
        if progress is not None:
            progress.unit(combined, name, log_path, [entry.get("base", entry["test"]) for kind in ("failures", "errors")
                                                    for entry in result[kind]] + list(result["unexpectedSuccesses"]))

    def expire(names: list[str]) -> None:
        # Out of the running set first: an interrupt then never signals a worker that is already reaped.
        expired = {name: running.pop(name) for name in names}
        # Stopped together, as an interrupt stops them: asked, one shared grace, then killed with their groups.
        # An interrupt meanwhile is held, not lost, and is handled as soon as they are stopped and recorded. Where
        # signals cannot be held it is ignored instead, so these workers are never left unstopped.
        held = hasattr(signal, "pthread_sigmask")
        if held:
            signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
        try:
            _stop_all([process for process, *_rest in expired.values()], ignore_interrupts=not held)
            # Still held, so a stopped run never counts one of these done without its timeout.
            for name, (_process, _result, log_path, started, unit) in expired.items():
                combined["units"][name] = round(time.perf_counter() - started, 3)
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                combined["timedOut"].append({"unit": name, "seconds": unit_timeout, "tests": unit["ids"], "log": tail})
                combined["unreportedTests"].update(dict.fromkeys(unit["ids"], timeout_message(unit_timeout)))
                print(f"TIMED OUT {name} (after {unit_timeout:g}s)", file=out, flush=True)
                if progress is not None:
                    progress.unit(combined, name, log_path, [name])
        finally:
            if held:
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGTERM})

    def room() -> int:
        # A quiet unit still running holds every unit beside it to its own bound.
        if any(unit.get("quiet") for *_rest, unit in running.values()):
            return max(min(quiet_workers, workers), 1)
        return max(workers, 1)

    def drain(limit) -> None:
        """Wait until fewer than ``limit`` units are running, or none when it is 1; a callable is asked each time."""
        bound = limit if callable(limit) else lambda: limit
        while len(running) >= bound() or (bound() == 1 and running):
            late = []
            for name, (process, _result, _log, started, _unit) in list(running.items()):
                if process.poll() is not None:
                    finish(name)
                elif unit_timeout and time.perf_counter() - started > unit_timeout:
                    late.append(name)
            if late:
                expire(late)
            if len(running) >= bound() or (bound() == 1 and running):
                time.sleep(0.05)

    try:
        for unit in [*quiet, *pending]:
            drain(room)
            start(unit)
        drain(1)
        for unit in serial:
            # Alone: nothing else is running while it does.
            start(unit)
            drain(1)
    except BaseException as error:
        _stop_all([process for process, *_rest in running.values()])
        # What the units that finished found, for the caller to write as a stopped run's.
        error.combined = combined
        raise
    finally:
        remove_tree(scratch)
    return combined


def report(combined: dict, seconds: float, out=sys.stdout) -> bool:
    """Print what failed, then unittest's summary line; True when the run passed."""
    for kind in ("failures", "errors"):
        for entry in combined[kind]:
            print("=" * 70, file=out)
            print(f"{'FAIL' if kind == 'failures' else 'ERROR'}: {entry['test']}", file=out)
            print("-" * 70, file=out)
            print(entry["detail"], file=out)
    # Each on an ERROR line a binding's failure pattern reads, named by the test or the unit.
    for test in combined["unexpectedSuccesses"]:
        print("=" * 70, file=out)
        print(f"ERROR: {test}", file=out)
        print("-" * 70, file=out)
        print("An unexpected success: it passed, and it is marked as an expected failure.", file=out)
    for crash in combined["crashed"]:
        print("=" * 70, file=out)
        print(f"ERROR: {crash['unit']} (crashed, exit {crash['exit']})", file=out)
        print("-" * 70, file=out)
        print(crash["log"], file=out)
    for name in combined.get("unknown", []):
        print("=" * 70, file=out)
        print(f"ERROR: {name} (no such test)", file=out)
        print("-" * 70, file=out)
        print("No test discovered has this id, so it did not run.", file=out)
    for late in combined["timedOut"]:
        print("=" * 70, file=out)
        print(f"ERROR: {late['unit']} (timed out after {late['seconds']:g}s)", file=out)
        print("-" * 70, file=out)
        for test in late["tests"]:
            print(f"  {test}", file=out)
        print(late["log"], file=out)
    print("-" * 70, file=out)
    print(f"Ran {combined['testsRun']} tests in {seconds:.3f}s", file=out)
    if not ran_anything(combined):
        print("NO TESTS RAN", file=out)
        return False
    counts = [f"{name}={len(combined.get(key, []))}" for name, key in
              (("failures", "failures"), ("errors", "errors"), ("crashed", "crashed"), ("timed out", "timedOut"),
               ("unexpected successes", "unexpectedSuccesses"), ("no such test", "unknown")) if combined.get(key)]
    passed = not counts
    extras = [f"skipped={combined['skipped']}"] if combined["skipped"] else []
    if combined["expectedFailures"]:
        extras.append(f"expected failures={combined['expectedFailures']}")
    print(("OK" if passed else "FAILED") + (f" ({', '.join(counts + extras)})" if counts + extras else ""), file=out)
    return passed


def ran_anything(combined: dict) -> bool:
    """Whether the run has anything to say: a test ran, a class or module fixture failed, a unit crashed or timed out,
    or a named id named nothing."""
    return bool(combined["testsRun"] or combined["errors"] or combined["crashed"] or combined["timedOut"]
                or combined.get("unknown"))


def read_budget(path: Path) -> dict:
    """The budget in ``path``; a ValueError says what is wrong with the file."""
    try:
        budget = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{path} cannot be read as a budget: {error}") from None
    if not isinstance(budget, dict) or budget.get("schemaVersion") != BUDGET_SCHEMA:
        raise ValueError(f"{path} is not a {BUDGET_SCHEMA} file")
    for name in ("workers", *BUDGET_LIMITS):
        value = budget.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{path}: {name} is not a number above 0")
    return budget


def spent(budget: dict, units: list[dict], combined: dict, seconds: float) -> tuple[list[str], bool]:
    """What the run took beside each of the budget's limits, as lines, and whether any went over."""
    took = combined["units"]
    alone = sum(took.get(unit["name"], 0) for unit in units if unit["serial"])
    slowest = max(took, key=took.get, default=None)
    measured = (
        ("wallSeconds", "the run", seconds),
        ("serialSeconds", "the units that run alone", alone),
        ("unitSeconds", f"the slowest unit, {slowest},", took.get(slowest, 0)),
    )
    lines, over = [], False
    for name, what, value in measured:
        limit = budget[name]
        if value > limit:
            over = True
            lines.append(f"OVER BUDGET: {what} took {value:.0f}s, {value - limit:.0f}s over its {limit:g}s")
        else:
            lines.append(f"budget: {what} took {value:.0f}s of {limit:g}s")
    return lines, over


CODE_VARIABLE = "AGENT_SKILLS_RUN_CODE_CACHE"
RELEASES_VARIABLE = "AGENT_SKILLS_RUN_RELEASES"


def remove_tree(path: Path) -> None:
    """Remove ``path`` and everything under it, read-only folders too: a run's shared releases are kept read-only."""
    for folder, _, _ in os.walk(path):
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def checkout_state(top: str) -> tuple[str | None, bool | None]:
    """The checkout's ``HEAD`` and whether its tree has no change, or ``(None, None)`` outside a git checkout."""
    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", top, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None
    commit = git("rev-parse", "--verify", "HEAD")
    if commit is None:
        return None, None
    status = git("status", "--porcelain", "--untracked-files=normal")
    return commit.strip(), None if status is None else not status.strip()


def write_timings(path: Path, combined: dict, seconds: float, workers: int, units: list[dict],
                  checkout: tuple[str | None, bool | None] = (None, None)) -> None:
    modules: dict[str, float] = {}
    for test, elapsed in combined["timings"].items():
        module = test.rsplit(".", 2)[0]
        modules[module] = modules.get(module, 0.0) + elapsed

    def ordered(values: dict[str, float]) -> dict[str, float]:
        return {key: round(value, 3) for key, value in sorted(values.items(), key=lambda item: -item[1])}

    # From the units, never from a result, so a test no worker reported is still named. A class imported into a module
    # with fixtures runs in two units: a test that ran in either ran.
    discovered = sorted({test for unit in units for test in unit["ids"]})
    skipped = {test: combined["skippedTests"][test] for test in discovered
               if test in combined["skippedTests"] and test not in combined["ranTests"]}
    unreported = {test: combined["unreportedTests"].get(test, "its unit finished without running it")
                  for test in discovered if test not in skipped and test not in combined["timings"]}
    Path(path).write_text(json.dumps({
        "commit": checkout[0], "clean": checkout[1],
        "total": round(seconds, 3), "workers": workers, "tests": combined["testsRun"],
        "units": ordered(combined["units"]), "modules": ordered(modules), "testTimes": ordered(combined["timings"]),
        "discoveredTests": discovered, "skippedTests": skipped, "unreportedTests": unreported,
    }, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-s", "--start-directory", default="tests")
    parser.add_argument("-t", "--top-level-dir", default=".")
    parser.add_argument("-p", "--pattern", action="append", dest="patterns",
                        help="the modules to discover; repeat it for several; test_*.py when absent")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2),
                        help="how many units run at once; cores / 2 when absent")
    parser.add_argument("--quiet-workers", type=int,
                        help="how many units run at once while a quiet one does; two fifths of the cores when absent, never more than --workers")
    parser.add_argument("--budget", type=Path,
                        help="a suite-budget/1 file to check the whole run against; over it, the exit code is 3")
    parser.add_argument("--timings", type=Path, help="write per-unit, per-module and per-test times here")
    parser.add_argument("--timings-from", type=Path, help="an earlier --timings file: start the slowest units first")
    parser.add_argument("--chunk", type=int, default=CHUNK, help=f"tests per unit when a class is split; {CHUNK}")
    parser.add_argument("--unit-timeout", type=float,
                        help=f"seconds a unit may run; {UNIT_TIMEOUT_FACTOR}x the slowest unit in --timings-from, at "
                             f"least {UNIT_TIMEOUT_FLOOR}, or {UNIT_TIMEOUT_DEFAULT} without it; 0 sets no limit")
    parser.add_argument("--failures", type=Path,
                        help="when the run fails, write what failed here as check-failures/1")
    parser.add_argument("--progress", type=Path, default=os.environ.get(PROGRESS_VARIABLE) or None,
                        help=f"keep a {PROGRESS_FORMAT} record here while the run goes; ${PROGRESS_VARIABLE} when absent")
    parser.add_argument("--list", action="store_true", help="print the units, serial ones marked, and run nothing")
    parser.add_argument("--list-ids", action="store_true", help="print every discovered test id, sorted, and run nothing")
    parser.add_argument("tests", nargs="*", help="test, class or module ids to run instead of the whole suite")
    parser.add_argument("--unit", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--result", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.top_level_dir = os.path.abspath(args.top_level_dir)
    if args.unit:
        if hasattr(signal, "pthread_sigmask"):
            # Started with interrupts blocked, so it was recorded before one could land; a child inherits
            # its parent's signal mask, so lift it before any test, or anything a test starts, runs.
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGTERM})
        return run_unit(args.unit, args.result, args.top_level_dir)
    if args.workers < 1 or args.chunk < 1:
        parser.error("--workers and --chunk must be at least 1")
    if args.quiet_workers is None:
        args.quiet_workers = min(args.workers, max(1, (os.cpu_count() or 2) * 2 // 5))
    elif args.quiet_workers < 1:
        parser.error("--quiet-workers must be at least 1")
    if args.unit_timeout is not None and not (math.isfinite(args.unit_timeout) and args.unit_timeout >= 0):
        parser.error("--unit-timeout must be a finite number of seconds, 0 for none")
    args.limits = None
    if args.budget is not None and args.tests:
        parser.error("--budget is for the whole suite: it cannot be checked with named tests")
    if args.budget is not None:
        try:
            args.limits = read_budget(args.budget)
        except ValueError as error:
            parser.error(str(error))
        if args.patterns is not None:
            parser.error("--budget is for the whole suite: it cannot be checked with -p")
        if args.workers != args.limits["workers"]:
            parser.error(f"--budget {args.budget} is measured with --workers {args.limits['workers']:g}")
    try:
        return _discover_and_run(args)
    except KeyboardInterrupt:
        # Raised outside run_suite, which handles its own, so no worker is running.
        print("interrupted: no worker was running", file=sys.stderr)
        return 130


def _discover_and_run(args: argparse.Namespace) -> int:
    # Each pattern once, in the order given.
    patterns = list(dict.fromkeys(args.patterns or [DEFAULT_PATTERN]))
    units, unknown = discover_units(os.path.abspath(args.start_directory), args.top_level_dir, patterns,
                                    args.chunk, args.tests or None)
    # The test loader takes an interrupt raised while it imports a module for that module's import failure,
    # and carries on, so the handler's flag is what says one arrived.
    if _interrupted.is_set():
        raise KeyboardInterrupt
    # Why the limit is not taken from --timings-from, when it is given and cannot be.
    timings_note = None
    if args.timings_from is not None:
        try:
            document = json.loads(args.timings_from.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            document = None
            timings_note = f"{args.timings_from.name} could not be read"
        earlier = document.get("testTimes") if isinstance(document, dict) else None
        earlier = {test: seconds for test, seconds in (earlier or {}).items()
                   if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
                   and math.isfinite(seconds) and seconds >= 0} if isinstance(earlier, dict) else {}

        # A unit's own recorded wall time also counts its start-up and class or module fixtures.
        earlier_units = document.get("units") if isinstance(document, dict) else None
        earlier_units = {name: seconds for name, seconds in (earlier_units or {}).items()
                         if isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
                         and math.isfinite(seconds) and seconds >= 0} if isinstance(earlier_units, dict) else {}

        def cost(unit: dict) -> float:
            tests = sum(seconds for test, seconds in earlier.items()
                        if any(test == name or test.startswith(name + ".") for name in unit["names"]))
            return max(tests, earlier_units.get(unit["name"], 0))

        units.sort(key=cost, reverse=True)
    unit_timeout = UNIT_TIMEOUT_DEFAULT
    if args.unit_timeout is not None:
        unit_timeout = args.unit_timeout or None
    elif args.timings_from is not None and timings_note is None:
        derived = UNIT_TIMEOUT_FACTOR * max((cost(unit) for unit in units), default=0)
        if derived and math.isfinite(derived):
            unit_timeout = max(UNIT_TIMEOUT_FLOOR, derived)
        else:
            timings_note = f"{args.timings_from.name} records no usable time for a current test"
    if args.list_ids:
        for test in sorted({test for unit in units for test in unit["ids"]}):
            print(test)
        return 0
    if args.list:
        for unit in units:
            mark = "  (serial)" if unit["serial"] else "  (quiet)" if unit["quiet"] else ""
            print(f"{unit['name']}{mark}  {unit['tests']}")
        return 0
    if args.timings_from is None:
        # Nothing says which units are slow: the ones that cannot be split first, the chunks to fill in after them.
        units.sort(key=lambda unit: unit["split"])
    note = f" (default: {timings_note})" if timings_note and args.unit_timeout is None else ""
    print(f"unit timeout: {f'{unit_timeout:g}s' if unit_timeout else 'none'}{note}", flush=True)
    # Where the run started, before anything it runs can change the tree.
    checkout = checkout_state(args.top_level_dir) if args.timings is not None else (None, None)
    started = time.perf_counter()
    progress = Progress(Path(args.progress), len(units), args.top_level_dir) if args.progress is not None else None
    if progress is not None:
        # Nothing has run yet: a record that says so, so a reader never takes an earlier run's for this one's.
        progress.write(empty_result())
    try:
        combined = run_suite(units, workers=args.workers, top=args.top_level_dir, unit_timeout=unit_timeout,
                             quiet_workers=args.quiet_workers, progress=progress)
    except KeyboardInterrupt as interrupt:
        if progress is not None:
            progress.write(progress.last, final=True, stopped=True)
        found = getattr(interrupt, "combined", None)
        # What the finished units found, so a caller that stopped the run still reads its failures; none, nothing.
        if args.failures is not None and found is not None and found["units"]:
            write_failures(args.failures, found, args.top_level_dir, stopped=True)
        print("interrupted: every worker was stopped", file=sys.stderr)
        return 130
    seconds = time.perf_counter() - started
    combined["unknown"] = unknown
    if progress is not None:
        progress.write(combined, final=True)
    passed = report(combined, seconds)
    # A named run says its totals on a pass too, so its caller can tell that every id ran.
    if args.failures is not None and ran_anything(combined) and (not passed or args.tests):
        write_failures(args.failures, combined, args.top_level_dir)
    over = False
    if args.limits is not None:
        lines, over = spent(args.limits, units, combined, seconds)
        print("\n".join(lines), flush=True)
    if args.timings is not None:
        write_timings(args.timings, combined, seconds, args.workers, units, checkout)
    if not ran_anything(combined):
        return 5
    if not passed:
        return 1
    return 3 if over else 0


# Set by the handler, so an interrupt the test loader swallowed during discovery is still seen.
_interrupted = threading.Event()


def _interrupt(_signum: int, _frame: object) -> None:
    _interrupted.set()
    raise KeyboardInterrupt


if __name__ == "__main__":
    # A terminate stops the workers the same way an interrupt does, including while the loader imports.
    signal.signal(signal.SIGINT, _interrupt)
    if os.name != "nt":
        signal.signal(signal.SIGTERM, _interrupt)
    raise SystemExit(main())
