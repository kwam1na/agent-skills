"""Decision 2's two checks: no test id and no assertion leaves the suite without a line saying where it went.

Each comparison is made in process over sources the case writes, so a case starts no process; one case runs the
command over a repository of its own, to show it reads commits as the cases read sources.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "compare-test-assertions.py"


def _load():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("compare_test_assertions", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


compare = _load()

HELPERS = textwrap.dedent('''
    def expect(condition, message):
        if not condition:
            raise AssertionError(message)
''')

BASE = textwrap.dedent('''
    import os
    import unittest
    from tests.helpers import expect


    class Sample(unittest.TestCase):
        def check(self, value):
            self.assertTrue(value)

        def test_forms(self):
            self.assertEqual(1, 1)
            self.fail("never")
            assert os.sep
            raise AssertionError("always")
            expect(True, "said")

        def test_duplicate(self):
            self.assertEqual(f(), 2)
            self.assertEqual(f(), 2)

        def test_rows(self):
            cases = (("a", 1), ("b", 2))
            for name, value in cases:
                with self.subTest(name):
                    self.assertEqual(len(name), value)

        def test_condition(self):
            if os.name == "posix":
                self.assertTrue(os.sep)

        def test_moved(self):
            self.assertEqual(g(), 3)
''')

PATH = "tests/test_sample.py"
MOVED_TEST = f"{PATH}::Sample.test_moved"


def compared(head: str, listed: list[dict] | None = None, base: str = BASE) -> tuple[list[str], list[str]]:
    sources = lambda text: {PATH: text, "tests/helpers.py": HELPERS}
    return compare.compare(compare.assertions_at(sources(base)), compare.assertions_at(sources(head)), listed or [])


class AssertionComparisonTests(unittest.TestCase):
    def test_an_unchanged_module_passes(self) -> None:
        self.assertEqual(compared(BASE), ([], []))

    def test_an_assertion_only_added_is_no_difference(self) -> None:
        head = BASE.replace('        self.assertEqual(g(), 3)\n', '        self.assertEqual(g(), 3)\n        self.assertIn(3, [g()])\n')
        self.assertNotEqual(head, BASE)
        self.assertEqual(compared(head), ([], []))

    def test_one_loss_of_each_form_fails_in_a_test_that_keeps_its_id(self) -> None:
        for line in ('self.assertEqual(1, 1)', 'self.fail("never")', 'assert os.sep', 'raise AssertionError("always")',
                     'expect(True, "said")'):
            with self.subTest(line):
                head = BASE.replace(f"        {line}\n", "        pass\n")
                self.assertNotEqual(head, BASE)
                lost, refused = compared(head)
                self.assertEqual(refused, [])
                self.assertEqual(len(lost), 1, lost)
                self.assertTrue(lost[0].startswith(f"{PATH}::Sample.test_forms: 1 of "), lost)
                self.assertIn(compare.ast.unparse(compare.ast.parse(line)), lost[0])

    def test_a_deleted_duplicate_fails(self) -> None:
        head = BASE.replace("        self.assertEqual(f(), 2)\n        self.assertEqual(f(), 2)\n",
                            "        self.assertEqual(f(), 2)\n")
        self.assertNotEqual(head, BASE)
        self.assertEqual(compared(head)[0], [f"{PATH}::Sample.test_duplicate: 1 of self.assertEqual(f(), 2)"])

    def test_a_removed_loop_row_fails(self) -> None:
        head = BASE.replace('cases = (("a", 1), ("b", 2))', 'cases = (("a", 1),)')
        self.assertNotEqual(head, BASE)
        lost = compared(head)[0]
        self.assertEqual(len(lost), 1, lost)
        self.assertIn("for (name, value) in cases = (('a', 1), ('b', 2)): | with self.subTest(name): | "
                      "self.assertEqual(len(name), value)", lost[0])

    def test_a_changed_condition_header_fails(self) -> None:
        head = BASE.replace('if os.name == "posix":', 'if os.name == "nt":')
        self.assertNotEqual(head, BASE)
        self.assertEqual(compared(head)[0],
                         [f"{PATH}::Sample.test_condition: 1 of if os.name == 'posix': | self.assertTrue(os.sep)"])

    def test_an_assertion_moved_into_a_helper_fails_unless_it_is_listed(self) -> None:
        head = BASE.replace("        self.assertEqual(g(), 3)\n",
                            "        self.check_g()\n\n    def check_g(self):\n        self.assertEqual(g(), 3)\n")
        self.assertNotEqual(head, BASE)
        self.assertEqual(compared(head)[0], [f"{MOVED_TEST}: 1 of self.assertEqual(g(), 3)"])
        listed = [{"function": MOVED_TEST, "assertion": "self.assertEqual(g(), 3)", "to": f"{PATH}::Sample.check_g"}]
        self.assertEqual(compared(head, listed), ([], []))

    def test_a_listed_target_that_is_not_a_function_at_the_head_is_refused(self) -> None:
        head = BASE.replace("        self.assertEqual(g(), 3)\n", "        pass\n")
        listed = [{"function": MOVED_TEST, "assertion": "self.assertEqual(g(), 3)", "to": f"{PATH}::Sample.gone"}]
        self.assertEqual(compared(head, listed), ([], [f"{MOVED_TEST}: its target {PATH}::Sample.gone is not a "
                                                          "function at the head"]))

    def test_a_removed_function_loses_its_assertions(self) -> None:
        head = BASE.replace("    def test_moved(self):\n        self.assertEqual(g(), 3)\n", "")
        self.assertNotEqual(head, BASE)
        self.assertEqual(compared(head)[0], [f"{MOVED_TEST}: 1 of self.assertEqual(g(), 3)"])

    def test_the_command_compares_two_commits_and_says_when_nothing_was_lost(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tests").mkdir()
            git = lambda *args: subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)
            git("init", "--quiet", "--initial-branch=main")
            (root / "tests" / "helpers.py").write_text(HELPERS)
            (root / PATH).write_text(BASE)
            git("add", "-A")
            git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "-m", "base")
            run = lambda: subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(root), "assertions",
                                          "--base", "HEAD~1"], capture_output=True, text=True, timeout=120)
            (root / PATH).write_text(BASE.replace('if os.name == "posix":', 'if os.name == "nt":'))
            git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "-am", "head")
            changed = run()
            self.assertEqual(changed.returncode, 1, changed.stdout + changed.stderr)
            self.assertEqual(changed.stdout.splitlines(),
                             [f"LOST: {PATH}::Sample.test_condition: 1 of if os.name == 'posix': | self.assertTrue(os.sep)"])
            (root / PATH).write_text(BASE)
            git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "-am", "back")
            same = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(root), "assertions", "--base",
                                   "HEAD~2"], capture_output=True, text=True, timeout=120)
            self.assertEqual((same.returncode, same.stdout.strip()),
                             (0, "assertions: none removed or changed from HEAD~2 to HEAD but those listed"))


class IdCheckTests(unittest.TestCase):
    NOW = {"tests.test_a.A.test_kept", "tests.test_a.A.test_new_name"}

    def test_every_reference_id_in_the_suite_passes(self) -> None:
        self.assertEqual(compare.check_ids(self.NOW, {"baseline": {"tests.test_a.A.test_kept"}}, []), ([], []))

    def test_removing_an_id_only_the_new_run_holds_fails(self) -> None:
        references = {"baseline": {"tests.test_a.A.test_kept"}, "new run": {"tests.test_a.A.test_kept",
                                                                         "tests.test_a.A.test_only_new"}}
        self.assertEqual(compare.check_ids(self.NOW, references, []),
                         (["tests.test_a.A.test_only_new: in new run, not in the suite and not listed"], []))
        listed = [{"id": "tests.test_a.A.test_only_new", "to": "tests.test_a.A.test_new_name"}]
        self.assertEqual(compare.check_ids(self.NOW, references, listed), ([], []))

    def test_a_listed_target_that_does_not_exist_is_refused(self) -> None:
        listed = [{"id": "tests.test_a.A.test_old", "to": "tests.test_a.A.test_nowhere"}]
        self.assertEqual(compare.check_ids(self.NOW, {"baseline": {"tests.test_a.A.test_old"}}, listed),
                         ([], ["tests.test_a.A.test_old: its target tests.test_a.A.test_nowhere is not in the suite"]))

    def test_an_entry_whose_id_is_still_there_is_refused(self) -> None:
        listed = [{"id": "tests.test_a.A.test_kept", "removed": "nothing, it turns out"}]
        self.assertEqual(compare.check_ids(self.NOW, {"baseline": {"tests.test_a.A.test_kept"}}, listed),
                         ([], ["tests.test_a.A.test_kept: listed as gone, but it is still in the suite"]))

    def test_an_entry_needs_a_target_or_the_removed_behaviour_but_not_both(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for entry in ({"id": "x"}, {"id": "x", "to": "y", "removed": "z"}, {"id": "x", "removed": " "},
                          {"id": "x", "to": "y", "count": 0}):
                with self.subTest(entry=entry):
                    (root / "moved.json").write_text(json.dumps({"schemaVersion": "suite-moved/1", "ids": [entry]}))
                    with self.assertRaises(compare.Refused):
                        compare.read_moved(root, Path("moved.json"))
            self.assertEqual(compare.read_moved(root, Path("absent.json")), {"ids": [], "assertions": []})


if __name__ == "__main__":
    unittest.main()
