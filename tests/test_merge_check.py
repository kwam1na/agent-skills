"""The merge check: a hand-resolved conflict keeps both sides' changes, and brings no moved test back twice.

`merge-check` runs on a small repository where one side moves a test into a new class and the other adds a line inside
it. `lead-integrate merged --conflict` and the lane's `base-merge --finish` run the same check before they record the
merge, on the fixtures the run-delivery tests build."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.quiet_git import quieten
from tests import test_run_delivery as rd  # its classes, by attribute, so none is collected here again
from tests.test_run_delivery import commit, sh, write_results

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "skills/run-delivery/scripts/run_delivery.py"

BASE = """import unittest


class Slow(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        for n in range(3):
            self.assertEqual(n, n)
"""

# One side moves test_two into a new class, above the one it was in.
FAST = """class Fast(unittest.TestCase):
    def test_two(self):
        for n in range(3):
            self.assertEqual(n, n)


"""
SLOW = BASE[BASE.index("class Slow"):]
MOVED = "import unittest\n\n\n" + FAST + SLOW[:SLOW.index("\n    def test_two")] + "\n"

# The other adds a line inside test_two, where it was.
LINE = "            self.assertGreaterEqual(n, 0)\n"
ADDED = BASE.replace("        for n in range(3):\n", "        for n in range(3):\n" + LINE)

# The resolution that keeps both: the moved layout, carrying the added line into the moved test.
BOTH = MOVED.replace("        for n in range(3):\n", "        for n in range(3):\n" + LINE)

# Both sides of the conflict kept whole: the moved test, and the old one back in its old class.
TWICE = "import unittest\n\n\n" + FAST + ADDED[ADDED.index("class Slow"):]


LOCK = "outputs.lock.json"


def hooked(env: dict[str, str], hooks: Path) -> dict[str, str]:
    """`env` with every git command's hooks in `hooks`, a folder of the fixture's own.

    It is a command-line setting, appended after any the environment holds: that outranks the repository's
    configuration and a runner's own `core.hooksPath`, which names a folder other tests share and must stay empty.
    """
    count = int(env.get("GIT_CONFIG_COUNT") or 0)
    return {**env, "GIT_CONFIG_COUNT": str(count + 1), f"GIT_CONFIG_KEY_{count}": "core.hooksPath",
            f"GIT_CONFIG_VALUE_{count}": str(hooks)}


def lock_of(text: str) -> str:
    """A listing's one output digest, recomputed from the module's text as a regenerator writes it."""
    import hashlib
    return json.dumps({"outputs": [{"path": "src/mod", "sha256": hashlib.sha256(text.encode()).hexdigest()}]},
                      indent=2) + "\n"


def declare_listing(root: Path) -> None:
    """The fixture binding declares LOCK a regenerable listing, as this repository declares its provenance lock."""
    bound = root / ".agents/orchestration.json"
    binding = json.loads(bound.read_text()) if bound.exists() else {}
    binding["regenerable"] = {"paths": [LOCK], "regenerators": [["true"]], "listings": [{"path": LOCK, "argv": ["true"]}]}
    bound.write_text(json.dumps(binding, indent=2) + "\n")


def line_of(text: str, line: str, after: int = 0) -> int:
    return text.splitlines().index(line, after) + 1


# Two classes that already share a test name, as some modules here do.
SHARED = """import unittest


class A(unittest.TestCase):
    def test_x(self):
        pass


class B(unittest.TestCase):
    def test_x(self):
        pass
"""


class MergeCheckTests(unittest.TestCase):
    """`merge-check` during a conflicted merge, on a repository of its own: no record, nothing written."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="merge-check-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q", "-b", "main")
        quieten(self.root)
        self.write(BASE)
        (self.root / "shared.py").write_text(SHARED)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.git("checkout", "-q", "-b", "added")
        self.write(ADDED)
        (self.root / "shared.py").write_text(SHARED.replace("    def test_x(self):\n        pass\n\n\n", "    def test_x(self):\n        pass  # theirs\n\n\n", 1))
        self.git("commit", "-q", "-am", "add a line inside test_two")
        self.git("checkout", "-q", "main")
        self.write(MOVED)
        (self.root / "shared.py").write_text(SHARED.replace("        pass\n", "        pass  # ours\n").replace("pass  # ours\n\n\nclass", "pass\n\n\nclass", 1))
        self.git("commit", "-q", "-am", "move test_two into Fast")
        merged = subprocess.run(["git", "merge", "-q", "added"], cwd=self.root, capture_output=True, text=True)
        self.assertNotEqual(merged.returncode, 0, "the fixture's merge should conflict")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=fx", "-c", "user.email=fx@example.test", "-c",
                               "commit.gpgsign=false", *args], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout

    def write(self, text: str) -> None:
        (self.root / "tests_mod.py").write_text(text)

    def check(self, *paths: str) -> tuple[int, str]:
        done = subprocess.run([sys.executable, "-B", str(TOOL), "merge-check", *paths], cwd=self.root,
                              capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    def refused(self, *said: str) -> str:
        code, out = self.check()
        self.assertEqual(code, 2, out)
        self.assertIn("merge-check: the merge doesn't keep both sides", out)
        for text in said:
            self.assertIn(text, out)
        return out

    def test_taking_either_side_whole_is_refused_naming_the_lost_hunk(self) -> None:
        self.write(MOVED)
        out = self.refused("tests_mod.py:10 (theirs's hunk, 1 lines) is not in the result",
                           "self.assertGreaterEqual(n, 0)")
        self.assertNotIn("ours's hunk", out)
        self.write(ADDED)
        out = self.refused("(ours's hunk", "class Fast(unittest.TestCase):")
        self.assertNotIn("theirs's hunk", out)

    def test_the_resolution_that_keeps_both_passes_before_and_after_git_add(self) -> None:
        # The moved test holds the other side's line, so its own hunk matches only once that line is set aside.
        self.write(BOTH)
        for staged in (False, True):
            with self.subTest(staged=staged):
                if staged:
                    self.git("add", "tests_mod.py")
                code, out = self.check()
                self.assertEqual(code, 0, out)
                self.assertIn("both sides survive in shared.py, tests_mod.py", out)
        self.assertEqual(self.git("status", "--porcelain"), "M  shared.py\nM  tests_mod.py\n")  # the check wrote nothing

    def test_test_names_two_classes_already_share_are_no_test_defined_twice(self) -> None:
        # Both sides changed shared.py, where A and B each define test_x; git merged it, and so does the check.
        self.write(BOTH)
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("both sides survive in shared.py, tests_mod.py", out)
        self.assertEqual((self.root / "shared.py").read_text().count("def test_x"), 2)

    def test_a_resolution_that_deletes_the_file_loses_both_sides(self) -> None:
        self.git("rm", "-q", "-f", "tests_mod.py")
        self.refused("(theirs's hunk, 1 lines) is not in the result, which the merge deletes",
                     "(ours's hunk, 6 lines) is not in the result, which the merge deletes")

    def test_keeping_both_sides_of_a_moved_test_names_each_test_defined_twice_or_the_parse_error(self) -> None:
        self.write(TWICE)
        first = line_of(TWICE, "    def test_two(self):")
        self.refused(f"tests_mod.py: test_two is defined 2 times, in Fast (line {first}), Slow (line "
                     f"{line_of(TWICE, '    def test_two(self):', first)})")
        self.write(TWICE + "<<<<<<< HEAD\n")
        self.refused("tests_mod.py doesn't parse:")

    def test_a_path_named_is_checked_alone_and_no_merge_is_refused(self) -> None:
        (self.root / "other.py").write_text("x = 1\n")
        self.write(MOVED)
        code, out = self.check("other.py")
        self.assertEqual(code, 0, out)
        self.assertIn("both sides survive in other.py", out)
        self.git("merge", "--abort")
        code, out = self.check()
        self.assertEqual(code, 2, out)
        self.assertIn("no merge is in progress here", out)


class MergeCheckPartsTests(unittest.TestCase):
    """The check's parts in this process: test names defined twice at the module's top level, and the integration
    brief's list of hand-resolved merges, which leaves out a merge behind the round's start."""

    def setUp(self) -> None:
        from tests.test_run_delivery_supervisor import loaded_run_delivery
        self.tool = loaded_run_delivery(self, "merge_check_parts")

    def test_a_module_level_test_defined_twice_is_named(self) -> None:
        twice = "def test_x():\n    pass\n\n\ndef test_x():\n    pass\n"
        self.assertEqual(self.tool.defined_twice("m.py", twice, [None, "def test_x():\n    pass\n"]),
                         ["m.py: test_x is defined 2 times, in the module (line 1), the module (line 5)"])
        self.assertEqual(self.tool.defined_twice("m.py", twice, [twice, None]), [])

    def test_the_brief_lists_hand_resolved_merges_after_the_round_s_start_with_their_named_hunks(self) -> None:
        from unittest import mock
        history = ["start", "early", "late", "candidate"]
        merged = lambda n, head, conflicts: {"id": n, "kind": "integration.merged",
                                             "data": {"head": head, "target": "main", "conflicts": conflicts}}
        journal = [merged(1, "early", ["a.py"]), merged(2, "late", ["b.py"]), merged(3, "late", []),
                   {"id": 4, "kind": "decision.recorded", "because": [2], "data": {"text": "the merge late leaves out b.py:3", "why": "kept on purpose"}},
                   {"id": 5, "kind": "decision.recorded", "because": [1], "data": {"text": "unrelated", "why": "other"}}]
        with mock.patch.object(self.tool, "load_state", return_value={"journal": journal}), \
                mock.patch.object(self.tool, "is_ancestor", side_effect=lambda a, b: history.index(a) <= history.index(b)):
            first = self.tool.resolved_conflicts("candidate", None)
            later = self.tool.resolved_conflicts("candidate", "early")
            none = self.tool.resolved_conflicts("candidate", "candidate")
        self.assertIn("- `early` merged main, resolving a.py by hand", first)
        self.assertIn("- `late` merged main, resolving b.py by hand\n  - named as left out: the merge late leaves out b.py:3, "
                      "because kept on purpose", first)
        self.assertNotIn("early", later)
        self.assertIn("b.py", later)
        self.assertEqual(none, "")


class MergeCheckCommandTests(rd.CharacterizationCase):
    """The check where a merge is recorded: the lead's `lead-integrate merged --conflict`, which records a hunk named
    with `--keep` for the integration review to read first, and the lane's `base-merge --finish`."""

    run_quietly = True
    BUDGET = rd.IntegrationStepTests.BUDGET
    build_fixture = rd.IntegrationStepTests.build_fixture
    landed = rd.IntegrationStepTests.landed
    move_target = rd.IntegrationStepTests.move_target

    def integration_fixture(self):
        from tests.test_run_delivery import kept_fixture
        return kept_fixture(self, self.build_fixture)

    def shown(self, fx) -> dict:
        return json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                             "--dir", fx.tmp / "record", "show").stdout)

    def test_lead_integrate_merged_checks_each_conflict_and_records_a_named_hunk_for_the_review(self) -> None:
        fx = self.integration_fixture()
        m, path = fx.main, "src/tests_mod.py"
        # A hand-resolved merge recorded before the lead's changes begin: round 1's brief leaves it out.
        sh("git", "fetch", "-q", "origin", "main", cwd=m)
        earlier = sh("git", "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-p", "origin/main", "-m", "FX-1: an earlier merge",
                     cwd=m).stdout.strip()
        sh("git", "merge", "-q", "--ff-only", earlier, cwd=m)
        code, out = fx.flow("lead-integrate", "merged", "--head", earlier, "--conflict", "src/app.txt", cwd=m)
        self.assertEqual(code, 0, out)
        self.landed(fx)
        declare_listing(m)
        (m / path).write_text(BASE)
        (m / LOCK).write_text(lock_of(BASE))
        commit(m, "FX-1: a test module, and a listing of its digest")
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-1", "HEAD:main", cwd=m)
        self.move_target(fx, path, ADDED)
        self.move_target(fx, LOCK, lock_of(ADDED))
        (m / path).write_text(MOVED)
        (m / LOCK).write_text(lock_of(MOVED))
        commit(m, "FX-1: move test_two")
        sh("git", "fetch", "-q", "origin", "main", cwd=m)
        sh("git", "merge", "-q", "origin/main", cwd=m, check=False)

        def resolved(text):
            (m / path).write_text(text)
            (m / LOCK).write_text(lock_of(text))  # the listing recomputed from the merged tree: neither side's digest
            sh("git", "add", path, LOCK, cwd=m)

        # Both sides kept, the listing recomputed: recorded with no --keep, though neither side's digest survives.
        resolved(BOTH)
        kept = sh("git", "commit-tree", sh("git", "write-tree", cwd=m).stdout.strip(), "-p", "HEAD", "-p", "origin/main",
                  "-m", "FX-1: merge main, both sides kept", cwd=m).stdout.strip()
        code, out = fx.flow("lead-integrate", "merged", "--head", kept, "--conflict", path, "--conflict", LOCK, cwd=m)
        self.assertEqual(code, 0, out)
        resolved(MOVED)  # the integration's side whole: the target's line is lost
        sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--no-edit", cwd=m)
        merge = sh("git", "rev-parse", "HEAD", cwd=m).stdout.strip()
        before = len(self.shown(fx)["journal"])
        code, out = fx.flow("lead-integrate", "merged", "--head", merge, "--conflict", path, "--conflict", LOCK, cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn(f"the merge {merge[:10]}: the merge doesn't keep both sides", out)
        self.assertNotIn(f"{LOCK}:", out)
        self.assertIn(f"{path}:10 (theirs's hunk, 1 lines) is not in the result", out)
        self.assertEqual(len(self.shown(fx)["journal"]), before)
        for argv, said in ((["--keep", f"{path}:10"], "--keep needs --why"),
                           (["--why", "x"], "--why goes with --keep"),
                           (["--keep", "nonsense", "--why", "x"], "--keep nonsense names no hunk"),
                           (["--keep", f"{path}:10", "--keep", f"{path}:99", "--why", "x"],
                            f"--keep {path}:99 names no missing hunk")):
            with self.subTest(refused=said):
                code, out = fx.flow("lead-integrate", "merged", "--head", merge, "--conflict", path, *argv, cwd=m)
                self.assertEqual(code, 2, out)
                self.assertIn(said, out)
                self.assertEqual(len(self.shown(fx)["journal"]), before)
        why = "the target's assertion is covered by test_one"
        code, out = fx.flow("lead-integrate", "merged", "--head", merge, "--conflict", path, "--keep", f"{path}:10",
                            "--why", why, cwd=m)
        self.assertEqual(code, 0, out)
        journal = self.shown(fx)["journal"]
        merged, decided = journal[-2:]
        self.assertEqual((merged["kind"], merged["data"]["conflicts"]), ("integration.merged", [path]))
        self.assertEqual((decided["kind"], decided["because"], decided["data"]),
                         ("decision.recorded", [merged["id"]],
                          {"text": f"the merge {merge} leaves out {path}:10", "why": why}))
        sh("git", "push", "-q", "origin", "HEAD:feature/FX-1", cwd=m)
        code, out = fx.flow("lead-integrate", "review-prepare", "--round", 1, cwd=m)
        self.assertEqual(code, 0, out)
        brief = next((m / ".orchestration/review/FX-1/integration").glob("brief-r1-*.md")).read_text()
        context = brief.split("The subject is delivery FX-1's integration candidate", 1)[0]
        self.assertIn(f"- `{merge}` merged main, resolving {path} by hand", context)
        self.assertIn(f"named as left out: the merge {merge} leaves out {path}:10, because {why}", context)
        self.assertNotIn(earlier, brief)

    def test_base_merge_finish_commits_only_a_resolution_that_keeps_both_sides(self) -> None:
        fx = self.assigned_fixture()
        m, path = fx.main, "src/one_mod.py"
        delivery = m / ".agents/deliveries/FX-1.json"
        data = json.loads(delivery.read_text())
        data["stories"]["FX-2"]["inApp"] = "none"
        delivery.write_text(json.dumps(data, indent=2))
        declare_listing(m)
        (m / path).write_text(BASE)
        (m / LOCK).write_text(lock_of(BASE))
        commit(m, "A test module, and a listing of its digest")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)

        def resolve(text):
            (wt / path).write_text(text)
            (wt / LOCK).write_text(lock_of(text))  # recomputed from the merged tree, as the regenerator writes it
            sh("git", "add", path, LOCK, cwd=wt)

        def flow(*args, cwd=m, code=0):
            done, out = fx.flow(*args, cwd=cwd)
            self.assertEqual(done, code, out)
            return out

        wt = fx.lane("FX-2")
        (wt / path).write_text(MOVED)
        (wt / LOCK).write_text(lock_of(MOVED))
        commit(wt, "FX-2: move test_two")
        reviewed = sh("git", "rev-parse", "HEAD", cwd=wt).stdout.strip()
        review = wt / ".orchestration/review/FX-2"
        review.mkdir(parents=True)
        (review / "context.md").write_text("- fixture evidence\n")
        flow("review-prepare", "FX-2", "--round", 1, cwd=wt)
        write_results(review, 1, "FX-2", fx.lenses(wt))
        flow("review-reduce", "FX-2", "--round", 1, cwd=wt)
        (m / path).write_text(ADDED)
        (m / LOCK).write_text(lock_of(ADDED))
        commit(m, "Add a line inside test_two")
        flow("lead-push")
        self.assertIn("--keep and --why go with --finish", flow("base-merge", "FX-2", "--keep", f"{path}:10", cwd=wt, code=2))
        out = flow("base-merge", "FX-2", cwd=wt).splitlines()
        # With that authorization in the record, a merge of a commit it doesn't name: the same change, beside the base's.
        moved = sh("git", "rev-parse", "HEAD", cwd=m).stdout.strip()
        beside = sh("git", "commit-tree", f"{moved}^{{tree}}", "-p", f"{moved}~1", "-m", "Beside the base", cwd=m).stdout.strip()
        sh("git", "merge", "-q", "--no-commit", beside, cwd=wt, check=False)
        sh("git", "checkout", "-q", "--theirs", path, LOCK, cwd=wt)
        sh("git", "add", path, LOCK, cwd=wt)
        self.assertIn(f"no base merge authorized for FX-2 names {beside[:10]}", flow("base-merge", "FX-2", "--finish", cwd=wt, code=2))
        sh("git", "merge", "--abort", cwd=wt)
        self.assertIn("If a merge stops on a conflict, resolve it, `git add` the files, then finish it with:", out)
        finish = out[out.index("If a merge stops on a conflict, resolve it, `git add` the files, then finish it with:") + 1]
        self.assertTrue(finish.endswith("base-merge FX-2 --finish"), finish)
        sh(*shlex.split(next(line for line in out if line.startswith("git merge "))), cwd=wt, check=False)
        resolve(MOVED)
        out = flow("base-merge", "FX-2", "--finish", cwd=wt, code=2)
        self.assertNotIn(f"{LOCK}:", out)
        self.assertIn(f"{path}:10 (theirs's hunk, 1 lines) is not in the result", out)
        self.assertEqual(sh("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=wt, check=False).returncode, 0)
        (wt / path).write_text(BOTH)  # fixed in the working tree, not yet staged: the commit would record the index
        out = flow("base-merge", "FX-2", "--finish", cwd=wt, code=2)
        self.assertIn(f"{path}:10 (theirs's hunk, 1 lines) is not in the result", out)
        # The finish is the tool's own commit: a repository hook that refuses every commit doesn't stop it.
        hooks = fx.tmp / "refusing-hooks"
        hooks.mkdir()
        for hook in ("pre-commit", "commit-msg"):
            (hooks / hook).write_text("#!/bin/sh\necho refused by the repository hook >&2\nexit 1\n")
            (hooks / hook).chmod(0o755)
        fx.env = hooked(fx.env, hooks)
        held = sh("git", "hook", "run", "pre-commit", cwd=wt, env=fx.env, check=False)
        self.assertEqual((held.returncode, held.stderr.strip()), (1, "refused by the repository hook"))
        # Staged with the listing recomputed: neither side's digest survives, and it commits with no --keep.
        resolve(BOTH)
        out = flow("base-merge", "FX-2", "--finish", cwd=wt)
        self.assertIn("both sides kept", out)
        parents = sh("git", "rev-list", "--parents", "-n", "1", "HEAD", cwd=wt).stdout.split()[1:]
        self.assertEqual(len(parents), 2)
        self.assertIn("Delivery-Base-Merge", sh("git", "log", "-1", "--format=%B", cwd=wt).stdout)
        self.assertEqual(((wt / path).read_text(), (wt / LOCK).read_text()), (BOTH, lock_of(BOTH)))
        # Again from the reviewed head, leaving the base's line out on purpose: named, it is committed and journalled.
        sh("git", "reset", "-q", "--hard", reviewed, cwd=wt)
        out = flow("base-merge", "FX-2", cwd=wt).splitlines()
        sh(*shlex.split(next(line for line in out if line.startswith("git merge "))), cwd=wt, check=False)
        resolve(MOVED)
        why = "the base's assertion is covered elsewhere"
        out = flow("base-merge", "FX-2", "--finish", "--keep", f"{path}:10", "--why", why, cwd=wt)
        self.assertIn(f"except {path}:10, as named", out)
        said = sh("git", "log", "-1", "--format=%B", cwd=wt).stdout
        self.assertIn(f"Leaves out {path}:10, which the merge check names: {why}", said)
        self.assertTrue(said.strip().splitlines()[-1].startswith("Delivery-Base-Merge: "), said)


if __name__ == "__main__":
    unittest.main()
