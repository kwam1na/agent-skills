from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.quiet_git import quieten

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run-tests.py"
READER = ROOT / "skills" / "orchestrate-work" / "scripts" / "check_failures.py"
# The binding's failure pattern, as this repository's .agents/orchestration.json declares it.
FAILURE_PATTERN = r"(?m)^(?:FAIL|ERROR): (?P<id>\S+)"


def _reader():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("check_failures", READER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


check_failures = _reader()


class ParallelRunnerTests(unittest.TestCase):
    """scripts/run-tests.py gives unittest discover's verdict, across workers, and never hides a failure."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "suite").mkdir()
        (self.root / "suite" / "__init__.py").write_text("", encoding="utf-8")
        self.trace = self.root / "trace.log"

    def module(self, name: str, body: str) -> None:
        (self.root / "suite" / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")

    def run_runner(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", ".", *args],
                              cwd=self.root, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "TRACE": str(self.trace)})

    def discover(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "suite", "-t", "."],
                              cwd=self.root, capture_output=True, text=True, timeout=120,
                              env={**os.environ, "TRACE": str(self.trace)})

    def passing_suite(self) -> None:
        self.module("test_alpha", """
            import unittest
            class One(unittest.TestCase):
                def test_a(self): pass
                def test_b(self): pass
            class Two(unittest.TestCase):
                def test_c(self): pass
                @unittest.skip("not here")
                def test_d(self): pass
                @unittest.expectedFailure
                def test_e(self): self.fail("expected")
        """)
        self.module("test_beta", """
            import unittest
            def setUpModule(): pass
            class Three(unittest.TestCase):
                def test_f(self): pass
            class Four(unittest.TestCase):
                def test_g(self): pass
        """)

    def read_failures(self) -> dict:
        """What --failures wrote, as the merge queue's reader reads a declared check-failures/1 report."""
        return check_failures.read(self.root, ".", {"path": "failures.json", "format": "check-failures/1"})

    def named(self, run: subprocess.CompletedProcess) -> list[str]:
        """The ids the binding's failure pattern reads in the run's output, each once."""
        return sorted({match["id"] for match in re.finditer(FAILURE_PATTERN, run.stdout + run.stderr)})

    def test_a_passing_suite_has_discover_s_verdict_and_count(self) -> None:
        self.passing_suite()
        run, reference = self.run_runner("--workers", "3", "--failures", "failures.json"), self.discover()
        self.assertEqual((run.returncode, reference.returncode), (0, 0), run.stdout + run.stderr)
        self.assertFalse((self.root / "failures.json").exists(), "a pass writes no failures")
        self.assertIn("Ran 7 tests", run.stdout)
        self.assertIn("Ran 7 tests", reference.stderr)
        self.assertIn("OK (skipped=1, expected failures=1)", run.stdout)

    def test_named_ids_run_only_those_tests_and_say_their_totals_on_a_pass_too(self) -> None:
        self.passing_suite()
        run = self.run_runner("--failures", "failures.json", "suite.test_alpha.One.test_a", "suite.test_beta.Four.test_g")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 2 tests", run.stdout)
        # A named run says what it ran on a pass as well, so its caller can tell it ran every id.
        self.assertEqual(self.read_failures(), {"failures": [], "totals": {"ran": 2, "failed": 0, "skipped": 0}})
        # An id that names no test fails the run, saying so, and is written under that id: never a vacuous pass.
        run = self.run_runner("--failures", "failures.json", "suite.test_alpha.One.test_b", "suite.test_alpha.One.test_nope")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("ERROR: suite.test_alpha.One.test_nope (no such test)", run.stdout)
        self.assertEqual(self.named(run), ["suite.test_alpha.One.test_nope"])
        found = self.read_failures()
        self.assertEqual(found["failures"], [{"id": "suite.test_alpha.One.test_nope", "title": "Nope",
                                              "message": "no test has this id"}])
        self.assertEqual(found["totals"], {"ran": 1, "failed": 1, "skipped": 0})
        # A class's id runs its tests, and so does a split unit's name, as a crashed or timed-out unit is reported.
        for name in ("suite.test_alpha.Two", "suite.test_alpha.Two[2/3]"):
            run = self.run_runner("--chunk", "1", name)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("Ran 3 tests", run.stdout)
        # A budget is for the whole suite.
        refused = self.run_runner("--budget", "budget.json", "suite.test_alpha.Two")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("named tests", refused.stderr)

    def test_classes_are_units_and_a_module_with_module_fixtures_stays_whole(self) -> None:
        self.passing_suite()
        listed = self.run_runner("--list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        names = [line.split()[0] for line in listed.stdout.splitlines()]
        self.assertEqual(names, ["suite.test_alpha.One", "suite.test_alpha.Two", "suite.test_beta"])
        chunked = self.run_runner("--list", "--chunk", "1")
        self.assertEqual([line.split()[0] for line in chunked.stdout.splitlines()], [
            "suite.test_alpha.One[1/2]", "suite.test_alpha.One[2/2]", "suite.test_alpha.Two[1/3]",
            "suite.test_alpha.Two[2/3]", "suite.test_alpha.Two[3/3]", "suite.test_beta"], chunked.stdout)
        self.module("test_fixture", """
            import unittest
            class Shared(unittest.TestCase):
                @classmethod
                def setUpClass(cls): cls.value = 1
                def test_x(self): pass
                def test_y(self): pass
        """)
        names = [line.split()[0] for line in self.run_runner("--list", "--chunk", "1").stdout.splitlines()]
        self.assertIn("suite.test_fixture.Shared", names, "a class fixture keeps its class whole")
        run = self.run_runner("--chunk", "1", "--workers", "3")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 9 tests", run.stdout)

    def test_a_failing_test_in_any_worker_fails_the_run_and_is_named(self) -> None:
        self.passing_suite()
        self.module("test_gamma", """
            import unittest
            class Broken(unittest.TestCase):
                def test_wrong(self): self.assertEqual(1, 2)
                def test_raises(self): raise RuntimeError("boom")
            class Lucky(unittest.TestCase):
                @unittest.expectedFailure
                def test_passes_anyway(self): pass
            class Kinds(unittest.TestCase):
                def test_signs(self):
                    for sign in ("minus", "plus", "both"):
                        with self.subTest(sign=sign):
                            self.assertNotEqual(sign, "minus")
                            self.assertNotEqual(sign, "both", "both broke\\nsecond line")
        """)
        run, reference = self.run_runner("--workers", "4", "--failures", "failures.json"), self.discover()
        self.assertEqual((run.returncode, reference.returncode), (1, 1))
        self.assertIn("FAIL: suite.test_gamma.Broken.test_wrong", run.stdout)
        self.assertIn("ERROR: suite.test_gamma.Broken.test_raises", run.stdout)
        self.assertIn("ERROR: suite.test_gamma.Lucky.test_passes_anyway", run.stdout)
        self.assertIn("FAILED (failures=3, errors=1, unexpected successes=1", run.stdout)
        # The report the run wrote reads, through the queue's own reader, as the failures the pattern names.
        found = self.read_failures()
        self.assertNotIn("unread", found)
        self.assertEqual(sorted(failure["id"] for failure in found["failures"]), self.named(run))
        self.assertEqual(found["totals"], {"ran": 11, "failed": 4, "skipped": 1})
        by_id = {failure["id"]: failure for failure in found["failures"]}
        wrong = by_id["suite.test_gamma.Broken.test_wrong"]
        self.assertEqual((wrong["title"], wrong["message"]), ("Wrong", "AssertionError: 1 != 2"))
        self.assertEqual(wrong["where"]["file"], "suite/test_gamma.py")
        signs = by_id["suite.test_gamma.Kinds.test_signs"]
        self.assertEqual(signs["cases"], ["sign='minus'", "sign='both'"])
        self.assertEqual(signs["message"], "AssertionError: 'minus' == 'minus'")
        self.assertIn("unexpected success", by_id["suite.test_gamma.Lucky.test_passes_anyway"]["message"])
        # Each id reruns its test.
        argv = shlex.split(wrong["rerun"])
        rerun = subprocess.run([sys.executable, *argv[1:]], cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(rerun.returncode, 1, rerun.stderr)
        self.assertIn("Ran 1 test", rerun.stderr)
        self.assertIn("test_wrong", rerun.stderr)

    def test_a_run_keeps_its_progress_as_each_unit_finishes_and_marks_it_final(self) -> None:
        # Three units, one at a time: each test copies the record as it finds it, so the second sees one unit done and
        # the third sees two, the failure among them.
        body = """
            import os, shutil, unittest
            class {name}(unittest.TestCase):
                def test_it(self):
                    seen = os.environ["SEEN"]
                    if os.path.exists(seen):
                        shutil.copyfile(seen, os.environ["TRACE"] + ".{name}")
                    with open(os.environ["TRACE"] + ".{name}.variable", "w") as variable:
                        variable.write(repr(os.environ.get("RUN_DELIVERY_SUITE_PROGRESS")))
                    {last}
        """
        self.module("test_a", body.format(name="First", last="pass"))
        self.module("test_b", body.format(name="Second", last="self.assertEqual('left', 'right')"))
        self.module("test_c", body.format(name="Third", last="pass"))
        progress = self.root / "state" / "suite-progress.json"
        progress.parent.mkdir()
        # lead-suite names the commit; the runner keeps it.
        progress.write_text(json.dumps({"commit": "0123456789ab"}))
        run = subprocess.run([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", ".", "--workers", "1"],
                             cwd=self.root, capture_output=True, text=True, timeout=120,
                             env={**os.environ, "TRACE": str(self.trace), "SEEN": str(progress),
                                  "RUN_DELIVERY_SUITE_PROGRESS": str(progress)})
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        # The units never see the variable, so a runner a test starts writes nothing over this run's record.
        for name in ("First", "Second", "Third"):
            self.assertEqual(Path(f"{self.trace}.{name}.variable").read_text(), "None", name)
        read = lambda path: json.loads(Path(path).read_text(encoding="utf-8"))
        one = read(f"{self.trace}.Second")
        self.assertEqual((one["version"], one["commit"], one["units"], one["passed"], one["final"]),
                         ("suite-progress/1", "0123456789ab", {"done": 1, "total": 3}, 1, False))
        self.assertEqual(one["found"]["failures"], [])
        two = read(f"{self.trace}.Third")
        self.assertEqual((two["units"], two["passed"], two["final"]), ({"done": 2, "total": 3}, 1, False))
        [failure] = two["found"]["failures"]
        self.assertEqual((failure["id"], failure["message"]),
                         ("suite.test_b.Second.test_it", "AssertionError: 'left' != 'right'"))
        self.assertEqual(two["found"]["totals"], {"ran": 2, "failed": 1, "skipped": 0})
        # Its unit's log is kept beside the record, and holds the failure.
        self.assertEqual(Path(failure["log"]).parent, progress.parent / "suite-progress.json.logs")
        self.assertIn("AssertionError", Path(failure["log"]).read_text(encoding="utf-8"))
        last = read(progress)
        self.assertEqual((last["units"], last["passed"], last["final"]), ({"done": 3, "total": 3}, 2, True))
        self.assertNotIn("stopped", last)
        self.assertEqual(last["found"]["totals"], {"ran": 3, "failed": 1, "skipped": 0})
        # The record holds ids, counts, messages and paths: nothing of the run's environment.
        self.assertNotIn(str(self.trace), progress.read_text(encoding="utf-8").replace(str(progress.parent), ""))
        self.assertEqual(sorted(last), ["commit", "final", "found", "passed", "units", "version"])

    def test_a_fixture_error_counts_as_a_failure_and_takes_nothing_from_the_tests_that_passed(self) -> None:
        spec = importlib.util.spec_from_file_location("run_tests_runner", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        combined = {**runner.empty_result(), "testsRun": 3, "units": {"suite.test_x.Fine": 1.0, "suite.test_x.Broken": 0.1},
                    "errors": [{"test": "setUpClass (suite.test_x.Broken)", "base": "suite.test_x.Broken",
                                "message": "setUpClass failed: RuntimeError: boom", "detail": ""}],
                    "failures": [{"test": "suite.test_x.Fine.test_b", "message": "AssertionError", "detail": ""}]}
        written = runner.Progress(self.root / "progress.json", 2, str(self.root)).document(combined, False, False)
        # Three tests ran, one failed; the class whose fixture failed ran none of its own.
        self.assertEqual((written["passed"], written["found"]["totals"]["failed"]), (2, 2))

    def test_a_module_that_cannot_import_fails_the_run(self) -> None:
        self.passing_suite()
        self.module("test_delta", "import no_such_module_anywhere\n")
        # A --failures path that can't be written fails the option, never the run's verdict.
        run, reference = self.run_runner("--failures", "missing/folder/failures.json", "--timings",
                                         "timings.json"), self.discover()
        self.assertEqual((run.returncode, reference.returncode), (1, 1))
        self.assertIn("no_such_module_anywhere", run.stdout)
        self.assertIn("--failures: could not write missing/folder/failures.json", run.stderr)
        # Its tests are unknown, so the timings name the module, with why.
        timings = json.loads((self.root / "timings.json").read_text())
        self.assertIn("suite.test_delta", timings["discoveredTests"])
        self.assertEqual(timings["unreportedTests"],
                         {"suite.test_delta": "ModuleNotFoundError: No module named 'no_such_module_anywhere'"})

    def test_a_crashed_worker_fails_the_run_and_names_its_unit(self) -> None:
        self.passing_suite()
        self.module("test_crash", """
            import os, unittest
            class Dies(unittest.TestCase):
                def test_exit(self): os._exit(7)
        """)
        run = self.run_runner("--workers", "2", "--failures", "failures.json")
        self.assertEqual(run.returncode, 1)
        self.assertIn("ERROR: suite.test_crash.Dies (crashed, exit 7)", run.stdout)
        self.assertIn("crashed=1", run.stdout)
        self.assertEqual(self.named(run), ["suite.test_crash.Dies"])
        found = self.read_failures()
        self.assertEqual([(failure["id"], failure["message"]) for failure in found["failures"]],
                         [("suite.test_crash.Dies", "its worker crashed, exit 7")])
        self.assertEqual(found["totals"]["failed"], 1)
        # Its progress failure keeps the crashed unit's log beside the record, as a timed-out unit's does.
        run = self.run_runner("--workers", "2", "--progress", "progress.json")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        progress = json.loads((self.root / "progress.json").read_text(encoding="utf-8"))
        [crashed] = [failure for failure in progress["found"]["failures"] if failure["id"] == "suite.test_crash.Dies"]
        self.assertEqual(Path(crashed["log"]).parent.resolve(), (self.root / "progress.json.logs").resolve())
        self.assertTrue(Path(crashed["log"]).exists())

    def test_a_fixture_error_is_written_under_its_owner_with_a_rerun_that_runs_it(self) -> None:
        self.module("test_class_fixture", """
            import unittest
            class Broken(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError("class boom")
                def test_never(self): pass
        """)
        self.module("test_module_fixture", """
            import unittest
            def setUpModule(): raise RuntimeError("module boom")
            class Any(unittest.TestCase):
                def test_never(self): pass
        """)
        run = self.run_runner("--workers", "2", "--failures", "failures.json")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        found = {failure["id"]: failure for failure in self.read_failures()["failures"]}
        self.assertEqual(sorted(found), ["suite.test_class_fixture.Broken", "suite.test_module_fixture"])
        for owner, fixture, words in (("suite.test_class_fixture.Broken", "setUpClass", "class boom"),
                                      ("suite.test_module_fixture", "setUpModule", "module boom")):
            with self.subTest(owner=owner):
                self.assertTrue(found[owner]["message"].startswith(f"{fixture} failed:"), found[owner])
                # Its rerun runs that owner again, and meets the same fixture's error.
                argv = shlex.split(found[owner]["rerun"])
                self.assertEqual(argv[1:], ["-B", "-m", "unittest", owner])
                again = subprocess.run([sys.executable, *argv[1:]], cwd=self.root, capture_output=True, text=True,
                                       timeout=120)
                self.assertNotEqual(again.returncode, 0)
                self.assertIn(words, again.stderr)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX here")
    def test_a_timed_out_split_unit_offers_no_rerun_and_a_whole_one_keeps_its_own(self) -> None:
        self.module("test_split", """
            import time, unittest
            class Hang(unittest.TestCase):
                def test_first(self): time.sleep(120)
                def test_second(self): pass
        """)
        self.module("test_whole", """
            import time, unittest
            class Stuck(unittest.TestCase):
                @classmethod
                def setUpClass(cls): pass
                def test_first(self): time.sleep(120)
                def test_second(self): pass
        """)
        run = self.run_runner("--workers", "3", "--chunk", "1", "--unit-timeout", "2", "--failures", "failures.json")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        found = {failure["id"]: failure for failure in self.read_failures()["failures"]}
        self.assertEqual(sorted(found), ["suite.test_split.Hang[1/2]", "suite.test_whole.Stuck"])
        # A split unit's name is no id unittest can run.
        self.assertNotIn("rerun", found["suite.test_split.Hang[1/2]"])
        self.assertTrue(found["suite.test_whole.Stuck"]["rerun"].endswith("-m unittest suite.test_whole.Stuck"))

    def test_a_repeated_pattern_runs_each_pattern_s_modules_once(self) -> None:
        for name in ("a", "b", "c"):
            self.module(f"test_{name}", f"""
                import unittest
                class Case{name.upper()}(unittest.TestCase):
                    def test_it(self): pass
            """)
        for patterns, units in (
                (("test_a.py", "test_b.py"), ["suite.test_a.CaseA", "suite.test_b.CaseB"]),
                (("test_a.py", "test_a.py"), ["suite.test_a.CaseA"]),
                (("test_a.py", "test_*.py"), ["suite.test_a.CaseA", "suite.test_b.CaseB", "suite.test_c.CaseC"])):
            with self.subTest(patterns=patterns):
                arguments = [word for pattern in patterns for word in ("-p", pattern)]
                listed = self.run_runner(*arguments, "--list")
                self.assertEqual([line.split()[0] for line in listed.stdout.splitlines()], units, listed.stderr)
                run = self.run_runner(*arguments, "--workers", "2")
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn(f"Ran {len(units)} test", run.stdout)
        # A module's own load_tests is given, in its worker, the pattern that found it, as discover gives it.
        for name in ("la", "lb"):
            self.module(f"test_{name}", f"""
                import unittest
                def load_tests(loader, tests, pattern):
                    class Given(unittest.TestCase):
                        def test_pattern(self): self.assertEqual(pattern, "test_{name}.py")
                    Given.__module__ = __name__
                    return loader.loadTestsFromTestCase(Given)
            """)
        run = self.run_runner("-p", "test_la.py", "-p", "test_lb.py", "--workers", "2")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 2 tests", run.stdout)

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_a_stopped_run_writes_what_its_finished_units_found(self) -> None:
        # One worker: the failing unit finishes before the hanging one starts; without it, none finishes.
        self.module("test_b", """
            import os, time, unittest
            class Hangs(unittest.TestCase):
                def test_wait(self):
                    with open(os.environ["TRACE"], "a") as trace:
                        trace.write(f"{os.getpid()}\\n")
                    time.sleep(60)
        """)
        finished = {
            "failed": """
                import unittest
                class Fails(unittest.TestCase):
                    def test_wrong(self): self.assertEqual(1, 2)
            """,
            "passed": """
                import unittest
                class Fails(unittest.TestCase):
                    def test_wrong(self): pass
            """,
            "none": "",
        }
        for first, body in finished.items():
            with self.subTest(finished_unit=first):
                (self.root / "failures.json").unlink(missing_ok=True)
                self.trace.unlink(missing_ok=True)
                self.module("test_a", body)
                runner = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", ".", "--workers", "1",
                                           "--failures", "failures.json"], cwd=self.root, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True, env={**os.environ, "TRACE": str(self.trace)})
                self.addCleanup(lambda runner=runner: runner.poll() is None and runner.kill())
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and not (self.trace.exists() and self.trace.read_text().strip()):
                    time.sleep(0.05)
                recorded = [int(word) for word in self.trace.read_text().split()]
                runner.send_signal(signal.SIGTERM)
                _, err = runner.communicate(timeout=30)
                self.assertEqual(runner.returncode, 130, err)
                self.assert_gone(recorded)
                if first == "none":
                    self.assertFalse((self.root / "failures.json").exists(), "no unit finished: nothing to say")
                    continue
                # A stop after passing units says so too: what ran, and that it was stopped, never no report.
                written = json.loads((self.root / "failures.json").read_text(encoding="utf-8"))
                self.assertIs(written["stopped"], True)
                found = self.read_failures()
                failed = ["suite.test_a.Fails.test_wrong"] if first == "failed" else []
                self.assertEqual([failure["id"] for failure in found["failures"]], failed)
                self.assertEqual(found["totals"], {"ran": 1, "failed": len(failed), "skipped": 0})

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_a_run_the_queue_stops_at_its_limit_leaves_a_report_naming_what_failed(self) -> None:
        # The queue's own stop: SIGTERM to the runner's group at its limit, then a grace before SIGKILL.
        self.module("test_a", """
            import unittest
            class Fails(unittest.TestCase):
                def test_wrong(self): self.assertEqual(1, 2)
        """)
        self.module("test_b", """
            import time, unittest
            class Hangs(unittest.TestCase):
                def test_wait(self): time.sleep(60)
        """)
        script = ("import json, sys; sys.path.insert(0, sys.argv[1]); import merge_queue; from pathlib import Path; "
                  "done = merge_queue.run_process(sys.argv[3:], cwd=Path(sys.argv[2]), env=dict(__import__('os').environ),"
                  " timeout=3); print(json.dumps({'timedOut': done.timed_out}))")
        queue = subprocess.run([sys.executable, "-B", "-c", script, str(READER.parent), str(self.root), sys.executable,
                                "-B", str(RUNNER), "-s", "suite", "-t", ".", "--workers", "1",
                                "--failures", "failures.json"],
                               cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(queue.returncode, 0, queue.stderr)
        self.assertEqual(json.loads(queue.stdout.splitlines()[-1]), {"timedOut": True})
        # Read as the queue reads a declared report: the failing test, over the units that ran.
        found = self.read_failures()
        self.assertEqual([failure["id"] for failure in found["failures"]], ["suite.test_a.Fails.test_wrong"])
        self.assertGreater(found["totals"]["ran"], 0)

    @unittest.skipIf(not hasattr(signal, "pthread_sigmask"), "signal masks are POSIX")
    def test_a_stop_while_a_unit_is_recorded_waits_until_what_it_found_is_in(self) -> None:
        runner = self.load_runner()
        self.module("test_a", """
            import unittest
            class Fails(unittest.TestCase):
                def test_wrong(self): self.assertEqual(1, 2)
        """)
        # unittest's -k filters through the shared default loader: this discovery is the runner's, unfiltered.
        with mock.patch.object(unittest.defaultTestLoader, "testNamePatterns", None):
            units, _ = runner.discover_units(str(self.root / "suite"), str(self.root), ["test_*.py"])
        self.assertEqual([unit["name"] for unit in units], ["suite.test_a.Fails"])
        reads = []

        def loads(text, *rest, **options):
            # The terminate lands as the runner reads the unit's result, after it took the unit off the running set.
            if not reads:
                signal.pthread_kill(threading.main_thread().ident, signal.SIGTERM)
            reads.append(text)
            return json.loads(text, *rest, **options)

        previous = signal.signal(signal.SIGTERM, runner._interrupt)
        self.addCleanup(signal.signal, signal.SIGTERM, previous)
        with mock.patch.object(runner, "json", types.SimpleNamespace(loads=loads, dumps=json.dumps)), \
                self.assertRaises(KeyboardInterrupt) as stopped:
            runner.run_suite(units, workers=1, top=str(self.root), out=io.StringIO())
        found = stopped.exception.combined
        self.assertEqual((list(found["units"]), found["testsRun"], [entry["test"] for entry in found["failures"]]),
                         (["suite.test_a.Fails"], 1, ["suite.test_a.Fails.test_wrong"]))

    def test_a_serial_unit_never_runs_beside_another(self) -> None:
        body = """
            import os, time, unittest
            def mark(name):
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(f"{name} start {time.time()}\\n")
                time.sleep(0.6)
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(f"{name} end {time.time()}\\n")
        """
        self.module("test_busy", body + """
            class A(unittest.TestCase):
                def test_a(self): mark("A")
            class B(unittest.TestCase):
                def test_b(self): mark("B")
            class Alone(unittest.TestCase):
                run_serially = True
                def test_alone(self): mark("Alone")
        """)
        self.module("test_whole", body + """
            RUN_SERIALLY = True
            class C(unittest.TestCase):
                def test_c(self): mark("C")
        """)
        self.module("test_more", body + """
            class D(unittest.TestCase):
                def test_d(self): mark("D")
        """)
        run = self.run_runner("--workers", "4")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        spans: dict[str, list[float]] = {}
        for line in self.trace.read_text().splitlines():
            name, _, moment = line.split()
            spans.setdefault(name, []).append(float(moment))
        self.assertEqual(set(spans), {"A", "B", "Alone", "C", "D"})
        overlapping = [(first, second) for first in ("Alone", "C") for second in spans if second != first
                       and spans[first][0] < spans[second][1] and spans[second][0] < spans[first][1]]
        self.assertEqual(overlapping, [], spans)
        # The others did share the machine.
        self.assertTrue(spans["A"][0] < spans["B"][1] and spans["B"][0] < spans["A"][1], spans)

    def quiet_suite(self) -> None:
        body = """
            import os, time, unittest
            def mark(name):
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(f"{name} start {time.time()}\\n")
                time.sleep(0.6)
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(f"{name} end {time.time()}\\n")
        """
        self.module("test_busy", body + """
            class A(unittest.TestCase):
                def test_a(self): mark("A")
            class B(unittest.TestCase):
                def test_b(self): mark("B")
            class E(unittest.TestCase):
                def test_e(self): mark("E")
            class F(unittest.TestCase):
                def test_f(self): mark("F")
            class Hushed(unittest.TestCase):
                run_quietly = True
                def test_hushed(self): mark("Hushed")
            class Alone(unittest.TestCase):
                run_quietly = True
                run_serially = True
                def test_alone(self): mark("Alone")
        """)
        self.module("test_hush", body + """
            RUN_QUIETLY = True
            class C(unittest.TestCase):
                def test_c(self): mark("C")
            class D(unittest.TestCase):
                def test_d(self): mark("D")
        """)

    def spans(self) -> dict[str, list[float]]:
        spans: dict[str, list[float]] = {}
        for line in self.trace.read_text().splitlines():
            name, _, moment = line.split()
            spans.setdefault(name, []).append(float(moment))
        return spans

    def busiest(self, spans: dict[str, list[float]], name: str) -> int:
        """The most units running at once at any moment ``name`` was."""
        start, end = spans[name]
        moments = [moment for begin, _finish in spans.values() for moment in (begin,) if start <= moment < end]
        return max(sum(1 for begin, finish in spans.values() if begin <= moment < finish) for moment in moments)

    def test_while_a_quiet_unit_runs_no_more_than_its_bound_run_in_all(self) -> None:
        self.quiet_suite()
        listed = self.run_runner("--list").stdout.splitlines()
        # A quiet module is a unit per class, and a class marked both ways runs alone.
        self.assertEqual(listed, ["suite.test_busy.A  1", "suite.test_busy.Alone  (serial)  1", "suite.test_busy.B  1",
                                  "suite.test_busy.E  1", "suite.test_busy.F  1", "suite.test_busy.Hushed  (quiet)  1",
                                  "suite.test_hush.C  (quiet)  1", "suite.test_hush.D  (quiet)  1"])
        run = self.run_runner("--workers", "3", "--quiet-workers", "2")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        spans = self.spans()
        self.assertEqual(set(spans), {"A", "B", "E", "F", "Hushed", "Alone", "C", "D"})
        quiet = ("Hushed", "C", "D")
        self.assertEqual(max(self.busiest(spans, name) for name in quiet), 2, spans)
        self.assertEqual(self.busiest(spans, "Alone"), 1, spans)
        # The quiet units start first, and the others fill in to their own bound once none is running.
        self.assertLess(min(spans[name][0] for name in quiet), min(spans[name][0] for name in "ABEF"), spans)
        self.assertEqual(max(self.busiest(spans, name) for name in "ABEF"), 3, spans)
        self.assertLess(max(spans[name][1] for name in spans if name != "Alone"), spans["Alone"][0], spans)

    def test_a_quiet_unit_runs_alone_with_one_quiet_worker(self) -> None:
        self.quiet_suite()
        run = self.run_runner("--workers", "4", "--quiet-workers", "1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        spans = self.spans()
        self.assertEqual({name: self.busiest(spans, name) for name in ("Hushed", "C", "D")},
                         {"Hushed": 1, "C": 1, "D": 1}, spans)
        refused = self.run_runner("--quiet-workers", "0")
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn("--quiet-workers must be at least 1", refused.stderr)

    def test_never_more_than_the_workers_run_beside_a_quiet_unit(self) -> None:
        self.quiet_suite()
        run = self.run_runner("--workers", "2", "--quiet-workers", "5")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        spans = self.spans()
        self.assertEqual(max(self.busiest(spans, name) for name in spans), 2, spans)

    def test_units_that_cannot_be_split_start_before_the_chunks_unless_timings_say_otherwise(self) -> None:
        body = """
            import os, unittest
            def mark(name):
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(name + "\\n")
        """
        self.module("test_a_split", body + """
            class Split(unittest.TestCase):
                def test_1(self): mark("split")
                def test_2(self): mark("split")
        """)
        self.module("test_b_whole", body + """
            class Whole(unittest.TestCase):
                @classmethod
                def setUpClass(cls): mark("whole")
                def test_1(self): pass
                def test_2(self): pass
        """)
        listed = self.run_runner("--list", "--chunk", "1").stdout.splitlines()
        self.assertEqual(listed, ["suite.test_a_split.Split[1/2]  1", "suite.test_a_split.Split[2/2]  1",
                                  "suite.test_b_whole.Whole  2"])
        run = self.run_runner("--workers", "1", "--chunk", "1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self.trace.read_text().split(), ["whole", "split", "split"])
        # An earlier run's times decide instead, when they are given.
        self.trace.unlink()
        timings = self.root / "timings.json"
        timings.write_text(json.dumps({"testTimes": {"suite.test_a_split.Split.test_1": 9.0,
                                                     "suite.test_b_whole.Whole.test_1": 1.0}}), encoding="utf-8")
        run = self.run_runner("--workers", "1", "--chunk", "1", "--timings-from", str(timings))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(self.trace.read_text().split(), ["split", "whole", "split"])

    def budget(self, **changed: object) -> Path:
        path = self.root / "budget.json"
        document = {"schemaVersion": "suite-budget/1", "workers": 2, "wallSeconds": 60, "serialSeconds": 60,
                    "unitSeconds": 60, **changed}
        path.write_text(json.dumps({name: value for name, value in document.items() if value is not None}),
                        encoding="utf-8")
        return path

    def slow_suite(self) -> None:
        self.module("test_slow", """
            import time, unittest
            class Alone(unittest.TestCase):
                run_serially = True
                def test_alone(self): time.sleep(0.3)
            class Beside(unittest.TestCase):
                def test_beside(self): pass
        """)

    def test_a_run_inside_its_budget_passes_and_says_what_each_limit_took(self) -> None:
        self.slow_suite()
        run = self.run_runner("--workers", "2", "--budget", str(self.budget()))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        lines = [line for line in run.stdout.splitlines() if "budget" in line.lower()]
        self.assertEqual(len(lines), 3, run.stdout)
        self.assertRegex(lines[0], r"^budget: the run took \d+s of 60s$")
        self.assertRegex(lines[1], r"^budget: the units that run alone took \d+s of 60s$")
        self.assertRegex(lines[2], r"^budget: the slowest unit, suite\.test_slow\.Alone, took \d+s of 60s$")
        # Without one, nothing is said of a budget.
        self.assertNotIn("budget", self.run_runner("--workers", "2").stdout.lower())

    def test_a_passing_run_over_any_one_limit_exits_3_and_names_it(self) -> None:
        self.slow_suite()
        over = {
            "wallSeconds": r"^OVER BUDGET: the run took \d+s, \d+s over its 0\.05s$",
            "serialSeconds": r"^OVER BUDGET: the units that run alone took \d+s, \d+s over its 0\.05s$",
            "unitSeconds": r"^OVER BUDGET: the slowest unit, suite\.test_slow\.Alone, took \d+s, \d+s over its 0\.05s$",
        }
        for limit, words in over.items():
            with self.subTest(limit):
                run = self.run_runner("--workers", "2", "--budget", str(self.budget(**{limit: 0.05})))
                self.assertEqual(run.returncode, 3, run.stdout + run.stderr)
                said = [line for line in run.stdout.splitlines() if line.startswith("OVER BUDGET")]
                self.assertEqual(len(said), 1, run.stdout)
                self.assertRegex(said[0], words)
                self.assertIn("\nOK\n", run.stdout)

    def test_a_failing_run_exits_1_whatever_its_budget(self) -> None:
        self.module("test_broken", """
            import unittest
            class Broken(unittest.TestCase):
                def test_fails(self): self.fail("broken")
        """)
        run = self.run_runner("--workers", "2", "--budget", str(self.budget(wallSeconds=0.05)))
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("OVER BUDGET: the run took", run.stdout)

    def test_a_budget_that_cannot_be_checked_is_a_usage_error_and_nothing_runs(self) -> None:
        self.slow_suite()
        (self.root / "not.json").write_text("{", encoding="utf-8")
        absent, broken = self.root / "absent.json", self.root / "not.json"
        refusals = {
            "part of the suite": (["--workers", "2", "-p", "test_slow.py"], {}, "--budget is for the whole suite"),
            # Any -p, even the default's own pattern, names part of the suite.
            "the default pattern named": (["--workers", "2", "-p", "test_*.py"], {}, "--budget is for the whole suite"),
            "another worker count": (["--workers", "3"], {}, "is measured with --workers 2"),
            "no file": (["--workers", "2"], absent, "cannot be read as a budget"),
            "not JSON": (["--workers", "2"], broken, "cannot be read as a budget"),
            "another schema": (["--workers", "2"], {"schemaVersion": "suite-budget/2"}, "is not a suite-budget/1 file"),
            "a limit left out": (["--workers", "2"], {"serialSeconds": None}, "serialSeconds is not a number above 0"),
            "a limit of nothing": (["--workers", "2"], {"unitSeconds": 0}, "unitSeconds is not a number above 0"),
            "a limit that is not a number": (["--workers", "2"], {"wallSeconds": True},
                                             "wallSeconds is not a number above 0"),
        }
        for name, (arguments, budget, words) in refusals.items():
            with self.subTest(name):
                path = budget if isinstance(budget, Path) else self.budget(**budget)
                run = self.run_runner(*arguments, "--budget", str(path))
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertIn(words, run.stderr)
                self.assertNotIn("unit timeout:", run.stdout, "the run started")

    def load_runner(self):
        spec = importlib.util.spec_from_file_location("run_tests_for_direct_git", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        return runner

    def test_where_git_is_only_a_launcher_the_workers_path_starts_with_git_s_own_programs(self) -> None:
        runner = self.load_runner()
        programs = self.root / "git-core"
        programs.mkdir()
        (programs / "git").write_text("#!/bin/sh\n", encoding="utf-8")
        (programs / "git").chmod(0o755)
        asked: list[list[str]] = []

        def exec_path(argv, **_options):
            asked.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=f"{programs}\n", stderr="")

        before = {"PATH": "/usr/bin:/bin", "KEPT": "as it was"}
        with mock.patch.object(runner.sys, "platform", "darwin"), \
                mock.patch.object(runner.shutil, "which", return_value="/usr/bin/git"), \
                mock.patch.object(runner.subprocess, "run", side_effect=exec_path):
            after = runner._direct_git(dict(before))
            self.assertEqual(after, {"PATH": f"{programs}{os.pathsep}/usr/bin:/bin", "KEPT": "as it was"})
            self.assertEqual(asked, [["/usr/bin/git", "--exec-path"]])
            # No real git where it says: the launcher stays.
            (programs / "git").unlink()
            self.assertEqual(runner._direct_git(dict(before)), before)
        refusals = {
            "another platform": ("linux", "/usr/bin/git", exec_path),
            "a git of the machine's own": ("darwin", "/opt/homebrew/bin/git", exec_path),
            "no git": ("darwin", None, exec_path),
            "a launcher that cannot run": ("darwin", "/usr/bin/git", OSError("no launcher")),
            "a launcher that hangs": ("darwin", "/usr/bin/git", subprocess.TimeoutExpired("git", 60)),
        }
        (programs / "git").write_text("#!/bin/sh\n", encoding="utf-8")
        (programs / "git").chmod(0o755)
        for name, (platform, found, answer) in refusals.items():
            with self.subTest(name), mock.patch.object(runner.sys, "platform", platform), \
                    mock.patch.object(runner.shutil, "which", return_value=found), \
                    mock.patch.object(runner.subprocess, "run", side_effect=answer):
                self.assertEqual(runner._direct_git(dict(before)), before)

    def test_a_worker_runs_the_same_git_as_the_runner(self) -> None:
        self.module("test_git", """
            import os, shutil, subprocess, unittest
            class Git(unittest.TestCase):
                def test_git(self):
                    version = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout
                    with open(os.environ["TRACE"], "a") as trace:
                        trace.write(f"{shutil.which('git')}\\n{version}")
        """)
        run = self.run_runner()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        found, version = self.trace.read_text().splitlines()
        self.assertEqual(version, subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip())
        if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
            self.assertNotEqual(found, "/usr/bin/git", "the worker still calls the launcher")
        else:
            self.assertEqual(found, shutil.which("git"))

    def interrupted_run(self, *signals: int) -> tuple[subprocess.Popen, str, list[int]]:
        # Each worker ignores SIGTERM and leaves a grandchild in its group that ignores it too.
        self.module("test_slow", """
            import os, signal, subprocess, sys, time, unittest
            def hold():
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                child = subprocess.Popen([sys.executable, "-c",
                    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"])
                with open(os.environ["TRACE"] + ".kept", "a") as kept:
                    kept.write(os.environ.get("AGENT_SKILLS_RUN_CODE_CACHE", "") + "\\n")
                # A shared release, kept read-only as the run's releases are.
                shared = os.path.join(os.environ["AGENT_SKILLS_RUN_RELEASES"], f"release-{os.getpid()}")
                os.mkdir(shared)
                open(os.path.join(shared, "file"), "w").close()
                os.chmod(os.path.join(shared, "file"), 0o444)
                os.chmod(shared, 0o555)
                with open(os.environ["TRACE"] + ".releases", "a") as releases:
                    releases.write(os.environ["AGENT_SKILLS_RUN_RELEASES"] + "\\n")
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(f"{os.getpid()} {child.pid}\\n")
                time.sleep(60)
            class Slow(unittest.TestCase):
                def test_wait(self): hold()
            class Slower(unittest.TestCase):
                def test_wait(self): hold()
        """)
        runner = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", ".", "--workers", "2"],
                                  cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, "TRACE": str(self.trace)})
        recorded: list[int] = []

        def stop_recorded() -> None:
            # Only the workers this test's runner started, by the pids they wrote.
            for pid in recorded:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

        self.addCleanup(stop_recorded)
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.trace.exists():
                recorded[:] = [int(word) for word in self.trace.read_text().split()]
                if len(recorded) == 4:
                    break
            time.sleep(0.05)
        self.assertEqual(len(recorded), 4, "both workers and their children started")
        for signum in signals:
            runner.send_signal(signum)
            time.sleep(0.3)
        _, err = runner.communicate(timeout=30)
        return runner, err, recorded

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_an_interrupt_stops_every_worker_and_what_it_started_and_exits_non_zero(self) -> None:
        for signals in ((signal.SIGINT,), (signal.SIGINT, signal.SIGINT), (signal.SIGTERM,)):
            with self.subTest(signals=signals):
                kept = Path(f"{self.trace}.kept")
                releases = Path(f"{self.trace}.releases")
                for written in (self.trace, kept, releases):
                    if written.exists():
                        written.unlink()
                runner, err, recorded = self.interrupted_run(*signals)
                self.assertEqual(runner.returncode, 130, err)
                self.assertIn("interrupted", err)
                self.assert_gone(recorded)
                # The run's kept code went with it.
                folders = set(kept.read_text().split())
                self.assertEqual(len(folders), 1, folders)
                self.assertFalse(Path(folders.pop()).exists())
                # And so did its shared releases, read-only as they are.
                shared = set(releases.read_text().split())
                self.assertEqual(len(shared), 1, shared)
                self.assertFalse(Path(shared.pop()).exists())

    def test_each_run_keeps_code_in_a_folder_of_its_own_that_goes_when_it_passes_or_fails(self) -> None:
        # Two runs at once: one that passes, and waits for the other to have finished before it looks again at its own
        # folder, and one that fails. Neither shares the other's folder, and the first to end removes only its own.
        done = self.root / "failing-done"
        (self.root / "other").mkdir()
        (self.root / "other" / "__init__.py").write_text("")
        recording = """
            import os, time, unittest
            from pathlib import Path
            def kept():
                folder = os.environ["AGENT_SKILLS_RUN_CODE_CACHE"]
                with open(os.environ["TRACE"], "a") as trace:
                    trace.write(folder + "\\n")
                return Path(folder)
            def released():
                folder = os.environ["AGENT_SKILLS_RUN_RELEASES"]
                shared = os.path.join(folder, "release")
                os.mkdir(shared)
                open(os.path.join(shared, "file"), "w").close()
                os.chmod(os.path.join(shared, "file"), 0o444)
                os.chmod(shared, 0o555)
                with open(os.environ["TRACE"] + ".releases", "a") as trace:
                    trace.write(folder + "\\n")
                return Path(folder)
        """
        self.module("test_passes", recording + f"""
            class Passes(unittest.TestCase):
                def test_its_folder_outlasts_the_other_run(self):
                    folder = kept()
                    releases = released()
                    self.assertTrue(folder.is_dir())
                    deadline = time.monotonic() + 60
                    while not Path({str(done)!r}).exists() and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertTrue(folder.is_dir())
                    self.assertTrue((releases / "release" / "file").is_file())
        """)
        (self.root / "other" / "test_fails.py").write_text(textwrap.dedent(recording + """
            class Fails(unittest.TestCase):
                def test_fails(self):
                    self.assertTrue(kept().is_dir())
                    self.assertTrue(released().is_dir())
                    self.fail("on purpose")
        """), encoding="utf-8")
        env = {**os.environ, "TRACE": str(self.trace)}
        passing = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", "."], cwd=self.root,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        self.addCleanup(lambda: passing.poll() is None and passing.kill())
        failing = subprocess.run([sys.executable, "-B", str(RUNNER), "-s", "other", "-t", "."], cwd=self.root,
                                 capture_output=True, text=True, env=env, timeout=120)
        done.write_text("")
        _, err = passing.communicate(timeout=120)
        self.assertEqual((failing.returncode, passing.returncode), (1, 0), failing.stderr + err)
        folders = self.trace.read_text().split()
        self.assertEqual(len(folders), 2, folders)
        self.assertNotEqual(*folders)
        self.assertEqual([Path(folder).exists() for folder in folders], [False, False])
        # Each run's shared releases too, read-only as they are: its own, and only its own.
        shared = Path(f"{self.trace}.releases").read_text().split()
        self.assertEqual(len(shared), 2, shared)
        self.assertNotEqual(*shared)
        self.assertEqual([Path(folder).exists() for folder in shared], [False, False])

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_a_worker_is_asked_to_stop_before_it_is_killed(self) -> None:
        marker = self.root / "asked"
        self.module("test_polite", f"""
            import os, signal, sys, time, unittest
            class Polite(unittest.TestCase):
                def test_wait(self):
                    def asked(signum, frame):
                        open({str(marker)!r}, "w").write("asked")
                        sys.exit(0)
                    signal.signal(signal.SIGTERM, asked)
                    with open(os.environ["TRACE"], "a") as trace:
                        trace.write(f"{{os.getpid()}}\\n")
                    time.sleep(60)
        """)
        runner = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", "."], cwd=self.root,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, "TRACE": str(self.trace)})
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (self.trace.exists() and self.trace.read_text().strip()):
            time.sleep(0.05)
        recorded = [int(word) for word in self.trace.read_text().split()]
        runner.send_signal(signal.SIGINT)
        runner.communicate(timeout=30)
        self.assertEqual(runner.returncode, 130)
        self.assertTrue(marker.exists(), "the worker got SIGTERM, and time to act on it, before any SIGKILL")
        self.assert_gone(recorded)

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_a_terminate_during_discovery_stops_the_run(self) -> None:
        self.signal_during_discovery(signal.SIGTERM)

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_an_interrupt_during_discovery_stops_the_run(self) -> None:
        self.signal_during_discovery(signal.SIGINT)

    def signal_during_discovery(self, signum: int) -> None:
        """The test loader takes an interrupt raised while it imports a module for that module's import failure."""
        started, ran = self.root / "importing", self.root / "ran"
        self.module("test_slow_import", f"""
            import pathlib, time, unittest
            pathlib.Path({str(started)!r}).write_text("x")
            time.sleep(5)
            class Slow(unittest.TestCase):
                def test_runs(self):
                    pathlib.Path({str(ran)!r}).write_text("x")
        """)
        runner = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", "."], cwd=self.root,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, "TRACE": str(self.trace)})
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 60
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(started.exists(), "discovery reached the slow import")
        runner.send_signal(signum)
        out, err = runner.communicate(timeout=60)
        self.assertEqual(runner.returncode, 130, out + err)
        self.assertIn("interrupted", err)
        self.assertFalse(ran.exists(), "no test ran after the interrupt")
        self.assertNotIn("unit timeout:", out, "the run never started")

    def test_an_interrupt_raised_outside_an_import_during_discovery_exits_130(self) -> None:
        spec = importlib.util.spec_from_file_location("run_tests_for_discovery_interrupt", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.passing_suite()
        errors = io.StringIO()
        with mock.patch.object(runner, "discover_units", side_effect=KeyboardInterrupt), \
                mock.patch.object(runner, "run_suite") as run_suite, contextlib.redirect_stderr(errors):
            code = runner.main(["-s", str(self.root / "suite"), "-t", str(self.root)])
        self.assertEqual(code, 130)
        self.assertIn("interrupted", errors.getvalue())
        run_suite.assert_not_called()

    def assert_gone(self, recorded: list[int]) -> None:
        for pid in recorded:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                self.fail(f"worker {pid} survived the interrupt")

    def test_timings_are_written_per_unit_module_and_test(self) -> None:
        self.passing_suite()
        run = self.run_runner("--timings", "timings.json")
        self.assertEqual(run.returncode, 0, run.stdout)
        timings = json.loads((self.root / "timings.json").read_text())
        self.assertEqual(timings["tests"], 7)
        self.assertEqual(set(timings["units"]), {"suite.test_alpha.One", "suite.test_alpha.Two", "suite.test_beta"})
        ordered = self.run_runner("--timings-from", "timings.json", "--workers", "1")
        self.assertEqual(ordered.returncode, 0, ordered.stdout)
        self.assertEqual(set(timings["modules"]), {"suite.test_alpha", "suite.test_beta"})
        self.assertIn("suite.test_alpha.One.test_a", timings["testTimes"])
        self.assertGreater(timings["total"], 0)
        # Outside a git checkout nothing says which commit it ran at.
        self.assertEqual((timings["commit"], timings["clean"]), (None, None))

    def test_ids_are_listed_and_timings_name_the_commit_and_whether_its_tree_was_clean(self) -> None:
        self.passing_suite()
        listed = self.run_runner("--list-ids")
        self.assertEqual((listed.returncode, listed.stderr), (0, ""))
        self.assertEqual(listed.stdout.splitlines(), [
            "suite.test_alpha.One.test_a", "suite.test_alpha.One.test_b", "suite.test_alpha.Two.test_c",
            "suite.test_alpha.Two.test_d", "suite.test_alpha.Two.test_e", "suite.test_beta.Four.test_g",
            "suite.test_beta.Three.test_f"])
        git = lambda *args: subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c",
                                            "user.email=t@example.com", *args], check=True, capture_output=True,
                                           text=True).stdout.strip()
        git("init", "--quiet")
        quieten(self.root)
        git("add", "-A")
        git("commit", "--quiet", "-m", "suite")
        head = git("rev-parse", "HEAD")
        run = self.run_runner("--timings", "timings.json")
        self.assertEqual(run.returncode, 0, run.stdout)
        timings = json.loads((self.root / "timings.json").read_text())
        self.assertEqual((timings["commit"], timings["clean"]), (head, True))
        # The timings file it wrote is a change now, so the tree is no longer clean.
        spec = importlib.util.spec_from_file_location("run_tests_checkout_state", RUNNER)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        self.assertEqual(runner.checkout_state(str(self.root)), (head, False))

    def outcomes_suite(self) -> None:
        """A test for each way one can end up run, skipped or never reported."""
        self.module("test_mixed", """
            import os, sys, unittest
            class Method(unittest.TestCase):
                def test_runs(self): pass
                @unittest.skip(ImportError("the method"))
                def test_skips(self): pass
                def test_skips_one_subtest(self):
                    for number in (1, 2):
                        with self.subTest(number=number):
                            if number == 1: self.skipTest("one case")
            @unittest.skip("the class")
            class Decorated(unittest.TestCase):
                def test_one(self): pass
                def test_two(self): pass
            class ClassSkips(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("its fixture")
                def test_one(self): pass
                def test_two(self): pass
            class Dies(unittest.TestCase):
                def test_exits(self): os._exit(7)
                def test_never(self): pass
            class Twice(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    if "suite.test_shared" in sys.modules: raise unittest.SkipTest("run elsewhere")
                def test_runs_in_one_unit_of_two(self): pass
        """)
        # Its module fixture keeps it one unit, which runs the imported class again.
        self.module("test_shared", """
            import unittest
            from suite.test_mixed import Twice
            def tearDownModule(): raise unittest.SkipTest("too late to skip a test")
            class Fails(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError("no fixture")
                def test_one(self): pass
                def test_two(self): pass
            class Fine(unittest.TestCase):
                def test_runs(self): pass
        """)
        self.module("test_module_skips", """
            import unittest
            def setUpModule(): raise unittest.SkipTest("the module")
            class Any(unittest.TestCase):
                def test_one(self): pass
        """)
        self.module("test_import_skips", """
            import unittest
            raise unittest.SkipTest("not on this platform")
        """)

    def test_timings_name_every_discovered_test_as_run_skipped_or_unreported(self) -> None:
        self.outcomes_suite()
        run = self.run_runner("--workers", "3", "--timings", "timings.json")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        timings = json.loads((self.root / "timings.json").read_text())
        ran = {"suite.test_mixed.Method.test_runs", "suite.test_mixed.Method.test_skips_one_subtest",
               "suite.test_mixed.Twice.test_runs_in_one_unit_of_two", "suite.test_shared.Fine.test_runs"}
        skipped = {"suite.test_mixed.Method.test_skips": "the method",
                   "suite.test_mixed.Decorated.test_one": "the class",
                   "suite.test_mixed.Decorated.test_two": "the class",
                   "suite.test_mixed.ClassSkips.test_one": "its fixture",
                   "suite.test_mixed.ClassSkips.test_two": "its fixture",
                   "suite.test_module_skips.Any.test_one": "the module",
                   "suite.test_import_skips": "not on this platform"}
        unreported = {"suite.test_mixed.Dies.test_exits": "its worker crashed, exit 7",
                      "suite.test_mixed.Dies.test_never": "its worker crashed, exit 7",
                      "suite.test_shared.Fails.test_one": "setUpClass failed: RuntimeError: no fixture",
                      "suite.test_shared.Fails.test_two": "setUpClass failed: RuntimeError: no fixture"}
        self.assertEqual(timings["skippedTests"], skipped)
        self.assertEqual(timings["unreportedTests"], unreported)
        self.assertEqual(set(timings["testTimes"]) - set(timings["skippedTests"]), ran)
        self.assertEqual(timings["discoveredTests"], sorted([*ran, *skipped, *unreported]))
        # What today's readers take: each started test's time, a decorated skip's included, and the counts beside them.
        started = {test for test in skipped if ".Method." in test or ".Decorated." in test}
        self.assertEqual(set(timings["testTimes"]), ran | started)
        self.assertEqual(timings["tests"], 8)
        self.assertEqual(timings["workers"], 3)
        self.assertEqual(set(timings["modules"]), {"suite.test_mixed", "suite.test_shared"})
        self.assertEqual(set(timings["units"]), {
            *(f"suite.test_mixed.{name}" for name in ("Method", "Decorated", "ClassSkips", "Dies", "Twice")),
            "suite.test_shared", "suite.test_module_skips", "suite.test_import_skips"})

    def test_removing_any_one_test_removes_its_id_from_the_discovered_ones(self) -> None:
        self.outcomes_suite()
        # One process, and no unit is run: the ids come from the units discovery found, never from a result.
        script = textwrap.dedent("""
            import importlib.util, json, pathlib, re, sys
            spec = importlib.util.spec_from_file_location("run_tests_runner", sys.argv[1])
            runner = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(runner)
            def discovered():
                for name in [name for name in sys.modules if name.split(".")[0] == "suite"]:
                    del sys.modules[name]
                importlib.invalidate_caches()
                units, _ = runner.discover_units("suite", ".", "test_*.py")
                runner.write_timings("timings.json", runner.empty_result(), 0, 1, units)
                return set(json.loads(pathlib.Path("timings.json").read_text())["discoveredTests"])
            whole, removed = discovered(), []
            for path in sorted(pathlib.Path("suite").glob("test_*.py")):
                source = path.read_text()
                tests = list(re.finditer(r"def (?=test_)", source))
                for test in tests:
                    path.write_text(source[:test.end()] + "gone_" + source[test.end():])
                    removed.append(sorted(whole - discovered()))
                if not tests:
                    path.unlink()
                    removed.append(sorted(whole - discovered()))
                path.write_text(source)
            print(json.dumps({"whole": sorted(whole), "removed": removed}))
        """)
        run = subprocess.run([sys.executable, "-B", "-c", script, str(RUNNER)], cwd=self.root, capture_output=True,
                             text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        found = json.loads(run.stdout)
        self.assertEqual(len(found["whole"]), 15)
        self.assertEqual(sorted(found["removed"]), [[test] for test in found["whole"]])

    def test_a_module_s_own_load_tests_builds_the_tests_it_runs(self) -> None:
        self.passing_suite()
        self.module("test_params", """
            import unittest
            class P(unittest.TestCase):
                def __init__(self, n=0):
                    super().__init__("runTest")
                    self.n = n
                def runTest(self):
                    self.assertLess(self.n, 10)
            def load_tests(loader, tests, pattern):
                return unittest.TestSuite(P(n) for n in (1, 2, 30))
        """)
        run, reference = self.run_runner("--workers", "3"), self.discover()
        self.assertEqual((run.returncode, reference.returncode), (1, 1), run.stdout)
        self.assertIn("Ran 10 tests", run.stdout)
        self.assertIn("FAILED (failures=1", run.stdout, "only the n=30 instance fails, as under discover")

    def test_a_module_that_skips_itself_on_import_is_one_skipped_test(self) -> None:
        self.passing_suite()
        self.module("test_skipped", """
            import unittest
            raise unittest.SkipTest("not on this platform")
        """)
        run, reference = self.run_runner(), self.discover()
        self.assertEqual((run.returncode, reference.returncode), (0, 0), run.stdout + run.stderr)
        self.assertIn("Ran 8 tests", run.stdout)
        self.assertIn("OK (skipped=2, expected failures=1)", run.stdout)

    def test_the_run_leaves_no_files_behind(self) -> None:
        self.passing_suite()
        scratch = self.root / "tmp"
        scratch.mkdir()
        run = subprocess.run([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", "."], cwd=self.root,
                             capture_output=True, text=True, timeout=120, env={**os.environ, "TMPDIR": str(scratch)})
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_a_relative_top_level_directory_means_the_same_to_every_worker(self) -> None:
        nested = self.root / "sub"
        nested.mkdir()
        (self.root / "suite").rename(nested / "suite")
        self.module = lambda name, body: (nested / "suite" / f"{name}.py").write_text(textwrap.dedent(body))
        self.passing_suite()
        run = subprocess.run([sys.executable, "-B", str(RUNNER), "-s", "sub/suite", "-t", "sub"], cwd=self.root,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Ran 7 tests", run.stdout)

    def test_entering_the_test_package_stops_bytecode_for_it_and_what_it_starts(self) -> None:
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"}
        script = "import os, sys, tests; print(sys.dont_write_bytecode, os.environ.get('PYTHONDONTWRITEBYTECODE'))"
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60, env=environment)
        self.assertEqual(done.stdout.split(), ["True", "1"], done.stderr)

    def test_no_tests_is_no_pass(self) -> None:
        self.passing_suite()
        run, reference = self.run_runner("-p", "nothing_*.py", "--failures", "failures.json"), subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "suite", "-t", ".", "-p", "nothing_*.py"],
            cwd=self.root, capture_output=True, text=True, timeout=120)
        # unittest itself reports an empty run as a failure only from Python 3.12.
        self.assertEqual((run.returncode, reference.returncode), (5, 5 if sys.version_info >= (3, 12) else 0), run.stdout)
        self.assertIn("NO TESTS RAN", run.stdout)
        # Nothing ran, so there is nothing to report: a reader finds no report rather than "0 of 0 failed".
        self.assertFalse((self.root / "failures.json").exists())

    def test_a_serial_module_and_a_class_with_only_a_teardown_stay_whole(self) -> None:
        self.module("test_serial_module", """
            import unittest
            RUN_SERIALLY = True
            class First(unittest.TestCase):
                def test_a(self): pass
                def test_b(self): pass
            class Second(unittest.TestCase):
                def test_c(self): pass
        """)
        self.module("test_teardown", """
            import unittest
            class Closing(unittest.TestCase):
                @classmethod
                def tearDownClass(cls): pass
                def test_x(self): pass
                def test_y(self): pass
        """)
        listed = self.run_runner("--list", "--chunk", "1").stdout.splitlines()
        self.assertIn("suite.test_serial_module  (serial)  3", listed)
        self.assertIn("suite.test_teardown.Closing  2", listed)

    def test_timings_from_start_the_slowest_unit_first(self) -> None:
        self.passing_suite()
        earlier = {"testTimes": {"suite.test_beta.Four.test_g": 50.0, "suite.test_alpha.One.test_a": 1.0}}
        (self.root / "earlier.json").write_text(json.dumps(earlier))
        run = self.run_runner("--timings-from", "earlier.json", "--workers", "1")
        self.assertEqual(run.returncode, 0, run.stdout)
        started = [line.split()[1] for line in run.stdout.splitlines() if line.startswith(("ok", "FAIL"))]
        self.assertEqual(started[:2], ["suite.test_beta", "suite.test_alpha.One"], run.stdout)

    @unittest.skipIf(os.name == "nt", "signal masks are POSIX")
    def test_a_test_runs_with_no_signal_blocked_and_can_stop_its_own_child(self) -> None:
        self.module("test_signals", """
            import signal, subprocess, sys, unittest
            class Signals(unittest.TestCase):
                def test_nothing_blocked(self):
                    blocked = signal.pthread_sigmask(signal.SIG_BLOCK, set())
                    self.assertFalse({signal.SIGINT, signal.SIGTERM} & blocked, blocked)
                def test_a_child_stops_when_asked(self):
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                    child.terminate()
                    self.assertEqual(child.wait(timeout=10), -signal.SIGTERM)
        """)
        run = self.run_runner()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX here")
    def test_a_hung_unit_times_out_named_and_the_rest_of_the_run_completes(self) -> None:
        self.passing_suite()
        self.module("test_hang", """
            import os, signal, subprocess, sys, time, unittest
            class Hang(unittest.TestCase):
                def test_forever(self):
                    # A child that ignores SIGTERM, in the worker's group: both must be gone afterwards.
                    child = subprocess.Popen([sys.executable, "-c",
                        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"])
                    with open(os.environ["TRACE"], "a") as trace:
                        trace.write(f"{os.getpid()} {child.pid}\\n")
                    time.sleep(120)
        """)
        started = time.monotonic()
        run = self.run_runner("--workers", "2", "--unit-timeout", "3", "--failures", "failures.json",
                              "--progress", "progress.json", "--timings", "timings.json")
        elapsed = time.monotonic() - started
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn("ERROR: suite.test_hang.Hang (timed out after 3s)", run.stdout)
        self.assertEqual(self.named(run), ["suite.test_hang.Hang"])
        self.assertEqual([(failure["id"], failure["message"]) for failure in self.read_failures()["failures"]],
                         [("suite.test_hang.Hang", "it timed out after 3s")])
        self.assertIn("suite.test_hang.Hang.test_forever", run.stdout)
        self.assertIn("timed out=1", run.stdout)
        self.assertIn("Ran 7 tests", run.stdout, "every other unit completed")
        self.assertLess(elapsed, 30)
        timings = json.loads((self.root / "timings.json").read_text())
        self.assertIn("suite.test_hang.Hang.test_forever", timings["discoveredTests"])
        self.assertEqual(timings["unreportedTests"], {"suite.test_hang.Hang.test_forever": "it timed out after 3s"})
        # The timed-out unit counts as done in the progress record, and its failure keeps the unit's log.
        progress = json.loads((self.root / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual(progress["units"]["done"], progress["units"]["total"])
        [late] = [failure for failure in progress["found"]["failures"] if failure["id"] == "suite.test_hang.Hang"]
        self.assertTrue(Path(late["log"]).is_absolute())
        self.assertEqual(Path(late["log"]).parent.resolve(), (self.root / "progress.json.logs").resolve())
        self.assertTrue(Path(late["log"]).exists())
        self.assert_gone([int(word) for word in self.trace.read_text().split()])

    @unittest.skipIf(os.name == "nt", "process groups are POSIX here")
    def test_a_run_whose_only_unit_hangs_times_out_named_by_its_tests(self) -> None:
        self.module("test_only", """
            import sys, time, unittest
            class Hang(unittest.TestCase):
                def test_first(self):
                    print("about to hang", file=sys.stderr, flush=True)
                    time.sleep(120)
                def test_second(self):
                    pass
        """)
        run = self.run_runner("--unit-timeout", "2", "--chunk", "1")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertNotIn("NO TESTS RAN", run.stdout)
        self.assertIn("TIMED OUT suite.test_only.Hang[1/2] (after 2s)", run.stdout, "the live line")
        self.assertIn("ERROR: suite.test_only.Hang[1/2] (timed out after 2s)", run.stdout)
        self.assertIn("  suite.test_only.Hang.test_first", run.stdout, "named by its test, not its class")
        self.assertIn("time.sleep(120)", run.stdout, "with its log, which shows where it hung")
        self.assertIn("Ran 1 test", run.stdout)

    @unittest.skipIf(os.name == "nt", "signals the runner")
    def test_an_interrupt_while_a_unit_is_being_stopped_still_stops_the_run(self) -> None:
        self.module("test_stubborn", """
            import os, signal, time, unittest
            class Stubborn(unittest.TestCase):
                def test_hang(self):
                    signal.signal(signal.SIGTERM, signal.SIG_IGN)
                    with open(os.environ["TRACE"], "a") as trace:
                        trace.write(f"{os.getpid()}\\n")
                    time.sleep(120)
            class Busy(unittest.TestCase):
                def test_wait(self):
                    time.sleep(30)
        """)
        runner = subprocess.Popen([sys.executable, "-B", str(RUNNER), "-s", "suite", "-t", ".", "--workers", "2",
                                   "--unit-timeout", "1", "--progress", "progress.json", "--failures", "failures.json"],
                                  cwd=self.root,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env={**os.environ, "TRACE": str(self.trace)})
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (self.trace.exists() and self.trace.read_text().strip()):
            time.sleep(0.05)
        recorded = [int(word) for word in self.trace.read_text().split()]
        # The unit's limit passes at one second; its worker ignores SIGTERM, so its stop lasts the grace.
        time.sleep(2.2)
        started = time.monotonic()
        runner.send_signal(signal.SIGINT)
        _, err = runner.communicate(timeout=30)
        self.assertEqual(runner.returncode, 130, err)
        self.assertLess(time.monotonic() - started, 15, "not after the rest of the run")
        self.assert_gone(recorded)
        # Its progress record is left final and stopped, so nothing reads it as a run still going.
        left = json.loads((self.root / "progress.json").read_text(encoding="utf-8"))
        self.assertEqual((left["final"], left["stopped"], left["units"]["total"]), (True, True, 2))
        # The interrupt landed in a stop of timed-out units, the busy one's or both's as they expired, and waited
        # until they were recorded: no unit finished otherwise, so the report exists only because they were.
        written = json.loads((self.root / "failures.json").read_text(encoding="utf-8"))
        self.assertIs(written["stopped"], True)
        found = [(failure["id"], failure["message"]) for failure in self.read_failures()["failures"]]
        self.assertTrue(found and all(message == "it timed out after 1s" for _id, message in found), found)
        self.assertLessEqual({identifier for identifier, _message in found},
                             {"suite.test_stubborn.Busy", "suite.test_stubborn.Stubborn"})

    def test_the_unit_timeout_defaults_from_earlier_timings_and_the_option_overrides_it(self) -> None:
        self.passing_suite()
        slow = {"testTimes": {"suite.test_beta.Four.test_g": 100.0, "suite.test_beta.Three.test_f": 20.0,
                              "suite.test_alpha.One.test_a": 1.0}}
        # A unit whose recorded wall time, fixtures included, exceeds its tests' sum.
        setup = {"testTimes": {"suite.test_alpha.One.test_a": 1.0}, "units": {"suite.test_alpha.One": 90.0}}
        (self.root / "setup.json").write_text(json.dumps(setup))
        fast = {"testTimes": {"suite.test_alpha.One.test_a": 1.0}}
        (self.root / "slow.json").write_text(json.dumps(slow))
        (self.root / "fast.json").write_text(json.dumps(fast))
        (self.root / "nothing.json").write_text(json.dumps({"testTimes": {"other.module.Test.test_x": 99.0}}))
        # A negative time is dropped, not summed against the rest of its unit.
        (self.root / "negative.json").write_text(json.dumps(
            {"testTimes": {"suite.test_alpha.One.test_a": -500.0, "suite.test_alpha.One.test_b": 100.0}}))
        # Only unusable times for current tests: boolean, too large to multiply.
        (self.root / "boolean.json").write_text(json.dumps({"testTimes": {"suite.test_alpha.One.test_a": True}}))
        (self.root / "huge.json").write_text(json.dumps({"units": {"suite.test_beta": 1e308}}))
        (self.root / "garbled.json").write_text("not json")
        for extra, expected in ((("--timings-from", "slow.json"), "unit timeout: 600s"),
                                (("--timings-from", "fast.json"), "unit timeout: 300s"),
                                (("--timings-from", "slow.json", "--unit-timeout", "42"), "unit timeout: 42s"),
                                ((), "unit timeout: 1800s"),
                                (("--unit-timeout", "0"), "unit timeout: none"),
                                (("--timings-from", "missing.json"),
                                 "unit timeout: 1800s (default: missing.json could not be read)"),
                                (("--timings-from", "garbled.json"),
                                 "unit timeout: 1800s (default: garbled.json could not be read)"),
                                (("--timings-from", "negative.json"), "unit timeout: 500s"),
                                (("--timings-from", "boolean.json"), "unit timeout: 1800s (default: boolean.json"),
                                (("--timings-from", "huge.json"), "unit timeout: 1800s (default: huge.json"),
                                (("--timings-from", "setup.json"), "unit timeout: 450s"),
                                (("--timings-from", "nothing.json"),
                                 "unit timeout: 1800s (default: nothing.json records no usable time")):
            with self.subTest(extra=extra):
                run = self.run_runner(*extra)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertIn(expected, run.stdout)
                self.assertEqual(run.stdout.count("unit timeout:"), 1, "one line states the limit")
        for bad in ("-1", "inf", "nan"):
            self.assertEqual(self.run_runner("--unit-timeout", bad).returncode, 2, bad)

    def test_workers_below_one_are_a_usage_error(self) -> None:
        self.passing_suite()
        self.assertEqual(self.run_runner("--workers", "0").returncode, 2)


if __name__ == "__main__":
    unittest.main()
