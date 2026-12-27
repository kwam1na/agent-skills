"""scripts/added-tests.py: what a change's tests add, and how much of it a timings file measured.

The class builds one repository: a base commit that already has tests and a head that adds three. The added ids are
discovered once, as the command does, and each timings file is judged in process; one case runs the command itself.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.quiet_git import quieten

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "added-tests.py"
RUNNER = ROOT / "scripts" / "run-tests.py"


def _load():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("added_tests", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


added_tests = _load()
KEPT = "tests.test_kept.Kept.test_kept"
NEW = ("tests.test_kept.Kept.test_new", "tests.test_new.New.test_one", "tests.test_new.New.test_two")


class AddedTestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        (cls.root / "scripts").mkdir()
        (cls.root / "tests").mkdir()
        shutil.copy2(RUNNER, cls.root / "scripts" / "run-tests.py")
        shutil.copy2(SCRIPT, cls.root / "scripts" / "added-tests.py")
        (cls.root / "tests" / "__init__.py").write_text("")
        kept = "import unittest\n\nclass Kept(unittest.TestCase):\n    def test_kept(self): pass\n"
        (cls.root / "tests" / "test_kept.py").write_text(kept)
        cls.git("init", "--quiet", "--initial-branch=main")
        quieten(cls.root)
        cls.git("add", "-A")
        cls.git("commit", "--quiet", "-m", "base")
        cls.base = cls.git("rev-parse", "HEAD")
        (cls.root / "tests" / "test_kept.py").write_text(kept + "    def test_new(self): pass\n")
        (cls.root / "tests" / "test_new.py").write_text(textwrap.dedent("""
            import unittest

            class New(unittest.TestCase):
                def test_one(self): pass
                def test_two(self): pass
        """))
        cls.git("add", "-A")
        cls.git("commit", "--quiet", "-m", "head")
        cls.head = cls.git("rev-parse", "HEAD")
        runner = cls.root / "scripts" / "run-tests.py"
        cls.added = added_tests.discovered(runner, cls.root) - added_tests.base_ids(cls.root, cls.base, runner)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    @classmethod
    def git(cls, *args: str) -> str:
        return subprocess.run(["git", "-C", str(cls.root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def timings(self, ran: dict[str, float], commit: str | None = None) -> dict:
        return {"commit": self.head if commit is None else commit, "testTimes": {KEPT: 9.0, **ran},
                "skippedTests": {}}

    def test_a_base_that_already_has_tests_counts_only_those_the_head_adds(self) -> None:
        self.assertEqual(self.added, set(NEW))

    def test_a_full_run_measures_every_added_test(self) -> None:
        self.assertEqual(added_tests.summary(self.added, self.timings(dict.fromkeys(NEW, 0.5)), self.head),
                         "adds 3 tests: 1.5s measured over 3, 0 not measured")

    def test_a_run_of_some_of_the_new_tests_measures_only_those(self) -> None:
        self.assertEqual(added_tests.summary(self.added, self.timings({NEW[1]: 0.25}), self.head),
                         "adds 3 tests: 0.2s measured over 1, 2 not measured")

    def test_an_added_test_the_run_skipped_is_not_measured(self) -> None:
        timings = self.timings(dict.fromkeys(NEW, 0.5))
        timings["skippedTests"] = {NEW[0]: "not here"}
        self.assertEqual(added_tests.summary(self.added, timings, self.head),
                         "adds 3 tests: 1.0s measured over 2, 1 not measured")

    def test_a_file_from_another_commit_measures_nothing(self) -> None:
        timings = self.timings(dict.fromkeys(NEW, 0.5), commit=self.base)
        self.assertEqual(added_tests.summary(self.added, timings, self.head),
                         f"adds 3 tests: 0.0s measured over 0, 3 not measured (its timings are from {self.base}, "
                         f"not {self.head})")

    def test_no_file_measures_nothing_and_the_command_says_so(self) -> None:
        done = subprocess.run([sys.executable, "-B", str(self.root / "scripts" / "added-tests.py"), "--base",
                               self.base], cwd=self.root, capture_output=True, text=True, timeout=120)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (0, "adds 3 tests: 0.0s measured over 0, 3 not measured (no timings file)\n", ""))


if __name__ == "__main__":
    unittest.main()
