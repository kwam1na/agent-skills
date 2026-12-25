"""scripts/measure-test-writes.py counts what each test module writes to temp folders, and what it leaves there."""

from __future__ import annotations

import errno
import importlib.util
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "measure-test-writes.py"


def _load():
    spec = importlib.util.spec_from_file_location("measure_test_writes", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


measure = _load()
# A loaded machine can drop the write counter's events or deliver them too late; a case measures that many times.
WHOLE_ATTEMPTS = 3


def events_arrive() -> bool:
    """Whether FSEvents delivers a file event at all just now: a fresh marker's, within the script's own settle bound."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        settle = measure.Settle(root)
        watch = measure.Watch(root, lambda path, _flags: settle.saw(path))
        try:
            return settle()
        finally:
            watch.stop()


def not_whole(result: subprocess.CompletedProcess, counts: dict | None) -> list[str]:
    """Why one run's counts are low, in the script's words: batches dropped, or events that never arrived."""
    if counts is None:
        # It refuses before running a test when even its first marker's event never arrives.
        return [line for line in result.stderr.splitlines() if "file events never arrived" in line]
    # A failed suite isn't a low count, so the case reads its verdict rather than measuring again.
    return measure.caveats({**counts, "passed": True})


class CountingTests(unittest.TestCase):
    def test_only_a_written_file_or_a_created_folder_counts_as_one(self) -> None:
        for flags, expected in (
            (measure.ITEM_IS_FILE | measure.ITEM_CREATED, (True, False)),
            (measure.ITEM_IS_FILE | measure.ITEM_MODIFIED, (True, False)),
            (measure.ITEM_IS_FILE | measure.ITEM_RENAMED, (True, False)),
            (measure.ITEM_IS_FILE, (False, False)),
            (measure.ITEM_IS_DIR | measure.ITEM_CREATED, (False, True)),
            (measure.ITEM_IS_DIR | measure.ITEM_MODIFIED, (False, False)),
        ):
            self.assertEqual(measure.classify(flags), expected, hex(flags))

    def test_events_go_to_the_folder_they_happened_in(self) -> None:
        tally = measure.Tally(Path("/base/units"))
        written = measure.ITEM_IS_FILE | measure.ITEM_CREATED
        tally.add(b"/base/units/0/tmp/a", written)
        tally.add(b"/base/units/0/tmp/b", measure.ITEM_IS_DIR | measure.ITEM_CREATED)
        tally.add(b"/base/units/1/c", written)
        tally.add(b"/base/units/0", measure.ITEM_IS_DIR | measure.ITEM_CREATED)  # the runner making the folder
        tally.add(b"/base/runner/d", written)  # the runner's own scratch
        tally.add(b"/base/units-not/0/e", written)
        self.assertEqual(tally.counts, {"0": {"events": 2, "filesWritten": 1, "foldersCreated": 1},
                                        "1": {"events": 1, "filesWritten": 1, "foldersCreated": 0}})

    def test_a_dropped_batch_is_reported_wherever_it_landed(self) -> None:
        tally = measure.Tally(Path("/base/units"))
        tally.add(b"/elsewhere", 0x00000002)
        tally.add(b"/base/units/0/a", 0x00000004)
        tally.add(b"/base/units/0/b", 0x00000001)
        self.assertEqual(tally.dropped_batches, 3)

    def test_a_test_id_names_its_module(self) -> None:
        self.assertEqual(measure.module_of("tests.test_alpha.One.test_a"), "tests.test_alpha")
        self.assertEqual(measure.module_of("tests.test_alpha"), "tests.test_alpha")
        self.assertEqual(measure.module_of("suite.deeper.test_beta.Two.test_b"), "suite.deeper.test_beta")

    def test_units_of_one_module_add_up_and_their_leftovers_are_named(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "0").mkdir()
            (base / "1/left-behind").mkdir(parents=True)
            (base / "1/left-behind/file").write_text("x\n", encoding="utf-8")
            (base / "2").mkdir()
            summary = measure.summarize(
                [{"name": "tests.test_a.One[1/2]", "ids": ["tests.test_a.One.test_x"]},
                 {"name": "tests.test_a.One[2/2]", "ids": ["tests.test_a.One.test_y"]},
                 {"name": "tests.test_b", "ids": ["tests.test_b.Two.test_z"]},
                 {"name": "never.started", "ids": ["tests.test_c.Three.test_w"]}],
                {"0": {"events": 5, "filesWritten": 2, "foldersCreated": 1},
                 "1": {"events": 7, "filesWritten": 3, "foldersCreated": 0},
                 "2": {"events": 100, "filesWritten": 90, "foldersCreated": 9}},
                {"tests.test_a.One[1/2]": str(base / "0"), "tests.test_a.One[2/2]": str(base / "1"),
                 "tests.test_b": str(base / "2")},
            )
        self.assertEqual(summary["modules"]["tests.test_a"],
                         {"events": 12, "filesWritten": 5, "foldersCreated": 1, "left": 2, "leftFolders": ["left-behind"]})
        self.assertEqual(list(summary["modules"]), ["tests.test_b", "tests.test_a"], "the largest writer comes first")
        self.assertEqual(summary["total"], {"events": 112, "filesWritten": 95, "foldersCreated": 10, "left": 2})


class SettleTests(unittest.TestCase):
    """A settle waits for an event of a marker it wrote just then, never for one an earlier write left in flight."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.settle = measure.Settle(self.folder)
        for name, value in (("SETTLE_SECONDS", 0.2), ("SETTLE_ATTEMPTS", 2)):
            patch = mock.patch.object(measure, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def delivering(self, deliveries: dict[str, tuple[str, ...]]):
        """As each marker named here is written, delivers events for the markers it maps to, before the settle waits."""
        write = Path.write_text

        def written(path: Path, *args, **kwargs) -> int:
            size = write(path, *args, **kwargs)
            for name in deliveries.get(path.name, ()):
                self.settle.saw(os.fsencode(self.folder / name))
            return size

        return mock.patch.object(Path, "write_text", written)

    def test_its_own_markers_event_settles_it_and_each_write_is_a_new_file(self) -> None:
        with self.delivering({"marker-0": ("marker-0",), "marker-2": ("marker-2",)}):
            self.assertTrue(self.settle())
            self.assertTrue(self.settle(), "the second write of a settle counts too")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["marker-0", "marker-1", "marker-2"])

    def test_a_late_event_for_an_earlier_marker_of_the_same_settle_settles_it(self) -> None:
        with self.delivering({"marker-1": ("marker-0",)}):
            self.assertTrue(self.settle(), "marker-0's late event was written in this settle, so it counts")

    def test_a_late_event_from_an_earlier_marker_does_not_settle_it(self) -> None:
        with self.delivering({"marker-0": ("marker-0",), "marker-1": ("marker-0", "unrelated"),
                              "marker-2": ("marker-0",)}):
            self.assertTrue(self.settle())
            self.assertFalse(self.settle(), "an event from before the suite ran stood in for one after it")


class CompareTests(unittest.TestCase):
    def document(self, **written: int) -> dict:
        return {"total": {"filesWritten": sum(written.values()), "events": sum(written.values()) * 2, "foldersCreated": 0,
                          "left": 0},
                "modules": {name: {"filesWritten": value} for name, value in written.items()}}

    def test_each_module_shows_before_and_after_with_the_totals(self) -> None:
        out = io.StringIO()
        measure.compare(self.document(test_a=100, test_gone=50), self.document(test_a=25, test_new=5), out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[1].split(), ["100", "25", "-75", "test_a"])
        self.assertEqual(lines[2].split(), ["50", "0", "-50", "test_gone"])
        self.assertEqual(lines[3].split(), ["0", "5", "+5", "test_new"])
        self.assertIn("150        30      -120  total files written", out.getvalue())
        self.assertIn("files written: 20.0% of before", out.getvalue())

    def test_a_run_that_cannot_be_taken_at_face_value_says_so(self) -> None:
        clean = {**self.document(test_a=100), "passed": True, "droppedBatches": 0, "settled": True, "testsRun": 10}
        out = io.StringIO()
        measure.compare(clean, clean, out=out)
        self.assertNotIn("before:", out.getvalue())
        self.assertNotIn("after:", out.getvalue())
        for field, word in ({"passed": False}, "did not pass"), ({"droppedBatches": 40}, "40 event batches"), \
                ({"settled": False}, "never arrived"):
            with self.subTest(field=field):
                out = io.StringIO()
                measure.compare(clean, {**self.document(test_a=1), "testsRun": 3, **field}, out=out)
                self.assertRegex(out.getvalue(), rf"after: .*{word}")
                self.assertRegex(out.getvalue(), r"10 +3 +-7  tests run")
                out = io.StringIO()
                measure.compare({**clean, **field}, clean, out=out)
                self.assertRegex(out.getvalue(), rf"before: .*{word}")

    def test_no_units_events_is_a_caveat_only_when_a_test_ran(self) -> None:
        self.assertEqual(measure.caveats({"testsRun": 4, "total": {"events": 0}}),
                         ["no unit's file events arrived: no unit wrote a file, or the system lost them"])
        for summary in ({"testsRun": 0, "total": {"events": 0}}, {"total": {"events": 0}},
                        {"testsRun": 4, "total": {"events": 3}}):
            with self.subTest(summary=summary):
                self.assertEqual(measure.caveats(summary), [])

    def test_an_output_it_could_not_write_is_refused_before_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            closed = Path(temporary) / "closed"
            closed.mkdir()
            os.chmod(closed, 0o500)
            read_only = Path(temporary) / "read-only.json"
            read_only.write_text("{}\n", encoding="utf-8")
            os.chmod(read_only, 0o400)
            for output in ("/nonexistent-folder/counts.json", temporary, str(closed / "counts.json"), str(read_only)):
                with self.subTest(output=output), mock.patch("sys.stderr", io.StringIO()) as err, \
                        mock.patch.object(measure, "measure", return_value=0) as measured, \
                        self.assertRaises(SystemExit) as refused:
                    measure.main(["--output", output])
                self.assertEqual(refused.exception.code, 2)
                self.assertIn("--output", err.getvalue())
                measured.assert_not_called()
            os.chmod(closed, 0o700)

    def test_a_compare_of_files_runs_on_any_system(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            before, after = Path(temporary) / "before.json", Path(temporary) / "after.json"
            before.write_text(json.dumps(self.document(test_a=10)), encoding="utf-8")
            after.write_text(json.dumps(self.document(test_a=4)), encoding="utf-8")
            with mock.patch.object(measure.sys, "platform", "linux"), mock.patch("sys.stdout", io.StringIO()) as out:
                self.assertEqual(measure.main(["--compare", str(before), str(after)]), 0)
        self.assertIn("40.0% of before", out.getvalue())

    def test_measuring_elsewhere_refuses_rather_than_reporting_nothing(self) -> None:
        # Patched so that a refusal lost fails here rather than measuring the suite this test is in.
        with mock.patch.object(measure.sys, "platform", "linux"), mock.patch("sys.stderr", io.StringIO()) as err, \
                mock.patch.object(measure, "measure", return_value=0) as measured:
            self.assertEqual(measure.main([]), 2)
        self.assertIn("macOS", err.getvalue())
        measured.assert_not_called()


class UnitTempTests(unittest.TestCase):
    """The runner's unit_temp gives each unit its own folder; without it nothing changes."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "suite").mkdir()
        (self.root / "suite/__init__.py").write_text("", encoding="utf-8")
        for name in ("alpha", "beta"):
            (self.root / f"suite/test_{name}.py").write_text(textwrap.dedent(f"""
                import os, tempfile, unittest
                class Case(unittest.TestCase):
                    def test_it(self):
                        with open(os.path.join(os.environ["TRACE"], "{name}"), "w") as trace:
                            trace.write(tempfile.gettempdir())
            """), encoding="utf-8")
        self.trace = self.root / "trace"
        self.trace.mkdir()

    def runner(self):
        spec = importlib.util.spec_from_file_location("run_tests_for_unit_temp", ROOT / "scripts" / "run-tests.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def run_suite(self, **options: object) -> dict:
        runner = self.runner()
        units = [{"name": f"suite.test_{name}", "names": [f"suite.test_{name}"], "serial": False, "tests": 1,
                  "ids": [f"suite.test_{name}.Case.test_it"], "pattern": "test_*.py"} for name in ("alpha", "beta")]
        with mock.patch.dict(os.environ, {"TRACE": str(self.trace), "PYTHONPATH": str(ROOT)}):
            return runner.run_suite(units, workers=2, top=str(self.root), out=io.StringIO(), **options)

    def test_each_unit_writes_under_its_own_folder(self) -> None:
        temps = self.root / "temps"
        temps.mkdir()
        combined = self.run_suite(unit_temp=temps)
        self.assertEqual(combined["testsRun"], 2)
        seen = {name: (self.trace / name).read_text(encoding="utf-8") for name in ("alpha", "beta")}
        self.assertNotEqual(seen["alpha"], seen["beta"])
        self.assertEqual(os.path.realpath(seen["alpha"]), os.path.realpath(combined["unitTemp"]["suite.test_alpha"]))
        self.assertEqual(os.path.realpath(seen["beta"]), os.path.realpath(combined["unitTemp"]["suite.test_beta"]))
        for folder in seen.values():
            self.assertEqual(Path(folder).parent.resolve(), temps.resolve())

    def test_without_it_units_keep_the_runners_temp_folder(self) -> None:
        combined = self.run_suite()
        self.assertEqual(combined["unitTemp"], {})
        expected = os.path.realpath(tempfile.gettempdir())
        for name in ("alpha", "beta"):
            self.assertEqual(os.path.realpath((self.trace / name).read_text(encoding="utf-8")), expected)


class ProbeTests(unittest.TestCase):
    """A measuring case first checks that file events arrive at all, and skips saying so when none do."""

    def setUp(self) -> None:
        for name, value in (("SETTLE_SECONDS", 0.1), ("SETTLE_ATTEMPTS", 2)):
            patch = mock.patch.object(measure, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def watching(self, delivers: bool):
        """A stand-in for the stream: it reports each file written under its root by its canonical path, as FSEvents
        does, or nothing at all."""

        class Watch:
            def __init__(self, root: Path, add) -> None:
                self.stopped = threading.Event()
                if delivers:
                    threading.Thread(target=self.deliver, args=(root, add), daemon=True).start()

            def deliver(self, root: Path, add) -> None:
                while not self.stopped.wait(0.01):
                    for path in root.iterdir():
                        add(os.fsencode(os.path.realpath(path)), measure.ITEM_IS_FILE | measure.ITEM_CREATED)

            def stop(self) -> None:
                self.stopped.set()

        return mock.patch.object(measure, "Watch", Watch)

    def set_up(self) -> MeasuringTests:
        case = MeasuringTests("test_writes_are_counted_by_module_and_leftovers_are_named")
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_with_no_event_arriving_a_measuring_case_skips(self) -> None:
        with self.watching(delivers=False), self.assertRaises(unittest.SkipTest) as skipped:
            self.set_up()
        self.assertIn("FSEvents delivered no file event within 0.2s, so nothing was measured", str(skipped.exception))

    def test_a_run_the_script_refused_for_want_of_events_skips_and_no_other_does(self) -> None:
        case = MeasuringTests("test_no_test_found_is_the_runners_exit_five")
        with self.assertRaises(unittest.SkipTest) as skipped:
            case.unless_refused(2, "measure-test-writes: file events never arrived\n")
        self.assertIn("FSEvents delivered no file event to the script", str(skipped.exception))
        for code, stderr in ((2, "usage: bad\n"), (1, "file events never arrived\n"), (None, "")):
            # A skip raised here would skip the subtest too, so it turns one into a failure.
            with self.subTest(code=code, stderr=stderr):
                try:
                    case.unless_refused(code, stderr)
                except unittest.SkipTest as skipped:
                    self.fail(f"skipped a run the script didn't refuse for want of events: {skipped}")

    def test_with_events_arriving_a_measuring_case_runs(self) -> None:
        # A skip raised here would skip this row too, so the row turns one into its failure. The settle returns once
        # the stand-in delivers, so a bound this long only keeps a busy machine from failing the row.
        with self.watching(delivers=True), mock.patch.object(measure, "SETTLE_SECONDS", 5):
            try:
                case = self.set_up()
            except unittest.SkipTest as skipped:
                self.fail(f"skipped though events arrived: {skipped}")
        self.assertTrue((case.root / "suite/__init__.py").exists())


class WholeRunTests(unittest.TestCase):
    """A run whose counts are low says why and is measured again; it is never read as a pass with low counts."""

    WHOLE = {"droppedBatches": 0, "settled": True, "passed": True, "modules": {}}

    def case(self, *runs: tuple[str, dict | None]) -> MeasuringTests:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = MeasuringTests("test_writes_are_counted_by_module_and_leftovers_are_named")
        case.output = Path(temporary.name) / "counts.json"
        outcomes = iter(runs)

        def measure_once() -> subprocess.CompletedProcess:
            stderr, counts = next(outcomes)
            if counts is not None:
                case.output.write_text(json.dumps(counts), encoding="utf-8")
            return subprocess.CompletedProcess([], 2 if counts is None else 0, "", stderr)

        case.measure = measure_once
        return case

    def test_a_whole_run_after_low_ones_is_read_and_each_low_one_says_why(self) -> None:
        case = self.case(("", {**self.WHOLE, "droppedBatches": 40}),
                         ("measure-test-writes: file events never arrived\n", None), ("", self.WHOLE))
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(case.whole_run()[1], self.WHOLE)
        self.assertIn("run 1 of 3 isn't whole: 40 event batches were dropped, so the counts are low", err.getvalue())
        self.assertIn("run 2 of 3 isn't whole: measure-test-writes: file events never arrived", err.getvalue())

    def test_three_runs_with_no_file_events_at_all_skip_and_say_so(self) -> None:
        never = ("measure-test-writes: file events never arrived\n", None)
        case = self.case(never, never, never)
        with self.assertRaises(unittest.SkipTest) as skipped, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIn("FSEvents delivered none of the suite's file events in 3 runs", str(skipped.exception))
        # One run that read counts, however low, means the case fails rather than skips: a skip raised here would skip
        # this row too, so the row catches any exception and checks which.
        case = self.case(never, ("", {**self.WHOLE, "settled": False}), never)
        with self.assertRaises(Exception) as stopped, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIsInstance(stopped.exception, case.failureException)

    def test_runs_with_no_units_events_measure_again_and_skip_and_say_so(self) -> None:
        never = ("measure-test-writes: file events never arrived\n", None)
        empty = ("", {**self.WHOLE, "testsRun": 4, "total": {"events": 0}})
        case = self.case(empty, never, empty)
        with self.assertRaises(unittest.SkipTest) as skipped, mock.patch("sys.stderr", io.StringIO()) as err:
            case.whole_run()
        self.assertIn("run 1 of 3 isn't whole: no unit's file events arrived: no unit wrote a file, or the system lost "
                      "them", err.getvalue())
        self.assertIn("each refused, with no unit's events or with a unit's events lost", str(skipped.exception))
        # A run where any unit's events arrived was measured, so with no whole run the case fails.
        case = self.case(empty, ("", {**self.WHOLE, "testsRun": 4, "settled": False, "total": {"events": 3}}), empty)
        with self.assertRaises(Exception) as stopped, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIsInstance(stopped.exception, case.failureException)

    def test_runs_that_lost_a_units_events_measure_again_and_skip_and_say_so(self) -> None:
        # A run that lost one unit's events while the others' arrived names the unit and is measured again; with no
        # whole run, nothing whole was measured, so the case skips rather than fail on the lost unit's low counts.
        lost = ("", {**self.WHOLE, "testsRun": 4, "total": {"events": 30}, "lostUnits": ["suite.test_writer.Writer"]})
        case = self.case(lost, lost, ("", self.WHOLE))
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(case.whole_run()[1], self.WHOLE)
        self.assertIn("run 1 of 3 isn't whole: the file events of unit suite.test_writer.Writer didn't arrive, so its "
                      "counts are low", err.getvalue())
        case = self.case(lost, lost, lost)
        with self.assertRaises(unittest.SkipTest) as skipped, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIn("with a unit's events lost", str(skipped.exception))
        # Beside a run that measured low for another reason, the case fails.
        case = self.case(lost, ("", {**self.WHOLE, "testsRun": 4, "settled": False, "total": {"events": 3}}), lost)
        with self.assertRaises(Exception) as stopped, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIsInstance(stopped.exception, case.failureException)

    def test_three_low_runs_fail_with_the_last_ones_counts(self) -> None:
        case = self.case(("", {**self.WHOLE, "droppedBatches": 40}), ("", {**self.WHOLE, "settled": False}),
                         ("", {**self.WHOLE, "droppedBatches": 7, "modules": {"suite.test_writer": {"filesWritten": 3}}}))
        with self.assertRaises(case.failureException) as failed, mock.patch("sys.stderr", io.StringIO()):
            case.whole_run()
        self.assertIn("no whole run in 3; the last: 7 event batches were dropped", str(failed.exception))
        self.assertIn('"filesWritten": 3', str(failed.exception))

    def test_a_failed_suite_is_read_for_its_verdict_not_measured_again(self) -> None:
        self.assertEqual(not_whole(subprocess.CompletedProcess([], 1, "", ""), {**self.WHOLE, "passed": False}), [])
        self.assertEqual(not_whole(subprocess.CompletedProcess([], 2, "", "usage: bad\n"), None), [])


class OpenFoldersTests(unittest.TestCase):
    """Opening the folders a test closed never costs the run its verdict."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_a_path_too_long_to_reach_costs_nothing(self) -> None:
        (self.root / "held").mkdir()
        too_long = OSError(errno.ENAMETOOLONG, "File name too long")
        with mock.patch.object(measure.Path, "is_symlink", side_effect=too_long) as checked:
            measure._open_folders(self.root)
        checked.assert_called()

    def test_a_folder_that_cannot_be_opened_or_is_gone_costs_nothing(self) -> None:
        (self.root / "held").mkdir()
        for failure in (PermissionError("cannot change this one"), FileNotFoundError("a leftover child removed it")):
            with self.subTest(failure=failure), mock.patch.object(measure.os, "chmod", side_effect=failure) as chmod:
                measure._open_folders(self.root)
                chmod.assert_called()


@unittest.skipUnless(sys.platform == "darwin", "measuring needs macOS")
class LostUnitTests(unittest.TestCase):
    """The system can lose one unit's file events while it delivers the others' and the markers around them. Each
    unit's canaries, one written as it starts and one once it ended, say which: a unit whose canaries' events didn't
    both arrive is named as low, and its counts are never read as whole."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "suite").mkdir()
        (self.root / "suite/__init__.py").write_text("", encoding="utf-8")
        # Units start in discovery order with one worker, so test_quiet's folder is units/0, test_remover's units/1 and
        # test_writer's units/2.
        (self.root / "suite/test_quiet.py").write_text(textwrap.dedent("""
            import unittest
            class Quiet(unittest.TestCase):
                def test_writes_nothing(self): pass
        """), encoding="utf-8")
        # A unit that removes its own temp folder leaves no folder for its end canary, which then isn't required.
        # It waits first, so the stand-in stream, which polls, sees its start canary as the real stream would.
        (self.root / "suite/test_remover.py").write_text(textwrap.dedent("""
            import shutil, tempfile, time, unittest
            class Remover(unittest.TestCase):
                def test_removes_its_folder(self):
                    time.sleep(0.3)
                    shutil.rmtree(tempfile.gettempdir())
        """), encoding="utf-8")
        (self.root / "suite/test_writer.py").write_text(textwrap.dedent("""
            import os, tempfile, unittest
            class Writer(unittest.TestCase):
                def test_writes(self):
                    for number in range(5):
                        with open(os.path.join(tempfile.gettempdir(), f"file-{number}"), "w") as out:
                            out.write("x")
        """), encoding="utf-8")

    def losing(self, lost: str | None, *, keep: str | None = None):
        """A stand-in for the stream that reports each file and folder under its root once, by its canonical path,
        as FSEvents does, and nothing under the unit folder ``units/<lost>`` but the file ``keep``, when given."""

        class Watch:
            def __init__(self, root: Path, add) -> None:
                self.stopped = threading.Event()
                self.thread = threading.Thread(target=self.deliver, args=(root, add), daemon=True)
                self.thread.start()

            def deliver(self, root: Path, add) -> None:
                reported: set[str] = set()
                dropped = None if lost is None else os.path.join(os.path.realpath(root), "units", lost) + os.sep
                while not self.stopped.wait(0.005):
                    for folder, names, files in os.walk(root):
                        for name, kind in [*((name, measure.ITEM_IS_DIR) for name in names),
                                           *((name, measure.ITEM_IS_FILE) for name in files)]:
                            path = os.path.realpath(os.path.join(folder, name))
                            kept = name == keep
                            if path in reported or dropped is not None and path.startswith(dropped) and not kept:
                                continue
                            reported.add(path)
                            add(os.fsencode(path), kind | measure.ITEM_CREATED)

            def stop(self) -> None:
                self.stopped.set()
                self.thread.join()

        return mock.patch.object(measure, "Watch", Watch)

    def run_measure(self, lost: str | None, *, keep: str | None = None) -> dict:
        """The run's counts, with what it printed as ``printed``."""
        output = self.root / "counts.json"
        with self.losing(lost, keep=keep), mock.patch.dict(os.environ, {"PYTHONPATH": str(ROOT)}), \
                mock.patch.object(tempfile, "tempdir", tempfile.tempdir), mock.patch("sys.stdout", io.StringIO()) as out:
            code = measure.main(["-s", str(self.root / "suite"), "-t", str(self.root), "--workers", "1",
                                 "--output", str(output)])
        self.assertEqual(code, 0, out.getvalue())
        return {**json.loads(output.read_text(encoding="utf-8")), "printed": out.getvalue()}

    def test_a_unit_whose_events_were_lost_is_named_and_one_that_wrote_nothing_is_not(self) -> None:
        # Guards against reading a partly lost run as whole: units/0's events never arrive, the others' do.
        lost = self.run_measure("0")
        self.assertEqual(lost["lostUnits"], ["suite.test_quiet.Quiet"])
        self.assertEqual(measure.caveats(lost),
                         ["the file events of unit suite.test_quiet.Quiet didn't arrive, so its counts are low"])
        self.assertEqual(not_whole(subprocess.CompletedProcess([], 0, "", ""), lost),
                         ["the file events of unit suite.test_quiet.Quiet didn't arrive, so its counts are low"])
        self.assertIn("the file events of unit suite.test_quiet.Quiet didn't arrive, so its counts are low\n",
                      lost["printed"])
        # Lost after the unit began, only its start canary arriving; or lost before, only its end canary arriving.
        for kept in measure.CANARIES:
            with self.subTest(kept=kept):
                self.assertEqual(self.run_measure("0", keep=kept)["lostUnits"], ["suite.test_quiet.Quiet"])
        # A unit that writes nothing, but whose canaries arrived, is whole; the canaries are not the unit's writes.
        # The remover's end canary had no folder to go in, so its start canary alone was required.
        whole = self.run_measure(None)
        self.assertEqual((whole["lostUnits"], measure.caveats(whole)), ([], []))
        self.assertNotIn("didn't arrive", whole["printed"])
        self.assertEqual(whole["modules"]["suite.test_quiet"]["events"], 0)
        self.assertEqual(whole["modules"]["suite.test_writer"]["filesWritten"], 5)
        self.assertEqual(whole["total"]["left"], 5)


@unittest.skipUnless(sys.platform == "darwin", "file events are counted on macOS")
class MeasuringTests(unittest.TestCase):
    """The whole command on a small suite: real file events, per module, and the runner's verdict."""

    # It waits on real file events, which a busy machine delivers too late: "file events never arrived".
    run_quietly = True

    def setUp(self) -> None:
        # With no file event arriving at all, the script refuses before running a test, so nothing would be measured.
        if not events_arrive():
            self.skipTest(f"FSEvents delivered no file event within {measure.SETTLE_ATTEMPTS * measure.SETTLE_SECONDS}s, "
                          "so nothing was measured")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "suite").mkdir()
        (self.root / "suite/__init__.py").write_text("", encoding="utf-8")
        self.output = self.root / "counts.json"

    def module(self, name: str, body: str) -> None:
        (self.root / f"suite/{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")

    def measure(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", ".", "--workers", "2",
                               "--output", str(self.output)],
                              cwd=self.root, capture_output=True, text=True, timeout=120,
                              env={**os.environ, "PYTHONPATH": str(ROOT)})

    def unless_refused(self, code: int | None, stderr: str) -> None:
        """A run the script refused because no file event arrived measured nothing, so the case skips, as setUp does."""
        if code == 2 and "file events never arrived" in stderr:
            self.skipTest("FSEvents delivered no file event to the script, so nothing was measured")

    def whole_run(self) -> tuple[subprocess.CompletedProcess, dict]:
        """The first of up to ``WHOLE_ATTEMPTS`` runs whose counts are whole, else the case fails with the last's.

        When every run was refused, had no unit's events or lost a unit's, nothing whole was measured, so the case
        skips.
        """
        unmeasured = 0
        for attempt in range(1, WHOLE_ATTEMPTS + 1):
            result = self.measure()
            counts = json.loads(self.output.read_text(encoding="utf-8")) if self.output.exists() else None
            self.output.unlink(missing_ok=True)
            why = not_whole(result, counts)
            if not why:
                return result, counts
            unmeasured += (counts is None or not counts.get("total", {}).get("events", 1)
                           or bool(counts.get("lostUnits")))
            print(f"measure-test-writes run {attempt} of {WHOLE_ATTEMPTS} isn't whole: {'; '.join(why)}",
                  file=sys.stderr)
        if unmeasured == WHOLE_ATTEMPTS:
            self.skipTest(f"FSEvents delivered none of the suite's file events in {WHOLE_ATTEMPTS} runs, each refused, "
                          "with no unit's events or with a unit's events lost, so nothing was measured")
        self.fail(f"no whole run in {WHOLE_ATTEMPTS}; the last: {'; '.join(why)}\n"
                  f"{json.dumps(counts, indent=2)}\n{result.stdout}{result.stderr}")

    def test_writes_are_counted_by_module_and_leftovers_are_named(self) -> None:
        self.module("test_writer", """
            import pathlib, tempfile, unittest
            class Writer(unittest.TestCase):
                def test_writes(self):
                    with tempfile.TemporaryDirectory() as folder:
                        for number in range(25):
                            (pathlib.Path(folder) / f"file-{number}").write_text("x")
        """)
        self.module("test_child", """
            import subprocess, sys, unittest
            class Child(unittest.TestCase):
                def test_a_child_process_is_counted_too(self):
                    subprocess.run(["sh", "-c", 'd="$TMPDIR/child"; mkdir "$d"; for n in 1 2 3 4 5 6 7; do : > "$d/$n"; done; rm -rf "$d"'], check=True)
        """)
        self.module("test_leaver", """
            import pathlib, tempfile, unittest
            class Leaver(unittest.TestCase):
                def test_leaves_a_folder(self):
                    folder = tempfile.mkdtemp(prefix="left-behind-")
                    (pathlib.Path(folder) / "file").write_text("x")
        """)
        self.module("test_quiet", """
            import unittest
            class Quiet(unittest.TestCase):
                def test_writes_nothing(self): pass
        """)
        result, counts = self.whole_run()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        modules = counts["modules"]
        # At least one count per file, and at most its create, its write and its removal in separate batches.
        for name, low, high in (("suite.test_writer", 25, 75), ("suite.test_child", 7, 21)):
            with self.subTest(module=name):
                self.assertIn(name, modules, f"{name} wasn't counted")
                self.assertGreaterEqual(modules[name]["filesWritten"], low, f"{name}: {modules[name]}")
                self.assertLessEqual(modules[name]["filesWritten"], high, f"{name}: {modules[name]}")
        self.assertEqual(modules["suite.test_writer"]["left"], 0)
        self.assertEqual(modules["suite.test_quiet"]["events"], 0)
        self.assertEqual(modules["suite.test_leaver"]["left"], 2)
        self.assertEqual(len(modules["suite.test_leaver"]["leftFolders"]), 1)
        self.assertTrue(modules["suite.test_leaver"]["leftFolders"][0].startswith("left-behind-"))
        self.assertEqual(counts["total"]["left"], 2)
        self.assertEqual(counts["testsRun"], 4)
        self.assertTrue(counts["passed"])
        self.assertIn("suite.test_writer", result.stdout)

    def test_a_failing_suite_keeps_its_verdict_and_its_counts(self) -> None:
        self.module("test_failing", """
            import unittest
            class Failing(unittest.TestCase):
                def test_fails(self): self.fail("no")
        """)
        result = self.measure()
        self.unless_refused(result.returncode, result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse(json.loads(self.output.read_text(encoding="utf-8"))["passed"])

    def test_no_test_found_is_the_runners_exit_five(self) -> None:
        result = self.measure()
        self.unless_refused(result.returncode, result.stderr)
        self.assertEqual(result.returncode, 5)

    def test_a_terminate_stops_the_workers_and_removes_the_root(self) -> None:
        temps = self.root / "temps"
        temps.mkdir()
        pid_file = self.root / "worker.pid"
        self.module("test_hanging", f"""
            import os, pathlib, tempfile, time, unittest
            class Hanging(unittest.TestCase):
                def test_hangs(self):
                    closed = tempfile.mkdtemp(prefix="closed-")
                    (pathlib.Path(closed) / "file").write_text("x")
                    os.chmod(closed, 0)
                    pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))
                    time.sleep(120)
        """)
        process = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", "."], cwd=self.root,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                   env={**os.environ, "PYTHONPATH": str(ROOT), "TMPDIR": str(temps)})
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.addCleanup(process.stderr.close)
        deadline = time.monotonic() + 60
        while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
            if process.poll() is not None:
                self.unless_refused(process.returncode, process.stderr.read())
            time.sleep(0.05)
        worker = int(pid_file.read_text())
        process.terminate()
        self.assertEqual(process.wait(timeout=30), 130)
        self.assertEqual(list(temps.iterdir()), [])
        with self.assertRaises(ProcessLookupError):
            os.kill(worker, 0)

    def test_a_terminate_during_discovery_stops_the_run(self) -> None:
        self._signal_during_discovery(signal.SIGTERM)

    def test_an_interrupt_during_discovery_stops_the_run(self) -> None:
        self._signal_during_discovery(signal.SIGINT)

    def _signal_during_discovery(self, signum: int) -> None:
        started, ran = self.root / "importing", self.root / "ran"
        self.module("test_slow_import", f"""
            import pathlib, time, unittest
            pathlib.Path({str(started)!r}).write_text("x")
            time.sleep(5)
            class Slow(unittest.TestCase):
                def test_runs(self):
                    pathlib.Path({str(ran)!r}).write_text("x")
        """)
        process = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", "."], cwd=self.root,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                   env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.addCleanup(process.stderr.close)
        deadline = time.monotonic() + 60
        while not started.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                self.unless_refused(process.returncode, process.stderr.read())
            time.sleep(0.05)
        process.send_signal(signum)
        self.assertEqual(process.wait(timeout=60), 130)
        self.assertFalse(ran.exists())

    def test_a_link_a_test_left_does_not_open_what_it_points_to(self) -> None:
        temps = self.root / "temps"
        temps.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        os.chmod(outside, 0o500)
        self.addCleanup(os.chmod, outside, 0o700)
        self.module("test_linker", f"""
            import pathlib, tempfile, unittest
            class Linker(unittest.TestCase):
                def test_links(self):
                    (pathlib.Path(tempfile.gettempdir()) / "link").symlink_to({str(outside)!r})
        """)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", "."], cwd=self.root,
                                capture_output=True, text=True, timeout=120,
                                env={**os.environ, "PYTHONPATH": str(ROOT), "TMPDIR": str(temps)})
        self.unless_refused(result.returncode, result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o500)
        self.assertEqual(list(temps.iterdir()), [])

    def test_a_folder_a_test_closed_is_counted_and_removed(self) -> None:
        temps = self.root / "temps"
        temps.mkdir()
        self.module("test_closer", """
            import os, pathlib, tempfile, unittest
            class Closer(unittest.TestCase):
                def test_closes(self):
                    folder = tempfile.mkdtemp(prefix="closed-")
                    (pathlib.Path(folder) / "file").write_text("x")
                    os.chmod(folder, 0)
        """)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", ".", "--output", str(self.output)],
                                cwd=self.root, capture_output=True, text=True, timeout=120,
                                env={**os.environ, "PYTHONPATH": str(ROOT), "TMPDIR": str(temps)})
        self.unless_refused(result.returncode, result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8"))["total"]["left"], 2)
        self.assertEqual(list(temps.iterdir()), [])

    def test_its_own_temp_root_is_removed(self) -> None:
        temps = self.root / "temps"
        temps.mkdir()
        self.module("test_leaver", """
            import tempfile, unittest
            class Leaver(unittest.TestCase):
                def test_leaves_a_folder(self): tempfile.mkdtemp()
        """)
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "-s", "suite", "-t", "."], cwd=self.root,
                                capture_output=True, text=True, timeout=120,
                                env={**os.environ, "PYTHONPATH": str(ROOT), "TMPDIR": str(temps)})
        self.unless_refused(result.returncode, result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(list(temps.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
