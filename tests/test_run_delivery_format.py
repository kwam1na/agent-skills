"""Formatting through the delivery: the own config's `format`, which files `format` passes, and the fix it runs.

These cases use small git repositories and the tool loaded in process, and start no release build. Where formatting
reads at `gate`, the hand-off, `lead-push`, the queue, `lane-start` and `doctor` is in the classes that already build
those fixtures."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.quiet_git import quieten
from tests.test_run_delivery import fresh_tool

ROOT = Path(__file__).resolve().parents[1]

# A fix program that rewrites each file it is passed to the bytes "formatted\n", unless they are already those, and
# appends each argument it was passed, one a line, to the log its first argument names.
FIXER = (
    "import pathlib, sys\n"
    "log, files = pathlib.Path(sys.argv[1]), sys.argv[2:]\n"
    "with log.open('a') as out:\n"
    "    out.write('run\\n' + ''.join(f'{name}\\n' for name in files))\n"
    "for name in files:\n"
    "    path = pathlib.Path(name)\n"
    "    if path.read_text() != 'formatted\\n':\n"
    "        path.write_text('formatted\\n')\n")


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Fixture",
                           "-c", "user.email=fixture@example.test", "-c", "protocol.file.allow=always", *args],
                          cwd=cwd, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def write(root: Path, rel: str, text: str = "x\n") -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)


class ReadFormatTests(unittest.TestCase):
    """The own config's `format` loads when well formed, and anything else is a configuration conflict naming the
    field, which every command shows as it shows conflicts."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = fresh_tool("run_delivery_for_read_format")

    def test_a_minimal_format_loads_with_its_defaults(self) -> None:
        value, problems = self.tool.read_format({"check": "format", "fix": ["prettier", "--write", "{files}"]},
                                                "run-delivery.json")
        self.assertEqual(problems, [])
        self.assertEqual(value, {"check": "format", "fix": ["prettier", "--write", "{files}"], "exclude": [],
                                 "laneHooks": "run"})
        self.assertEqual(self.tool.read_format(None, "run-delivery.json"), (None, []))
        self.assertEqual(self.tool.read_format(["fmt"], "run-delivery.json"),
                         (None, ["run-delivery.json format must be an object, not ['fmt']"]))

    def test_each_wrong_member_is_a_conflict_naming_the_field(self) -> None:
        base = {"check": "format", "fix": ["fmt", "{files}"]}
        cases = {
            "an unknown member": ({**base, "files": "src"}, "format.files isn't a format member"),
            "a fix with no {files}": ({**base, "fix": ["fmt", "--write"]}, "format.fix must hold exactly one whole"),
            "{files} inside a larger element": ({**base, "fix": ["fmt", "--files={files}"]},
                                                "format.fix must hold exactly one whole"),
            "two {files} elements": ({**base, "fix": ["fmt", "{files}", "{files}"]},
                                     "format.fix must hold exactly one whole"),
            "laneHooks skip": ({**base, "laneHooks": "skip"}, "format.laneHooks must be run or bypass, not 'skip'"),
            "no check": ({"fix": base["fix"]}, "format.check must name the binding check"),
            "an empty check": ({**base, "check": ""}, "format.check must name the binding check"),
            "a fix element that isn't a string": ({**base, "fix": ["fmt", 3, "{files}"]}, "format.fix must be an argv"),
            "an empty fix element": ({**base, "fix": ["", "{files}"]}, "format.fix must be an argv"),
            "an exclude that isn't a list": ({**base, "exclude": "vendor/"}, "format.exclude must be a list"),
            "an empty ignoreFile": ({**base, "ignoreFile": ""}, "format.ignoreFile must be a repository path"),
        }
        for name, (value, said) in cases.items():
            with self.subTest(name):
                loaded, problems = self.tool.read_format(value, "run-delivery.json")
                self.assertIsNone(loaded)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"run-delivery.json {said}", problems[0])

    def test_format_refuses_where_none_is_declared(self) -> None:
        c = types.SimpleNamespace(format=None, name="run-delivery.json", require=lambda key: key)
        with mock.patch.object(self.tool, "cfg", lambda: c), self.assertRaises(self.tool.Stop) as raised:
            self.tool.format_cmd(types.SimpleNamespace(key="FX-2"))
        self.assertEqual(str(raised.exception), "run-delivery.json declares no format: see `format` in "
                                                "references/config.md")

    def test_a_command_refuses_a_wrong_format_as_a_configuration_conflict(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="run-delivery-format-config-"))
        self.addCleanup(shutil.rmtree, root, True)
        git(root, "init", "-q", "--initial-branch=main")
        quieten(root)
        write(root, ".agents/run-delivery.json", json.dumps(
            {"schemaVersion": "delivery-flow/1", "format": {"check": "format", "fix": ["fmt"], "laneHooks": "skip"}},
            indent=2) + "\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "config")
        with mock.patch.dict(os.environ, {"RUN_DELIVERY_CONFIG": ""}):
            with self.assertRaises(self.tool.Stop) as raised:
                self.tool.Config(root, need_delivery=False, tolerant=True, pick=False)
        said = str(raised.exception)
        self.assertIn("the repository's configs disagree", said)
        self.assertIn("format.fix must hold exactly one whole {files} element", said)
        self.assertIn("format.laneHooks must be run or bypass", said)


class FormatFilesTests(unittest.TestCase):
    """`format` passes what the story changed against the merge base with the delivery's base, committed or not, and
    untracked files git doesn't ignore; never a deleted file, a symlink, a submodule, what the tool writes or digests,
    or what `exclude` matches. It runs the fix over them in runs and prints what changed, staging nothing."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = fresh_tool("run_delivery_for_format_files")
        cls.base = Path(tempfile.mkdtemp(prefix="run-delivery-format-files-"))
        root = cls.root = cls.base / "repo"
        root.mkdir()
        git(root, "init", "-q", "--initial-branch=main")
        quieten(root)
        sub = cls.base / "sub"
        sub.mkdir()
        git(sub, "init", "-q", "--initial-branch=main")
        write(sub, "inner.txt")
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "inner")
        for rel in ("keep.txt", "edited.txt", "deleted.txt", "renamed-from.txt", "uncommitted.txt"):
            write(root, rel, f"{rel} on the base, long enough for git to see a rename of it\n")
        write(root, ".gitignore", "ignored.txt\n")
        for rel in (".agent-skills/active.json", ".agent-skills/generations/g/tool.py", ".agents/deliveries/FX-1.json",
                    "docs/plan.md", "docs/plan.lane-brief.md", "docs/plan.notes.md", "docs/plan.review.json"):
            write(root, rel)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(root, "checkout", "-q", "-b", "story")
        write(root, "edited.txt", "edited on the story\n")
        (root / "deleted.txt").unlink()
        git(root, "mv", "renamed-from.txt", "renamed-to.txt")
        write(root, "added.txt")
        write(root, "gen/excluded.txt")
        for rel in (".agent-skills/generations/g/tool.py", ".agents/deliveries/FX-1.json", "docs/plan.md",
                    "docs/plan.lane-brief.md", "docs/plan.notes.md", "docs/plan.review.json"):
            write(root, rel, "changed on the story\n")
        (root / "link.txt").symlink_to("keep.txt")
        git(root, "submodule", "add", "-q", str(sub), "sub")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "story")
        # The base moves after the fork: its change is never the story's. A file both have, changed on the base alone,
        # differs between the base's tip and the story, so only a list taken against the merge base leaves it out.
        git(root, "checkout", "-q", "main")
        write(root, "base-only.txt")
        write(root, "keep.txt", "keep.txt changed on the base after the fork\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base moves")
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(root, "checkout", "-q", "story")
        write(root, "uncommitted.txt", "changed, not committed\n")
        for rel in ("untracked.txt", "with space.txt", "it's \"quoted\".txt", "ignored.txt",
                    ".orchestration/review/FX-2/context.md", "records/FX-1/state.json"):
            write(root, rel)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.base, ignore_errors=True)

    def config(self, root: Path, **format_) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            base_ref="origin/main", remote="origin", base_branch="main", root=root,
            release=root / ".agent-skills/current", work=".orchestration", state_rel="records/FX-1",
            deliveries=root / ".agents/deliveries", delivery="FX-1", plan=Path("docs/plan.md"),
            lane_brief=Path("docs/plan.lane-brief.md"), brief_notes="docs/plan.notes.md",
            format={"check": "format", "fix": ["fmt", "{files}"], "exclude": ["gen/"], "laneHooks": "run", **format_})

    def test_the_list_is_the_change_against_the_merge_base_less_what_is_never_passed(self) -> None:
        files = self.tool.format_files(self.config(self.root), self.root)
        self.assertNotIn("keep.txt", files, "a change the base made after the fork was passed")
        # .gitmodules is a changed regular file, which the submodule's entry brought; the entry itself is not.
        self.assertEqual(sorted(files), sorted(["edited.txt", "renamed-to.txt", "added.txt", "uncommitted.txt",
                                                "untracked.txt", "with space.txt", "it's \"quoted\".txt",
                                                ".gitmodules"]))

    def test_the_fix_runs_over_the_list_prints_what_changed_and_stages_nothing(self) -> None:
        root = self.copy()
        log = root.parent / "fix.log"
        fixer = root.parent / "fixer.py"
        fixer.write_text(FIXER)
        write(root, "added.txt", "formatted\n")  # already formatted: passed, not changed
        c = self.config(root, fix=[sys.executable, str(fixer), str(log), "{files}"])
        staged = git(root, "diff", "--cached", "--name-only")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.tool.format_run(c, root, [])
        passed = [line for line in log.read_text().splitlines() if line != "run"]
        self.assertEqual(sorted(passed), sorted(self.tool.format_files(c, root)))
        self.assertIn("with space.txt", passed, "a path with a space is one argument")
        self.assertIn("it's \"quoted\".txt", passed, "a path with quotes is one argument")
        printed = sorted(line[len("formatted "):] for line in out.getvalue().splitlines() if line.startswith("formatted "))
        self.assertEqual(printed, sorted(set(passed) - {"added.txt"}))
        self.assertIn(f"format: {len(printed)} of {len(passed)} file(s) changed; nothing staged", out.getvalue())
        self.assertEqual(git(root, "diff", "--cached", "--name-only"), staged)

    def test_no_file_left_starts_no_fix_program(self) -> None:
        log = self.base / "never.log"
        fixer = self.base / "never.py"
        fixer.write_text(FIXER)
        c = self.config(self.root, fix=[sys.executable, str(fixer), str(log), "{files}"], exclude=["*"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.tool.format_run(c, self.root, [])
        self.assertFalse(log.exists(), "the fix program ran with no file")
        self.assertIn("no changed file to pass, so the fix didn't run", out.getvalue())

    def test_a_long_list_is_passed_in_several_runs_each_file_once(self) -> None:
        long = [f"long/file-{i:04d}-{'n' * 600}.txt" for i in range(150)]  # under the file count, over the bytes
        self.assertLess(len(long), self.tool.FORMAT_BATCH_FILES)
        self.assertGreater(sum(len(name) + 1 for name in long), self.tool.FORMAT_BATCH_BYTES)
        split = self.tool.format_batches(long)
        self.assertGreater(len(split), 1, "the byte limit didn't split the list")
        self.assertEqual([name for batch in split for name in batch], long)
        for batch in split:
            self.assertLessEqual(sum(len(name) + 1 for name in batch), self.tool.FORMAT_BATCH_BYTES)
        names = [f"many/file-{i:04d}-{'n' * 180}.txt" for i in range(self.tool.FORMAT_BATCH_FILES + 50)]
        batches = self.tool.format_batches(names)
        self.assertGreater(len(batches), 1)
        self.assertEqual([name for batch in batches for name in batch], names)
        for batch in batches:
            self.assertLessEqual(len(batch), self.tool.FORMAT_BATCH_FILES)
            self.assertLessEqual(sum(len(name) + 1 for name in batch), self.tool.FORMAT_BATCH_BYTES)
        root = self.copy()
        for name in names[:self.tool.FORMAT_BATCH_FILES + 5]:
            write(root, name)
        log = root.parent / "fix.log"
        fixer = root.parent / "fixer.py"
        fixer.write_text(FIXER)
        c = self.config(root, fix=[sys.executable, str(fixer), str(log), "{files}"])
        with contextlib.redirect_stdout(io.StringIO()):
            self.tool.format_run(c, root, [])
        lines = log.read_text().splitlines()
        passed = [line for line in lines if line != "run"]
        self.assertGreater(lines.count("run"), 1)
        self.assertEqual(sorted(passed), sorted(set(passed)), "a file was passed twice")
        self.assertEqual(sorted(passed), sorted(self.tool.format_files(c, root)))

    def test_a_failing_fix_exits_non_zero_with_its_output(self) -> None:
        root = self.copy()
        c = self.config(root, fix=[sys.executable, "-c", "import sys; print('the formatter choked'); sys.exit(3)",
                                   "{files}"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(self.tool.Stop) as raised:
            self.tool.format_run(c, root, [])
        self.assertIn("the formatter choked", out.getvalue())
        self.assertIn("exited 3", str(raised.exception))

    def test_an_unresolvable_fix_names_the_prepare_step_and_changes_nothing(self) -> None:
        root = self.copy()
        before = self.snapshot(root)
        c = self.config(root, fix=["node_modules/.bin/prettier", "--write", "{files}"])
        with self.assertRaises(self.tool.Stop) as raised:
            self.tool.format_run(c, root, [["npm", "ci"]])
        said = str(raised.exception)
        self.assertIn("the fix program node_modules/.bin/prettier doesn't resolve", said)
        self.assertIn("run the binding's prepare step (npm ci) here first", said)
        self.assertEqual(self.snapshot(root), before)

    def copy(self) -> Path:
        """A copy of the shared repository this case may change."""
        target = Path(tempfile.mkdtemp(prefix="run-delivery-format-copy-")) / "repo"
        self.addCleanup(shutil.rmtree, target.parent, True)
        shutil.copytree(self.root, target, symlinks=True)
        return target

    @staticmethod
    def snapshot(root: Path) -> dict[str, bytes]:
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
                if p.is_file() and not p.is_symlink() and ".git" not in p.relative_to(root).parts}


class FormatDoctorRowTests(unittest.TestCase):
    """doctor's `format` row, in process over a small repository: wrong for a check that isn't a guard, a binding
    without selection.lead, a placeholder a run at a commit can't fill and a fix program that doesn't resolve; warn for
    each tracked path the tool writes or digests that the formatter's ignore file leaves unexcluded, and for the lane
    hook bypass; ok otherwise."""

    TRACKED = (".agent-skills/active.json", ".agents/deliveries/FX-1.json", "docs/plan.md", "docs/plan.lane-brief.md",
               "docs/plan.review.json")
    ALL_EXCLUDED = ".agent-skills/\n.agents/deliveries/\ndocs/plan.md\ndocs/*.lane-brief.md\ndocs/*.review.json\n"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = fresh_tool("run_delivery_for_format_doctor")
        cls.root = Path(tempfile.mkdtemp(prefix="run-delivery-format-doctor-"))
        git(cls.root, "init", "-q", "--initial-branch=main")
        quieten(cls.root)
        for rel in cls.TRACKED:
            write(cls.root, rel)
        git(cls.root, "add", "-A")
        git(cls.root, "commit", "-q", "-m", "tracked")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.root, ignore_errors=True)

    def row(self, *, fmt: dict | None = None, guards=("format",), lead=True, argv=("fmt-check", "--all"),
            prepare=(), ignore: str | None = None) -> tuple[str, str]:
        root = self.root
        ignore_file = root / ".prettierignore"
        if ignore is None:
            ignore_file.unlink(missing_ok=True)
        else:
            ignore_file.write_text(ignore)
            self.addCleanup(ignore_file.unlink, True)
        fmt = {"check": "format", "fix": [sys.executable, "{files}"], "exclude": [], "laneHooks": "run",
               **({"ignoreFile": ".prettierignore"} if ignore is not None else {}), **(fmt or {})}
        paths = dict(release=root / ".agent-skills/current", root=root, work=".orchestration",
                     state_rel=".orchestration/state", deliveries=root / ".agents/deliveries")
        doctor = self.tool.Doctor.__new__(self.tool.Doctor)
        doctor.root = root
        doctor.c = types.SimpleNamespace(format=fmt, name="run-delivery.json", delivery=None, **paths)
        doctor.delivery = types.SimpleNamespace(delivery="FX-1", plan=Path("docs/plan.md"),
                                                lane_brief=Path("docs/plan.lane-brief.md"), brief_notes=None, **paths)
        entry = {"id": "format", "argv": list(argv), "cwd": ".", "reasons": ["every candidate"], "prerequisites": []}
        doctor.binding = {"selection": {"lead": lead, "catalogue": [entry], "guards": list(guards)}}
        with mock.patch.object(self.tool, "prepare_commands", lambda: [list(step) for step in prepare]):
            return doctor.format_row()

    def test_each_wrong_answer_names_its_fix(self) -> None:
        cases = {
            "a check the binding doesn't define": (dict(fmt={"check": "nosuch"}),
                                                   "format.check nosuch names no check of the binding"),
            "a check that isn't a guard": (dict(guards=()), "format.check format isn't in the binding's selection.guards"),
            "selection.lead off": (dict(lead=False), "the binding's selection.lead is off"),
            "a placeholder a run at a commit can't fill": (dict(argv=("fmt-check", "{baseHead}", "{workRoot}")),
                                                           "the format check format uses {baseHead}, which a run at a "
                                                           "commit has no value for"),
            "a fix program that doesn't resolve": (dict(fmt={"fix": ["node_modules/.bin/prettier", "{files}"]}),
                                                   "format.fix's program node_modules/.bin/prettier doesn't resolve"),
        }
        for name, (kwargs, said) in cases.items():
            with self.subTest(name):
                status, detail = self.row(ignore=self.ALL_EXCLUDED, **kwargs)
                self.assertEqual(status, "wrong", detail)
                self.assertIn(said, detail)
                self.assertIn("fix:", detail)

    def test_a_fix_program_the_prepare_steps_make_is_ok(self) -> None:
        self.assertEqual(self.row(fmt={"fix": ["node_modules/.bin/prettier", "{files}"]}, prepare=[["npm", "ci"]],
                                  ignore=self.ALL_EXCLUDED),
                         ("ok", "format is a guard; format.fix runs node_modules/.bin/prettier"))

    def test_a_check_using_only_the_placeholders_a_commit_fills_is_ok(self) -> None:
        status, detail = self.row(argv=("fmt-check", "{treeSha}", "--cache", "{workRoot}/fmt"), ignore=self.ALL_EXCLUDED)
        self.assertEqual(status, "ok", detail)

    def test_an_ignore_file_that_does_not_exist_is_a_warning(self) -> None:
        status, detail = self.row(fmt={"ignoreFile": ".missingignore"})
        self.assertEqual(status, "warn", detail)
        self.assertIn("format.ignoreFile .missingignore doesn't exist, so nothing checked that the formatter leaves "
                      ".agent-skills/", detail)

    def test_an_ignore_file_that_covers_every_path_is_ok(self) -> None:
        status, detail = self.row(ignore=self.ALL_EXCLUDED)
        self.assertEqual(status, "ok", detail)

    def test_each_unexcluded_path_is_a_warning(self) -> None:
        status, detail = self.row(ignore=".agent-skills/\n.agents/deliveries/\ndocs/*.lane-brief.md\ndocs/plan.md\n")
        self.assertEqual(status, "warn", detail)
        self.assertIn(".prettierignore leaves docs/plan.review.json unexcluded", detail)
        self.assertNotIn("docs/plan.md,", detail)
        status, detail = self.row(ignore="docs/*.review.json\n")
        self.assertEqual(status, "warn", detail)
        self.assertIn(".prettierignore leaves .agent-skills/, .agents/deliveries/, docs/plan.md, docs/plan.lane-brief.md "
                      "unexcluded", detail)

    def test_with_no_ignore_file_the_paths_are_named_as_unchecked(self) -> None:
        status, detail = self.row()
        self.assertEqual(status, "warn", detail)
        self.assertIn("no format.ignoreFile, so nothing checked that the formatter leaves .agent-skills/, "
                      ".agents/deliveries/, docs/plan.md, docs/plan.lane-brief.md, docs/plan.review.json alone", detail)

    def test_the_lane_hook_bypass_is_a_warning(self) -> None:
        status, detail = self.row(fmt={"laneHooks": "bypass"}, ignore=self.ALL_EXCLUDED)
        self.assertEqual(status, "warn", detail)
        self.assertIn("every repository hook is skipped on lane checkouts' commits", detail)

    def test_no_format_is_not_applicable(self) -> None:
        doctor = self.tool.Doctor.__new__(self.tool.Doctor)
        doctor.c = types.SimpleNamespace(format=None, name="run-delivery.json")
        self.assertEqual(doctor.format_row(), ("skipped-ok", "(no format declared in run-delivery.json)"))


class PatternTests(unittest.TestCase):
    """The gitignore-style patterns `exclude` and the formatter's ignore file are read as."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = fresh_tool("run_delivery_for_format_patterns")

    def test_patterns(self) -> None:
        cases = [(".orchestration/", ".orchestration/review/x.md", True), (".orchestration/", "a/.orchestration", False),
                 ("docs/plans/*.review.json", "docs/plans/p.review.json", True),
                 ("/docs/plans/*.md", "x/docs/plans/p.md", False), ("*.lock", "a/b/c.lock", True),
                 ("gen/", "src/gen/x.txt", True), ("docs/plans/p.md", "docs/plans/p.md", True)]
        for pattern, path, matches in cases:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(self.tool.pattern_matches(pattern, path), matches)
        self.assertEqual(self.tool.ignore_patterns("# a comment\n\n.orchestration/\n!keep.md\n  *.lock  \n"),
                         [".orchestration/", "*.lock"])


if __name__ == "__main__":
    unittest.main()
