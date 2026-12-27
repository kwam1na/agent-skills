"""`lead-plan change`: a flag its kind doesn't use is refused, and `--kind removed --criterion` drops one criterion.

A plan change once meant to drop one criterion removed its whole story, because `--kind removed` read only
`--subjects` and ignored `--criterion`. These cases run the installed tool on the fixture delivery with the plan
chapter on: every refusal leaves the delivery file, the plan, the record's journal, the changes log and the lead's
commit as they were, and a dropped criterion leaves its story and its other criteria in place.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_run_delivery import (Fixture, add_story, commit, doctor_lines, installed_release, kept_fixture,
                                     plan_delivery, setup_delivery, sh, write_results)

RUN_QUIETLY = True


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:  # it exists, but isn't ours to signal
        return True


def folder_processes(folder: Path) -> list[str]:
    """Each process, other than this one, whose command line names the case's folder, as "pid: command". A row
    that starts with no pid, the rest of a command line holding a newline, is not a process of its own."""
    names = (str(folder), os.path.realpath(folder))
    rows = subprocess.run(["ps", "-A", "-o", "pid=,command="], capture_output=True, text=True).stdout.splitlines()
    return [f"{pid}: {command}" for pid, _, command in (row.strip().partition(" ") for row in rows)
            if pid.isdigit() and int(pid) != os.getpid() and any(name in command for name in names)]


def kept_case_fixture(case: unittest.TestCase, build, *args, **settings):
    """kept_fixture's copy of the delivery `build` makes, and a check that it holds for every case: whatever the case
    left running in its folder, found there as the case ends, is gone by the pid it ran as once the case's cleanup has
    run, and nothing runs there, before the next case gets the folder back."""
    ran: list[str] = []
    folder: list[Path] = []
    case.addCleanup(lambda: case.assertEqual(
        ([row for row in ran if pid_alive(int(row.split(":", 1)[0]))], folder_processes(folder[0])), ([], []),
        "a process the case started outlived its cleanup"))
    made = kept_fixture(case, build, *args, **settings)
    folder.append((made[0] if isinstance(made, tuple) else made).tmp)
    case.addCleanup(lambda: ran.extend(folder_processes(folder[0])))
    return made


class KeptCaseGuardTests(unittest.TestCase):
    """This module's `kept_case_fixture` fails the case that leaves a process running in its folder, and passes one
    that stops what it starts or starts nothing. Each is a throwaway case on a bare folder kept the same way."""

    class Folder:
        """The least a kept fixture is: a folder of its own, an environment, and a close that removes the folder."""

        def __init__(self) -> None:
            self.tmp = Path(tempfile.mkdtemp(prefix="kept-guard-"))
            self.env: dict = {}

        def close(self) -> None:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def run_case(self, start: bool, stop: bool) -> unittest.TestResult:
        started: list = []
        folder_class = self.Folder

        class Case(unittest.TestCase):
            def build(self) -> object:
                folder = folder_class()
                self.addCleanup(folder.close)
                return folder

            def test_it(self) -> None:
                fx = kept_case_fixture(self, self.build)
                if start:
                    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)",
                                                os.path.realpath(fx.tmp / "left")])
                    started.append(process)
                    if stop:
                        self.addCleanup(lambda: (process.kill(), process.wait()))

        result = unittest.TestResult()
        try:
            Case("test_it").run(result)
        finally:
            for process in started:  # never left behind, whatever the case did
                if process.poll() is None:
                    process.kill()
                process.wait()
            Case.doClassCleanups()
        return result

    def test_a_case_that_leaves_its_process_running_fails(self) -> None:
        result = self.run_case(start=True, stop=False)
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0), result.errors)
        self.assertIn("a process the case started outlived its cleanup", result.failures[0][1])

    def test_a_case_that_stops_what_it_started_passes(self) -> None:
        result = self.run_case(start=True, stop=True)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_a_case_that_starts_nothing_passes(self) -> None:
        result = self.run_case(start=False, stop=False)
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_a_process_table_row_that_starts_with_no_pid_breaks_no_check(self) -> None:
        # As ps prints the rest of a command line that holds a newline, as a row of its own, on a busy machine.
        real = subprocess.run

        def table(argv, *args, **kwargs):
            done = real(argv, *args, **kwargs)
            if argv[:2] == ["ps", "-A"]:
                done.stdout += "next line of another process's command\n"
            return done

        with mock.patch.object(subprocess, "run", table):
            for start, stop in ((False, False), (True, True)):
                with self.subTest(start=start):
                    result = self.run_case(start=start, stop=stop)
                    self.assertTrue(result.wasSuccessful(), result.failures + result.errors)


class LeadPlanChangeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def lead(self) -> tuple[Fixture, object]:
        """The fixture delivery, started, and what a refused change must leave as it was. The class builds it once and
        puts it back in the same folder for each case."""
        fx, path = kept_case_fixture(self, self.build_lead)
        read = lambda p: p.read_bytes() if p.exists() else None
        held = lambda: (path.read_bytes(), (fx.main / "docs/plan.md").read_bytes(), read(fx.tmp / "record/plan.json"),
                        read(fx.tmp / "record/journal.jsonl"), read(fx.tmp / "flow-log/plan-changes.jsonl"),
                        sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout)
        return fx, held

    def build_lead(self) -> tuple[Fixture, Path]:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        path = plan_delivery(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx, path

    def refused(self, fx: Fixture, held, argv: list[str], words: str) -> None:
        before = held()
        code, out = fx.flow("lead-plan", "change", *argv, "--why", "W", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn(words, out)
        self.assertEqual(held(), before, argv)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=fx.main).stdout, "", argv)

    def removed_subjects(self, fx: Fixture) -> list[str]:
        """The stories the close no longer waits on, as the tool's own `removed_subjects` reads the changes log."""
        probe = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import run_delivery as flow; "
                 "print(json.dumps(sorted(flow.removed_subjects(flow.Config(Path.cwd(), 'FX-1')))))")
        done = subprocess.run([sys.executable, "-B", "-c", probe, str(fx.tool.parent)], cwd=fx.main, env=fx.env, text=True,
                              capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def plan(self, fx: Fixture) -> dict:
        path = fx.tmp / "record/plan.json"
        checked = sh(sys.executable, "-B", fx.release / "skills/delivery-views/scripts/views_common.py", "check-plan", path,
                     check=False)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        return json.loads(path.read_text())

    def test_rewording_updates_a_generated_name_and_keeps_an_authored_one_and_the_approved_snapshot(self) -> None:
        fx, _ = self.lead()
        before = self.plan(fx)["approved"]
        add = ["--covers", json.dumps({"criteria": [], "proofs": []})]
        for ident, wording, extra, expected in [
            ("finish-2", "Keep balances private. Exercise the shared page.", add, "Keep balances private"),
            ("finish-2", "Keep refunds private. Check both themes.", [], "Keep refunds private"),
            ("acs", "Every check still runs.", [], "Every criterion"),
            ("accounts", "Check balances. Inspect the report.", [*add, "--label", "Check balances"], "Check balances"),
            ("accounts", "Read the statements instead.", [], "Check balances"),
            ("first", "Verify balances.", add, "Verify balances"),
            ("second", "Verify balances.", add, "Verify balances (2)"),
            ("first", "Verify deposits.", [], "Verify deposits"),
            ("second", "Verify refunds.", [], "Verify refunds"),
        ]:
            code, out = fx.flow("lead-plan", "change", "--kind", "finish", "--finish", ident, "--text", wording,
                                *extra, "--why", "Clarify what the lead must verify.", cwd=fx.main)
            self.assertEqual(code, 0, out)
            current = self.plan(fx)
            self.assertEqual(current["approved"], before)
            line = next(line for line in current["finish"] if line["id"] == ident)
            self.assertEqual((line["text"], line["label"]), (wording, expected))
            self.assertNotIn("generatedLabel", line)
            if not extra:
                self.assertEqual(current["changes"][-1]["after"], wording)

    def test_a_flag_the_kind_does_not_use_is_refused_by_name_and_nothing_is_written(self) -> None:
        fx, held = self.lead()
        covers = json.dumps({"criteria": "all", "proofs": []})
        for argv, words in (
                (["--kind", "removed", "--subjects", "FX-3", "--text", "x"],
                 "--kind removed doesn't use --text; it is for --kind added or relaxed or changed or finish"),
                (["--kind", "removed", "--subjects", "FX-3", "--lane", "lane-1"],
                 "--kind removed doesn't use --lane; it is for --kind added"),
                (["--kind", "removed", "--subjects", "FX-3", "--after"], "--kind removed doesn't use --after"),
                (["--kind", "removed", "--subjects", "FX-3", "--covers", covers], "--kind removed doesn't use --covers"),
                (["--kind", "removed", "--subjects", "FX-3", "--finish", "acs"], "--kind removed doesn't use --finish"),
                (["--kind", "removed", "--subjects", "FX-3", "--label", "L"], "--kind removed doesn't use --label"),
                (["--kind", "finish", "--finish", "acs", "--covers", covers, "--subjects", "FX-2"],
                 "--kind finish doesn't use --subjects; it is for --kind added or removed or relaxed or changed"),
                (["--kind", "finish", "--finish", "acs", "--covers", covers, "--criterion", "one-loads"],
                 "--kind finish doesn't use --criterion"),
                (["--kind", "relaxed", "--subjects", "FX-2", "--criterion", "one-fails", "--text", "x", "--finish", "acs"],
                 "--kind relaxed doesn't use --finish; it is for --kind finish"),
                (["--kind", "changed", "--subjects", "FX-2", "--criterion", "one-fails", "--text", "x", "--label", "L"],
                 "--kind changed doesn't use --label; it is for --kind finish"),
                (["--kind", "added", "--subjects", "FX-3", "--criterion", "two-x", "--text", "x", "--lane", "lane-1"],
                 "FX-3 is already a story of FX-1, so --kind added doesn't use --lane"),
                (["--kind", "added", "--subjects", "FX-3", "--criterion", "two-x", "--text", "x", "--after", "FX-2"],
                 "FX-3 is already a story of FX-1, so --kind added doesn't use --after"),
                (["--kind", "finish", "--finish", "acs", "--text", "New words", "--label", "L"],
                 "finish line acs already exists, so --kind finish doesn't use --label; it is for a new line")):
            with self.subTest(argv=argv):
                self.refused(fx, held, argv, words)
        # The drop's own refusals: a criterion the story lacks, its last one, one a finish line still names, and
        # more than one story.
        for argv, words in (
                (["--kind", "removed", "--subjects", "FX-2", "--criterion", "no-such"], "FX-2 has no criterion no-such"),
                (["--kind", "removed", "--subjects", "FX-2", "--criterion", "two-renders"], "FX-2 has no criterion two-renders"),
                (["--kind", "removed", "--subjects", "FX-3", "--criterion", "two-renders"],
                 "two-renders is FX-3's last criterion; a story keeps at least one, so remove the story instead, with "
                 "--kind removed --subjects FX-3"),
                (["--kind", "removed", "--subjects", "FX-2", "--criterion", "one-fails"],
                 "finish line acs covers one-fails; take it out of its --covers first"),
                (["--kind", "removed", "--subjects", "FX-2", "FX-3", "--criterion", "one-fails"],
                 "--kind removed with --criterion drops that criterion from one story in --subjects")):
            with self.subTest(argv=argv):
                self.refused(fx, held, argv, words)
        self.assertEqual(self.plan(fx)["changes"], [])
        # A story added by hand without its reason is still refused by name, whether a change removes it or only one of
        # its criteria: a drop keeps the story, so it doesn't excuse it.
        add_story(fx, fx.main / ".agents/deliveries/FX-1.json", "FX-5",
                  criteria=[{"id": "fx-5-works", "text": "FX-5 works"}, {"id": "fx-5-fails", "text": "FX-5 fails"}])
        self.refused(fx, held, ["--kind", "removed", "--subjects", "FX-5", "--criterion", "fx-5-fails"], "FX-5 has no `why`")

    def test_removed_with_a_criterion_drops_only_that_criterion_and_records_it_with_its_reason(self) -> None:
        fx, held = self.lead()
        m = fx.main
        # A line covering every criterion names none, so it holds no criterion back from a drop.
        code, out = fx.flow("lead-plan", "change", "--kind", "finish", "--finish", "acs", "--covers",
                            json.dumps({"criteria": "all", "proofs": ["merged"]}), "--why", "One-fails leaves the plan.", cwd=m)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("lead-plan", "change", "--kind", "removed", "--subjects", "FX-2", "--criterion", "one-fails",
                            "--why", "The failure copy moves to its own story.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("recorded c2: removed one-fails from FX-2", out)
        self.assertEqual(sh("git", "log", "-1", "--format=%s", cwd=m).stdout.strip(),
                         "FX-1: plan change c2 (removed one-fails from FX-2)")
        committed = json.loads(sh("git", "show", "HEAD:.agents/deliveries/FX-1.json", cwd=m).stdout)
        self.assertEqual(committed["stories"]["FX-2"]["criteria"], [{"id": "one-loads", "text": "Thing one loads"}])
        self.assertEqual(committed["stories"]["FX-3"]["criteria"], [{"id": "two-renders", "text": "Thing two renders"}])
        self.assertEqual(sh("git", "status", "--porcelain", cwd=m).stdout, "")
        plan = self.plan(fx)
        self.assertEqual([(u["subject"], u.get("removed", False), [c["id"] for c in u["criteria"]]) for u in plan["units"]],
                         [("FX-2", False, ["one-loads"]), ("FX-3", False, ["two-renders"])])
        change = plan["changes"][-1]
        self.assertEqual(change, {"id": "c2", "at": change["at"], "kind": "removed", "subjects": ["FX-2"],
                                  "criteria": ["one-fails"], "by": "lead", "why": "The failure copy moves to its own story.",
                                  "source": "lead-plan", "before": "Thing one says when it fails"})
        record = json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                               "--dir", fx.tmp / "record", "show").stdout)
        self.assertEqual([p["subject"] for p in record["state"]["planned"]], ["FX-2", "FX-3"], "the story left the record")
        # The rebuild after it finds the drop explained, so no unrecorded change joins it.
        code, out = fx.flow("lead-reconcile", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertEqual([c["id"] for c in self.plan(fx)["changes"]], ["c1", "c2"], out)
        # The close still waits on FX-2: a dropped criterion removes no story. A whole story's removal still counts.
        self.assertEqual(self.removed_subjects(fx), [])
        code, out = fx.flow("lead-plan", "change", "--kind", "removed", "--subjects", "FX-3", "--why", "Folded into FX-2.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.removed_subjects(fx), ["FX-3"])
        # The criterion is gone, so a second drop of it is refused and writes nothing.
        self.refused(fx, held, ["--kind", "removed", "--subjects", "FX-2", "--criterion", "one-fails"],
                     "FX-2 has no criterion one-fails")
        # Nor does a recorded drop explain FX-2 leaving the delivery file by hand: drift still records that removal.
        path = m / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        del d["stories"]["FX-2"]
        path.write_text(json.dumps(d, indent=2))
        probe = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import run_delivery as flow; "
                 "c = flow.Config(Path.cwd(), 'FX-1'); "
                 "log = [*flow.read_plan_log(c), {'type': 'change', 'id': 'c9', 'kind': 'removed', 'subjects': ['FX-2'], "
                 "'criteria': ['one-loads'], 'by': 'lead'}]; "
                 "print(json.dumps([e for e in flow.plan_drift(c, log) if e['type'] == 'change']))")
        done = subprocess.run([sys.executable, "-B", "-c", probe, str(fx.tool.parent)], cwd=m, env=fx.env, text=True,
                              capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        drift = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual([(e["kind"], e["subjects"], e["by"]) for e in drift], [("removed", ["FX-2"], "unrecorded")])


    def planned_after(self, fx: Fixture) -> dict:
        """Each planned story's `after` in the record, as the live view's waits read it."""
        record = json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                               "--dir", fx.tmp / "record", "show").stdout)
        return {p["subject"]: p.get("after", []) for p in record["state"]["planned"]}

    def test_changed_with_after_alone_moves_a_running_story_s_dependencies_and_records_before_and_after(self) -> None:
        fx, held = self.lead()
        m = fx.main
        committed = lambda: json.loads(sh("git", "show", "HEAD:.agents/deliveries/FX-1.json", cwd=m).stdout)["stories"]
        # From none to a key it did not have.
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-3", "--after", "FX-2",
                            "--why", "Thing two renders what thing one loads.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("recorded c1: changed FX-3", out)
        self.assertEqual(sh("git", "log", "-1", "--format=%s", cwd=m).stdout.strip(), "FX-1: plan change c1 (changed FX-3)")
        self.assertEqual(sh("git", "status", "--porcelain", cwd=m).stdout, "")
        self.assertEqual(committed()["FX-3"]["after"], ["FX-2"])
        self.assertEqual(committed()["FX-3"]["criteria"], [{"id": "two-renders", "text": "Thing two renders"}])
        self.assertEqual(self.planned_after(fx), {"FX-2": [], "FX-3": ["FX-2"]})
        change = self.plan(fx)["changes"][-1]
        self.assertEqual({k: change.get(k) for k in ("id", "kind", "subjects", "criteria", "by", "why", "before", "after")},
                         {"id": "c1", "kind": "changed", "subjects": ["FX-3"], "criteria": None, "by": "lead",
                          "why": "Thing two renders what thing one loads.", "before": "not blocked", "after": "after FX-2"})
        # From one story to none: the record no longer orders FX-3 after FX-2.
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-3", "--after",
                            "--why", "Thing two moves to its own lane.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertNotIn("after", committed()["FX-3"])
        self.assertEqual(self.planned_after(fx), {"FX-2": [], "FX-3": []})
        changes = self.plan(fx)["changes"]
        self.assertEqual([(c["id"], c["before"], c["after"]) for c in changes],
                         [("c1", "not blocked", "after FX-2"), ("c2", "after FX-2", "not blocked")])
        # The rebuild finds both explained: no unrecorded change joins them.
        code, out = fx.flow("lead-reconcile", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertEqual([c["id"] for c in self.plan(fx)["changes"]], ["c1", "c2"], out)
        # Each refusal writes nothing.
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-3", "--after", "FX-2", "FX-2",
                            "--why", "Back after thing one.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertEqual(committed()["FX-3"]["after"], ["FX-2"], "a key given twice is recorded once")
        self.assertEqual(self.plan(fx)["changes"][-1]["after"], "after FX-2")
        # A third story after FX-3, so a cycle can run through a story between.
        code, out = fx.flow("lead-plan", "change", "--kind", "added", "--subjects", "FX-4", "--title", "Thing three",
                            "--text", "Thing three works", "--lane", "lane-1", "--after", "FX-3",
                            "--why", "Thing three builds on thing two.", cwd=m)
        self.assertEqual(code, 0, out)
        for argv, words in (
                (["--kind", "changed", "--subjects", "FX-2", "--after", "FX-4"],
                 "--after FX-4 would make a cycle: FX-2 after FX-4 after FX-3 after FX-2"),
                (["--kind", "changed", "--subjects", "FX-2", "--after", "FX-3"],
                 "--after FX-3 would make a cycle: FX-2 after FX-3 after FX-2"),
                (["--kind", "changed", "--subjects", "FX-2", "--after", "FX-2"],
                 "--after FX-2 would make a cycle: FX-2 after FX-2"),
                (["--kind", "changed", "--subjects", "FX-2", "--after", "FX-9"],
                 "--after FX-9 isn't a story of FX-1 or of a sibling delivery it has read"),
                (["--kind", "changed", "--subjects", "FX-2", "--after", "--criterion", "one-loads", "--text", "x"],
                 "--kind changed takes --after alone or --criterion with --text"),
                (["--kind", "changed", "--subjects", "FX-2", "FX-3", "--after"],
                 "--kind changed with --after takes one story in --subjects"),
                (["--kind", "changed", "--subjects", "FX-3", "--after", "FX-2"], "FX-3 is already after FX-2: nothing to change")):
            with self.subTest(argv=argv):
                self.refused(fx, held, argv, words)
        # A rerun after the record's patch failed patches the planned entry alone, committing and recording nothing.
        record = json.loads((fx.tmp / "record/state.json").read_text())
        record["planned"] = [{k: v for k, v in i.items() if k != "after" or i["subject"] != "FX-3"} for i in record["planned"]]
        (fx.tmp / "record/state.json").write_text(json.dumps(record))  # a fixture shortcut for a failed patch
        head, logged = sh("git", "rev-parse", "HEAD", cwd=m).stdout, (fx.tmp / "flow-log/plan-changes.jsonl").read_bytes()
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-3", "--after", "FX-2",
                            "--why", "Back after thing one.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("FX-3's planned entry now reads after FX-2, as the delivery file does", out)
        self.assertEqual(self.planned_after(fx), {"FX-2": [], "FX-3": ["FX-2"], "FX-4": ["FX-3"]})
        self.assertEqual((sh("git", "rev-parse", "HEAD", cwd=m).stdout, (fx.tmp / "flow-log/plan-changes.jsonl").read_bytes()),
                         (head, logged))
        # A running story, handed off and in the queue, still takes a change of its dependencies.
        record = json.loads((fx.tmp / "record/state.json").read_text())
        record["queue"].append({"subject": "FX-3", "title": "two", "lane": "lane-2", "stage": "queued", "head": "a" * 40,
                                "syncedHead": None, "checks": [], "runId": None, "order": 1, "leadInputs": [],
                                "reportedRounds": 1})
        record["planned"] = [i for i in record["planned"] if i["subject"] != "FX-3"]
        (fx.tmp / "record/state.json").write_text(json.dumps(record))  # a fixture shortcut for "it is in the queue"
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-3", "--after",
                            "--why", "Thing two no longer waits.", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertNotIn("after", committed()["FX-3"])
        self.assertEqual(self.plan(fx)["changes"][-1]["before"], "after FX-2")
        # A story that has merged keeps the dependencies it merged under.
        record = json.loads((fx.tmp / "record/state.json").read_text())
        record["queue"] = [{**i, "stage": "merged", "syncedHead": "a" * 40} if i["subject"] == "FX-3" else i
                           for i in record["queue"]]
        (fx.tmp / "record/state.json").write_text(json.dumps(record))  # a fixture shortcut for "it merged"
        self.refused(fx, held, ["--kind", "changed", "--subjects", "FX-3", "--after", "FX-2"],
                     "FX-3 has merged, so its dependencies no longer order anything")


    DECISIONS = ('## Decisions recorded here\n\nDecisions 1 and 2 are the program\'s.\n\n1. **Copy.** "Couldn\'t be loaded." is the error copy.\n'
                 '- A note beside it.\n'
                 '2. **Retries.** None in this delivery.\n'
                 '   It stays so until the next.\n\n'
                 '   - Shown once.\n'
                 '   - Logged.\n\n'
                 'Proposed here, each the operator\'s to rule on:\n\n'
                 '4) **Gap.** The list skips three.\n\n'
                 'These bind every lane.\n\n'
                 '- A note that numbers nothing.\n')

    def decided(self, fx: Fixture, decisions: str | None = DECISIONS) -> None:
        """The fixture plan with its decisions as a numbered list (or replaced), committed and pushed."""
        plan = fx.main / "docs/plan.md"
        text = plan.read_text()
        table = text[text.index("\n## ") + 1:text.index("## Stories")]  # what stands between the title and the stories
        plan.write_text(text.replace(table, (decisions + "\n") if decisions is not None else ""))
        commit(fx.main, "FX-1: the plan's decisions")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)

    def decisions(self, fx: Fixture) -> tuple[str, list[dict]]:
        """The plan's decisions section, and what plan_decisions reads from it."""
        text = (fx.main / "docs/plan.md").read_text()
        body = text[text.index("## Decisions"):text.index("## Stories")].rstrip("\n")
        return body, fx.call("plan_decisions", body, cwd=fx.main)

    def changes(self, fx: Fixture) -> list[dict]:
        return [json.loads(line) for line in (fx.tmp / "flow-log/plan-changes.jsonl").read_text().splitlines()
                if json.loads(line)["type"] == "change"]

    def test_an_amendment_rides_a_change_in_one_commit_marked_with_its_id(self) -> None:
        fx, held = self.lead()
        self.decided(fx)
        amend = lambda n, words, *argv: fx.flow("lead-plan", "change", *argv, "--decision", str(n), "--amendment", words,
                                                "--why", "W", cwd=fx.main)
        code, out = amend(1, "The copy also names  the retry.", "--kind", "changed", "--subjects", "FX-2",
                          "--criterion", "one-loads", "--text", "Thing one loads, and says so")
        self.assertEqual(code, 0, out)
        [first] = self.changes(fx)
        self.assertEqual(sh("git", "show", "--name-only", "--format=", "HEAD", cwd=fx.main).stdout.split(),
                         [".agents/deliveries/FX-1.json", "docs/plan.md"])
        self.assertIn("committed the delivery file and the plan", out)
        body, read = self.decisions(fx)
        self.assertIn(f'1. **Copy.** "Couldn\'t be loaded." is the error copy.\n\n   - Amended during delivery (plan '
                      f'change {first["id"]}): The copy also names the retry.\n- A note beside it.\n2. **Retries.**', body)
        # plan_decisions reads every top-level item; the bullet after the closing paragraph is one, and numbers nothing.
        self.assertEqual([decision["head"] for decision in read],
                         ["Copy.", "A note beside it.", "Retries.", "Gap.", "A note that numbers nothing."])
        self.assertIn([f"Amended during delivery (plan change {first['id']}): The copy also names the retry."],
                      [block.get("items") for block in read[0]["body"] if isinstance(block, dict)])
        # Two in a row: to the multi-line decision with its own bullets, after them, then to it again; the next id each.
        code, out = amend(2, "Retries come later.", "--kind", "changed", "--subjects", "FX-3", "--criterion",
                          "two-renders", "--text", "Thing two renders fast")
        self.assertEqual(code, 0, out)
        code, out = amend(2, "Still none.", "--kind", "relaxed", "--subjects", "FX-3", "--criterion", "two-renders",
                          "--text", "Thing two renders")
        self.assertEqual(code, 0, out)
        ids = [change["id"] for change in self.changes(fx)]
        self.assertEqual(ids, [first["id"], f"c{int(first['id'][1:]) + 1}", f"c{int(first['id'][1:]) + 2}"])
        body, read = self.decisions(fx)
        self.assertIn(f"   - Logged.\n   - Amended during delivery (plan change {ids[1]}): Retries come later.\n"
                      f"   - Amended during delivery (plan change {ids[2]}): Still none.\n\nProposed here, each the "
                      "operator's to rule on:\n\n4) **Gap.**", body)
        self.assertEqual(len(read), 5)
        # A list numbered with a gap, a paragraph between its items: 4 is the item numbered 4, and 3 is no item.
        code, out = amend(4, "Three is never used.", "--kind", "changed", "--subjects", "FX-2", "--criterion",
                          "one-fails", "--text", "Thing one says when it fails, plainly")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.decisions(fx)[0].endswith(
            f"4) **Gap.** The list skips three.\n\n   - Amended during delivery (plan change {self.changes(fx)[-1]['id']}): "
            "Three is never used.\n\nThese bind every lane.\n\n- A note that numbers nothing."))
        self.refused(fx, held, ["--kind", "changed", "--subjects", "FX-2", "--criterion", "one-fails", "--text", "x",
                                "--decision", "3", "--amendment", "A"],
                     "plan.no_decision: the plan has no decision numbered 3; it numbers 1, 2, 4\n")
        # A change the plan check refuses: both files restored, no commit, and the next change takes the id it would.
        before = held()
        code, out = amend(1, "Never kept.", "--kind", "changed", "--subjects", "FX-2", "--criterion", "one-loads",
                          "--text", "x" * 5000)
        self.assertEqual(code, 2, out)
        self.assertEqual(held(), before)
        self.assertEqual(sh("git", "status", "--porcelain", cwd=fx.main).stdout, "")
        # A story added whole, with an amendment: its section and the amendment in the one commit.
        code, out = amend(1, "FX-9 joins for the copy.", "--kind", "added", "--subjects", "FX-9", "--title", "Thing nine",
                          "--text", "Thing nine works", "--lane", "lane-1")
        self.assertEqual(code, 0, out)
        last = self.changes(fx)[-1]
        self.assertEqual(last["id"], f"c{len(self.changes(fx))}")
        text = (fx.main / "docs/plan.md").read_text()
        self.assertIn("### FX-9. Thing nine", text)
        self.assertIn(f"(plan change {last['id']}): FX-9 joins for the copy.", text)
        self.assertEqual(sh("git", "show", "--name-only", "--format=", "HEAD", cwd=fx.main).stdout.split(),
                         [".agents/deliveries/FX-1.json", "docs/plan.md"])

    def test_an_amendment_without_its_pair_or_its_decision_is_refused_by_name_and_nothing_is_written(self) -> None:
        fx, held = self.lead()
        change = ["--kind", "changed", "--subjects", "FX-2", "--criterion", "one-loads", "--text", "Thing one loads!"]
        self.refused(fx, held, [*change, "--decision", "1"], "--decision goes with --amendment")
        self.refused(fx, held, [*change, "--amendment", "A"], "--amendment goes with --decision")
        self.refused(fx, held, [*change, "--decision", "1", "--amendment", " "], "--amendment needs words")
        # The fixture's decisions are a table, not a numbered list; a bulleted list isn't numbered either.
        self.refused(fx, held, [*change, "--decision", "1", "--amendment", "A"], "plan.decisions_unnumbered")
        self.decided(fx, "## Decisions\n\n- **Copy.** It says so.\n- **Retries.** None.\n")
        self.refused(fx, held, [*change, "--decision", "1", "--amendment", "A"], "plan.decisions_unnumbered")
        self.decided(fx, "## Decision log\n\n1. Not a decisions section.\n")
        self.refused(fx, held, [*change, "--decision", "1", "--amendment", "A"], "plan.no_decisions")
        self.decided(fx, "## Context\n\n### Decisions\n\n1. Not a level-2 section.\n")
        self.refused(fx, held, [*change, "--decision", "1", "--amendment", "A"], "plan.no_decisions")
        # Without --decision, a change is as before: the delivery file alone.
        code, out = fx.flow("lead-plan", "change", *change, "--why", "W", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(sh("git", "show", "--name-only", "--format=", "HEAD", cwd=fx.main).stdout.split(),
                         [".agents/deliveries/FX-1.json"])
        self.assertIn("committed the delivery file;", out)

    def test_a_refused_amendment_writes_no_late_snapshot(self) -> None:
        """A delivery started before its criteria has no plan snapshot: a refused amendment takes none."""
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        path = setup_delivery(fx)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        d = json.loads(path.read_text())
        d["stories"]["FX-2"]["criteria"] = [{"id": "one-loads", "text": "Thing one loads"}]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: criteria after the start")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        log = fx.tmp / "flow-log/plan-changes.jsonl"
        before = log.read_bytes() if log.exists() else None
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-2", "--criterion", "one-loads",
                            "--text", "Thing one loads fast", "--decision", "9", "--amendment", "A", "--why", "W",
                            cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("plan.decisions_unnumbered", out)
        self.assertEqual(log.read_bytes() if log.exists() else None, before)


    # -- a program's plans have one home ---------------------------------------------------------------------------

    def homed(self, fx: Fixture, home: str = "default", folder: str | None = None) -> None:
        """The configuration's `plans`, home `home`, in `folder` when given, committed and published."""
        config = fx.main / ".agents/run-delivery.json"
        settings = json.loads(config.read_text())
        settings["plans"] = {"home": home, **({"folder": folder} if folder else {})}
        config.write_text(json.dumps(settings, indent=2) + "\n")
        commit(fx.main, f"Plans live on {home}")
        sh("git", "remote", "set-head", "origin", "main", cwd=fx.main)
        self.pushed(fx)

    def edited(self, fx: Fixture, path: str, words: str = "edited\n", subject: str | None = None) -> None:
        (fx.main / path).parent.mkdir(parents=True, exist_ok=True)
        (fx.main / path).write_text(words)
        commit(fx.main, subject or f"Edit {path}")

    def tip(self, fx: Fixture) -> str:
        return sh("git", "ls-remote", "origin", "refs/heads/feature/FX-1", cwd=fx.main).stdout.split()[0]

    def pushed(self, fx: Fixture) -> str:
        code, out = fx.flow("lead-push", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.tip(fx), sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout.strip())
        return out

    def push_refused(self, fx: Fixture, *said: str) -> str:
        """lead-push refused, saying each of `said`, with nothing published; the refused commit is dropped after."""
        before = self.tip(fx)
        code, out = fx.flow("lead-push", cwd=fx.main)
        sh("git", "reset", "-q", "--hard", before, cwd=fx.main)
        self.assertEqual(code, 2, out)
        for words in (*said, "so nothing was published"):
            self.assertIn(words, out)
        self.assertEqual(self.tip(fx), before)
        return out

    def test_a_plan_edit_off_its_home_is_refused_at_lead_push_naming_the_home_and_a_wrong_home_at_doctor(self) -> None:
        fx, _ = self.lead()
        self.edited(fx, "docs/plans/x.md")
        self.pushed(fx)  # no plans key: no rule, as today
        config = fx.main / ".agents/run-delivery.json"
        settings = json.loads(config.read_text())
        config.write_text(json.dumps({**settings, "plans": {"home": "elsewhere"}}, indent=2) + "\n")
        code, out = fx.flow("doctor", cwd=fx.main)
        self.assertEqual(doctor_lines(out)["configuration"][0], "wrong", out)
        self.assertIn("plans.home is 'elsewhere'; it must be default or integration", out)
        config.write_text(json.dumps(settings, indent=2) + "\n")
        self.homed(fx)
        self.edited(fx, "docs/plans/x.md", "again\n")
        self.push_refused(fx, "changes docs/plans/x.md, and plans.home is default: plans under docs/plans/ are edited "
                              "on main only; land the change through main")
        self.edited(fx, "src/app.txt", "outside the folder\n")
        self.pushed(fx)
        with self.subTest("a merge whose own resolution edits a plan is refused like any commit"):
            lead = sh("git", "rev-parse", "--abbrev-ref", "HEAD", cwd=fx.main).stdout.strip()
            sh("git", "switch", "-q", "-c", "side", cwd=fx.main)
            self.edited(fx, "src/side.txt", "side\n")
            sh("git", "switch", "-q", lead, cwd=fx.main)
            sh("git", "merge", "-q", "--no-ff", "--no-commit", "side", cwd=fx.main)
            (fx.main / "docs/plans/x.md").write_text("edited in the merge\n")
            commit(fx.main, "Merge side")
            self.push_refused(fx, "(Merge side) changes docs/plans/x.md")
        with self.subTest("a push to the default branch, every plan's home, is never refused"):
            sh("git", "remote", "set-head", "origin", "feature/FX-1", cwd=fx.main)  # the default branch is this base
            self.edited(fx, "docs/plans/x.md", "edited on its home\n")
            self.pushed(fx)
            sh("git", "remote", "set-head", "origin", "main", cwd=fx.main)
        with self.subTest("with no default branch known, a plan edit is refused, saying how to learn it"):
            sh("git", "remote", "set-head", "origin", "--delete", cwd=fx.main)
            self.edited(fx, "docs/plans/x.md", "edited with no home known\n")
            self.push_refused(fx, "origin's default branch isn't known here; run git remote set-head origin --auto")
            sh("git", "remote", "set-head", "origin", "main", cwd=fx.main)
        with self.subTest("home integration: the program plan, homed on the default branch, is refused here"):
            self.homed(fx, "integration")
            self.edited(fx, "docs/plans/program.md")
            self.push_refused(fx, "changes docs/plans/program.md, and plans.home is integration")
        with self.subTest("home integration: the delivery's own plan is edited on its integration base, no other"):
            self.homed(fx, "integration", "docs")
            self.edited(fx, "docs/plan.md", (fx.main / "docs/plan.md").read_text() + "\nOn its home.\n")
            self.pushed(fx)
            self.edited(fx, "docs/other.md")
            self.push_refused(fx, "changes docs/other.md, and plans.home is integration: only docs/plan.md is edited "
                                  "on feature/FX-1, and every other plan under docs/ on main")
        with self.subTest("folder plans: an edit under docs/plans is pushed and one under plans/ refused"):
            self.homed(fx, "default", "plans")
            self.edited(fx, "docs/plans/x.md", "outside the folder now\n")
            self.pushed(fx)
            self.edited(fx, "plans/x.md")
            self.push_refused(fx, "changes plans/x.md")

    def test_the_workflows_own_plan_writes_and_a_brought_copy_push_under_a_default_home_and_a_hand_edit_does_not(self) -> None:
        fx, _ = self.lead()
        self.decided(fx)
        # The Units table lead-add-lane writes its row into, in the plan before its home is set.
        plan = fx.main / "docs/plan.md"
        self.edited(fx, "docs/plan.md", plan.read_text() + "\n## Units and order\n\n| Tier | Lane | Items, in order | "
                    "Owns |\n| --- | --- | --- | --- |\n| 1 | 1 | FX-2 | `src/one*` |\n| 1 | 2 | FX-3 | `src/two*` |\n")
        self.pushed(fx)
        self.homed(fx, "default", "docs")
        code, out = fx.flow("lead-plan", "change", "--kind", "changed", "--subjects", "FX-2", "--criterion", "one-loads",
                            "--text", "Thing one loads, and says so", "--decision", "1", "--amendment", "Says so.",
                            "--why", "W", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.pushed(fx)
        self.edited(fx, "docs/plan.md", plan.read_text() + "\nBy hand.\n")
        self.push_refused(fx, "(Edit docs/plan.md) changes docs/plan.md, and plans.home is default")
        code, out = fx.flow("lead-add-lane", "--lane", "lane-3", "--why", "W", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.pushed(fx)
        with self.subTest("this delivery's plan change that also edits another plan is refused, naming that plan"):
            (fx.main / "docs/other.md").write_text("other\n")
            self.edited(fx, "docs/plan.md", plan.read_text() + "\nMore.\n", subject="FX-1: plan change c9 (W)")
            self.push_refused(fx, "(FX-1: plan change c9 (W)) changes docs/other.md, and plans.home is default")
        with self.subTest("this delivery's plan change that also changes a file outside the folder is pushed"):
            (fx.main / "src/app.txt").write_text("beside the plan change\n")
            self.edited(fx, "docs/plan.md", plan.read_text() + "\nBeside.\n", subject="FX-1: plan change c9 (W)")
            self.pushed(fx)
        with self.subTest("another delivery's plan change on this delivery's plan is refused"):
            self.edited(fx, "docs/plan.md", plan.read_text() + "\nMore.\n", subject="FX-9: plan change c1 (W)")
            self.push_refused(fx, "(FX-9: plan change c1 (W)) changes docs/plan.md")
        home = sh("git", "show", "origin/main:docs/plan.md", cwd=fx.main).stdout
        with self.subTest("the default branch's copy brought byte for byte is pushed; one byte more is an edit"):
            self.edited(fx, "docs/plan.md", home + "!", subject="Bring the plan")
            self.push_refused(fx, "(Bring the plan) changes docs/plan.md")
            self.edited(fx, "docs/plan.md", home, subject="Bring the plan")
            (fx.main / "docs/plans").mkdir(exist_ok=True)
            (fx.main / "docs/plans/plan.md").write_text("another plan\n")
            sh("git", "add", "-A", cwd=fx.main)
            sh("git", "commit", "-q", "--amend", "--no-edit", cwd=fx.main)
            self.push_refused(fx, "changes docs/plans/plan.md")
            self.edited(fx, "docs/plan.md", home, subject="Bring the plan")
            self.pushed(fx)

    def test_a_lanes_hand_off_of_a_plan_edit_off_its_home_is_refused_before_it_is_checked(self) -> None:
        fx, _ = self.lead()
        self.homed(fx, "default", "docs")
        code, out = fx.flow("lead-own", "--grant", "docs/plan.md", "--lane", "lane-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wt = fx.lane("FX-2")
        (wt / "docs/plan.md").write_text((wt / "docs/plan.md").read_text() + "\nBy the lane.\n")
        commit(wt, "FX-2: edit the plan")
        review = wt / ".orchestration/review/FX-2"
        review.mkdir(parents=True)
        (review / "context.md").write_text("- fixture evidence\n")
        for argv in (("gate", "FX-2"), ("review-prepare", "FX-2", "--round", 1)):
            code, out = fx.flow(*argv, cwd=wt)
            self.assertEqual(code, 0, out)
        write_results(review, 1, "FX-2", fx.lenses(wt))
        for argv in (("review-reduce", "FX-2", "--round", 1), ("push", "FX-2")):
            code, out = fx.flow(*argv, cwd=wt)
            self.assertEqual(code, 0, out)
        body = fx.tmp / "body.md"
        body.write_text("Summary\n")
        code, out = fx.flow("open-pr", "FX-2", "--title", "FX-2: one", "--body-file", body, cwd=wt)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("handoff", "FX-2", "--pr", "https://forge.test/pr/1", cwd=wt)
        self.assertEqual(code, 2, out)
        self.assertIn("(FX-2: edit the plan) changes docs/plan.md, and plans.home is default", out)
        self.assertIn("so nothing was handed off", out)
        kinds = [json.loads(line)["kind"] for line in (fx.tmp / "record/journal.jsonl").read_text().splitlines()]
        self.assertNotIn("handoff.checked", kinds)

    def test_a_decision_records_the_plan_headings_it_supersedes_and_refuses_one_the_plan_lacks(self) -> None:
        fx, _ = self.lead()
        plan = fx.main / "docs/plan.md"
        self.edited(fx, "docs/plan.md", plan.read_text() + "\n## Finish line\n\nAll of it.\n\n#### Deep\n")
        journal = fx.tmp / "record/journal.jsonl"
        before = journal.read_bytes()
        code, out = fx.flow("lead-decide", "--text", "T", "--why", "W", "--supersedes", "Nowhere", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("docs/plan.md has no ## or ### heading 'Nowhere', so nothing was recorded", out)
        self.assertEqual(journal.read_bytes(), before)
        code, out = fx.flow("lead-decide", "--text", "T", "--why", "W", "--supersedes", "Deep", cwd=fx.main)
        self.assertEqual(code, 2, out)  # a #### heading is no ## or ### heading
        self.assertIn("has no ## or ### heading 'Deep'", out)
        self.assertEqual(journal.read_bytes(), before)
        code, out = fx.flow("lead-decide", "--text", "T", "--why", "W", "--supersedes", "Finish   line", "--supersedes",
                            "S1 (FX-2). Thing one (AC1). Regex `/api/one$`", cwd=fx.main)
        self.assertEqual(code, 0, out)
        # The plan is rebuilt after it, so a later entry may follow, and the chapter has what each heading said at once.
        self.assertRegex(out, r"(?m)^plan: ")
        entry = [entry for entry in map(json.loads, journal.read_text().splitlines()) if entry["kind"] == "decision.recorded"][-1]
        self.assertEqual((entry["kind"], entry["data"]),
                         ("decision.recorded", {"text": "T", "why": "W", "supersedes": [
                             "Finish line", "S1 (FX-2). Thing one (AC1). Regex `/api/one$`"]}))



# What approvals_current, doctor's approvals row and the merge controls' clear_for_merge say of one record folder, read
# in one process, as JSON: the verdict, the row, and the controls' refusal, null when they clear a merge of no held
# subject, so that only the approvals can refuse it. The row is taken from doctor's table, so a row the table lacks
# fails the probe.
APPROVALS_PROBE = """
import json, sys, types
from pathlib import Path
sys.path.insert(0, sys.argv[1]); import run_delivery as flow
sys.path.insert(0, sys.argv[2]); import delivery_state
folder = Path(sys.argv[3])
d = flow.CFG = flow.Config(Path.cwd(), "FX-1")
d.state = folder
doctor = flow.Doctor(types.SimpleNamespace(doctor_delivery="FX-1", delivery="FX-1"))
doctor.delivery = d
journal = flow.shown_record(d.release, folder)["journal"]
# Through doctor's own table of rows, as `doctor --delivery` reaches it, after the delivery row it needs.
[row] = [row for row in doctor.rows() if row[0] == "approvals"]
assert row[1:3] == ("approvals and their waits", ("delivery",)), row
import controls
try:
    controls.clear_for_merge(journal, [], folder)
    refused = None
except controls.writer.Held as error:
    refused = str(error)
print(json.dumps([delivery_state.approvals_current(journal, folder), list(row[3]()), refused]))
"""

# `lead-plan approval` run in-process with every journal append the state tool would make refused, as a write that
# fails after the commit.
FAILED_APPEND_PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1]); import run_delivery as flow
real = flow.state_tool
def refusing(*args, **kwargs):
    if args and args[0] == "journal":
        if "wait.named" in args:  # what plan.json holds as the approval's wait is journalled
            plan = json.loads((flow.cfg().state / "plan.json").read_text())
            print("plan at the wait:", json.dumps(next(a for a in plan["approvals"] if a["id"] == "approval-2")),
                  file=sys.stderr)
        raise flow.Stop("the journal append failed")
    return real(*args, **kwargs)
flow.state_tool = refusing
flow.main(sys.argv[2:])
"""


class ApprovalWaitTests(unittest.TestCase):
    """A merge-gating approval's wait: `lead-plan approval` journals it and its clear, `lead-wait-on --clear` leaves it
    to the approval, and `approvals_current` and doctor's `approvals` row agree on whether the record's approvals and
    their waits match (the shared approvals test)."""

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def gated(self, *gating: dict) -> Fixture:
        """The fixture delivery, started, with two waiting approvals that gate nothing yet, and `gating` after them. The
        class builds each once and puts it back in the same folder for each case."""
        return kept_case_fixture(self, self.build_gated, *gating)

    def build_gated(self, *gating: dict) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        path = plan_delivery(fx)
        d = json.loads(path.read_text())
        d["approvals"] = [{"id": "approval-1", "text": "Legal clears the terms", "state": "waiting"},
                          {"id": "approval-2", "text": "Copy review", "state": "waiting"}, *gating]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: approvals")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx

    def journal(self, fx: Fixture, folder: Path | None = None) -> list[dict]:
        return json.loads(sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                             "--dir", folder or fx.tmp / "record", "show").stdout)["journal"]

    def waits(self, fx: Fixture) -> list[dict]:
        return self.waits_in(fx, fx.tmp / "record")

    def waits_in(self, fx: Fixture, folder: Path) -> list[dict]:
        scripts = str(fx.release / "skills/orchestrate-work/scripts")
        probe = ("import json, sys; sys.path.insert(0, sys.argv[1]); import delivery_state; "
                 "journal = json.loads(sys.stdin.read()); "
                 "print(json.dumps([delivery_state.standing_waits(journal), sorted(delivery_state.merge_held(journal))]))")
        done = subprocess.run([sys.executable, "-B", "-c", probe, scripts], input=json.dumps(self.journal(fx, folder)),
                              text=True, capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def verdict(self, fx: Fixture, folder: Path) -> tuple[bool, str, str]:
        """approvals_current's verdict and doctor's approvals row on `folder`; the merge controls refuse a merge exactly
        when the verdict is False, naming the approvals."""
        done = subprocess.run([sys.executable, "-B", "-c", APPROVALS_PROBE, str(fx.tool.parent),
                               str(fx.release / "skills/orchestrate-work/scripts"), str(folder)],
                              cwd=fx.main, env=fx.env, text=True, capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        current, (row, detail), refused = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(refused, None if current else "Verify approvals against the delivery file.", detail)
        return current, row, detail

    def copy(self, fx: Fixture, edit=None) -> Path:
        """A copy of the record's folder, its plan.json changed by `edit` when given."""
        folder = Path(tempfile.mkdtemp(dir=fx.tmp)) / "record"
        shutil.copytree(fx.tmp / "record", folder)
        if edit is not None:
            plan = json.loads((folder / "plan.json").read_text())
            edit(plan)
            (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        return folder

    def test_lead_plan_approval_journals_a_gating_approvals_wait_and_its_clear_and_leaves_its_clear_to_itself(self) -> None:
        fx = self.gated()
        self.assertEqual(self.waits(fx), [[], []])
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", "--gates", "merge",
                            "--stories", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        delivery = json.loads((fx.main / ".agents/deliveries/FX-1.json").read_text())
        self.assertEqual(delivery["approvals"][0], {"id": "approval-1", "text": "Legal clears the terms",
                                                    "state": "waiting", "gates": "merge", "stories": ["FX-2"]})
        self.assertEqual(sh("git", "status", "--porcelain", cwd=fx.main).stdout, "")
        [wait], held = self.waits(fx)
        self.assertEqual((wait.get("subject"), wait["data"], held),
                         (None, {"on": "approval approval-1", "text": "Legal clears the terms", "holds": "merge",
                                 "approval": "approval-1", "stories": ["FX-2"]}, ["FX-2"]))
        self.assertIn(f"recorded the wait on approval approval-1 for approval approval-1, holding FX-2's merges "
                      f"(journal entry {wait['id']})", out)
        # Its wait clears only with the approval: lead-wait-on refuses it, naming the command, and writes nothing.
        before = self.journal(fx)
        code, out = fx.flow("lead-wait-on", "--clear", str(wait["id"]), cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("lead-plan approval approval-1 --state done", out)
        self.assertEqual(self.journal(fx), before)
        # A story the delivery lacks is refused, and nothing is written.
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", "--gates", "merge",
                            "--stories", "FX-99", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("FX-99 isn't a story of FX-1", out)
        self.assertEqual(self.journal(fx), before)
        # A story the approval gates can't leave the plan first: the approval would name a story the delivery lacks.
        head = sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout
        code, out = fx.flow("lead-plan", "change", "--kind", "removed", "--subjects", "FX-2", "--why", "W", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("approval approval-1 gates FX-2; take it out of the approval's stories first", out)
        self.assertEqual((sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout, self.journal(fx)), (head, before))
        self.assertEqual(sh("git", "status", "--porcelain", cwd=fx.main).stdout, "")
        # Done journals the clear; waiting again journals a fresh wait, and FX-2 is held again.
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "done", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.waits(fx), [[], []])
        [cleared] = [entry for entry in self.journal(fx) if entry["kind"] == "wait.cleared"]
        self.assertEqual((cleared["answers"], cleared["data"]), ([wait["id"]], {"on": "approval approval-1"}))
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", cwd=fx.main)
        self.assertEqual(code, 0, out)
        [again], held = self.waits(fx)
        self.assertGreater(again["id"], wait["id"])
        self.assertEqual(held, ["FX-2"])
        # The same approval again commits nothing and journals nothing: the record already holds its wait.
        head, before = sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout, self.journal(fx)
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("nothing committed", out)
        self.assertEqual((sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout, self.journal(fx)), (head, before))
        # Re-targeted while it waits, its wait is cleared and one fresh wait holds the new stories, then the new party.
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", "--stories", "FX-3",
                            cwd=fx.main)
        self.assertEqual(code, 0, out)
        [moved], held = self.waits(fx)
        self.assertEqual((moved["data"]["on"], moved["data"]["stories"], held), ("approval approval-1", ["FX-3"], ["FX-3"]))
        answered = [i for entry in self.journal(fx) if entry["kind"] == "wait.cleared" for i in entry["answers"]]
        self.assertIn(again["id"], answered)
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", "--who", "Legal", cwd=fx.main)
        self.assertEqual(code, 0, out)
        [party], held = self.waits(fx)
        self.assertEqual((party["data"]["on"], party["data"]["stories"], held), ("Legal", ["FX-3"], ["FX-3"]))
        self.assertIn(moved["id"], [i for entry in self.journal(fx) if entry["kind"] == "wait.cleared"
                                    for i in entry["answers"]])
        # One with `who` set waits on that party, holding every merge when it names no story.
        code, out = fx.flow("lead-plan", "approval", "approval-2", "--state", "waiting", "--gates", "merge", "--who",
                            "Legal", cwd=fx.main)
        self.assertEqual(code, 0, out)
        waits, _ = self.waits(fx)
        self.assertEqual(waits[-1]["data"], {"on": "Legal", "text": "Copy review", "holds": "merge",
                                             "approval": "approval-2"})

    def test_approvals_current_is_true_exactly_when_doctors_approvals_row_is_ok(self) -> None:
        fx = self.gated()
        cases = {"no approvals": (self.copy(fx), True, "ok")}

        def gating(fx: Fixture, *argv: str) -> None:
            code, out = fx.flow("lead-plan", "approval", "approval-1", *argv, cwd=fx.main)
            self.assertEqual(code, 0, out)

        gating(fx, "--state", "waiting", "--gates", "merge", "--stories", "FX-2")
        cases["a waiting merge-gating approval and its wait"] = (self.copy(fx), True, "ok")
        gating(fx, "--state", "done")
        cases["the approval done and its wait cleared"] = (self.copy(fx), True, "ok")
        gating(fx, "--state", "waiting")

        def set_field(field, value):
            return lambda plan: plan["approvals"][0].__setitem__(field, value)

        cases["an approval wait whose approval was set start by hand"] = (
            self.copy(fx, set_field("gates", "start")), False, "wrong")
        cases["a wait whose stories differ from the approval's"] = (
            self.copy(fx, set_field("stories", ["FX-3"])), False, "wrong")
        cases["a standing wait whose on differs from the approval's"] = (
            self.copy(fx, set_field("who", "Legal")), False, "wrong")
        cases["a merge-gating approval set done by hand while its wait stands"] = (
            self.copy(fx, set_field("state", "done")), False, "wrong")
        twice = self.copy(fx)
        sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py", "--dir", twice,
           "journal", "--kind", "wait.named", "--data",
           json.dumps({"on": "approval approval-1", "text": "Legal clears the terms", "holds": "merge",
                       "approval": "approval-1", "stories": ["FX-2"]}))
        cases["two standing waits for one approval"] = (twice, False, "wrong")

        def remove_fx2(plan):
            next(unit for unit in plan["units"] if unit["subject"] == "FX-2")["removed"] = True

        cases["an approval gating a story removed from the plan"] = (self.copy(fx, remove_fx2), False, "wrong")
        missing = self.copy(fx)
        (missing / "plan.json").unlink()
        cases["a missing plan.json"] = (missing, False, "missing")
        broken = self.copy(fx)
        (broken / "plan.json").write_text("{")
        cases["a plan.json that is not JSON"] = (broken, False, "wrong")
        # The agreed case: the commit lands, then every journal append fails.
        before = (fx.tmp / "record/journal.jsonl").read_bytes()
        head = sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout
        done = subprocess.run([sys.executable, "-B", "-c", FAILED_APPEND_PROBE, str(fx.tool.parent), "lead-plan", "approval",
                               "approval-2", "--state", "waiting", "--gates", "merge"],
                              cwd=fx.main, env=fx.env, text=True, capture_output=True, timeout=300)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("approval approval-2 is committed, but", done.stderr)
        self.assertIn("lead-plan approval approval-2 --state waiting again", done.stderr)
        # plan.json already held the committed approval when its wait was journalled.
        [said] = [line for line in done.stderr.splitlines() if line.startswith("plan at the wait: ")]
        self.assertEqual(json.loads(said.removeprefix("plan at the wait: ")),
                         {"id": "approval-2", "text": "Copy review", "state": "waiting", "gates": "merge"})
        self.assertNotEqual(sh("git", "rev-parse", "HEAD", cwd=fx.main).stdout, head)
        self.assertEqual((fx.tmp / "record/journal.jsonl").read_bytes(), before)
        cases["a delivery-file commit whose wait failed to journal"] = (self.copy(fx), False, "wrong")
        for name, (folder, current, row) in cases.items():
            with self.subTest(name):
                found, said, detail = self.verdict(fx, folder)
                self.assertEqual((found, said), (current, row), detail)
                self.assertEqual(found, said == "ok")
        # The repair the failure names journals what the record lacks.
        code, out = fx.flow("lead-plan", "approval", "approval-2", "--state", "waiting", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.verdict(fx, fx.tmp / "record")[:2], (True, "ok"))

    def rehold(self, fx: Fixture, folder: Path, holds: str) -> dict:
        """The one standing approval wait in `folder`'s journal, changed by hand to hold `holds`."""
        lines = (folder / "journal.jsonl").read_text().splitlines()
        [at] = [i for i, line in enumerate(lines) if json.loads(line)["kind"] == "wait.named"]
        entry = json.loads(lines[at])
        self.assertEqual(entry["data"]["holds"], "merge")
        entry["data"]["holds"] = holds
        lines[at] = json.dumps(entry)
        (folder / "journal.jsonl").write_text("\n".join(lines) + "\n")
        [wait], _ = self.waits_in(fx, folder)
        self.assertEqual(wait["data"]["holds"], holds)
        return entry

    def test_approvals_current_refuses_a_mismatched_hold_and_an_invalid_or_missing_plan_shape(self) -> None:
        fx = self.gated()
        # A complete delivery-plan/1 that leaves out the optional approvals, with no approval wait, is current.
        unlisted = self.copy(fx, lambda plan: plan.pop("approvals"))
        self.assertEqual(self.verdict(fx, unlisted)[:2], (True, "ok"))
        # With no wait outstanding, a plan.json that isn't a delivery-plan/1 can't be verified.
        cases = {"plan.json {}": (self.copy(fx, lambda plan: plan.clear()), "plan.json isn't a delivery-plan/1"),
                 "another schemaVersion": (self.copy(fx, lambda plan: plan.__setitem__("schemaVersion", "delivery-plan/2")),
                                           "plan.json isn't a delivery-plan/1"),
                 "a plan lacking finish": (self.copy(fx, lambda plan: plan.pop("finish")), "plan.json lacks finish"),
                 "a unit without a subject": (self.copy(fx, lambda plan: plan["units"][0].pop("subject")),
                                              "plan.json's units aren't a list of objects with a subject"),
                 "units that aren't a list": (self.copy(fx, lambda plan: plan.__setitem__("units", {})),
                                              "plan.json's units aren't a list of objects with a subject"),
                 "approvals false": (self.copy(fx, lambda plan: plan.__setitem__("approvals", False)),
                                     "plan.json's approvals isn't a list")}
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", "--gates", "merge",
                            "--stories", "FX-2", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.verdict(fx, fx.tmp / "record")[:2], (True, "ok"))
        # The approval's one standing wait, changed to hold the release instead of the merge.
        released = self.copy(fx)
        entry = self.rehold(fx, released, "release")
        cases["a wait holding the release"] = (
            released, f"approval approval-1's wait (journal entry {entry['id']}) holds 'release', not 'merge'")
        for name, (folder, why) in cases.items():
            with self.subTest(name):
                current, row, detail = self.verdict(fx, folder)
                self.assertEqual((current, row), (False, "wrong"), detail)
                self.assertIn(why, detail)
        # The repair doctor names clears the wait holding the release and journals one holding the merge.
        released = self.rehold(fx, fx.tmp / "record", "release")
        code, out = fx.flow("lead-plan", "approval", "approval-1", "--state", "waiting", cwd=fx.main)
        self.assertEqual(code, 0, out)
        [wait], held = self.waits(fx)
        self.assertGreater(wait["id"], released["id"])
        self.assertEqual((wait["data"]["holds"], held), ("merge", ["FX-2"]))
        self.assertEqual(self.verdict(fx, fx.tmp / "record")[:2], (True, "ok"))

    def test_lead_init_journals_one_wait_for_each_waiting_merge_gating_approval(self) -> None:
        fx = self.gated({"id": "approval-3", "text": "The release", "state": "waiting", "gates": "merge",
                         "who": "the operator"},
                        {"id": "approval-4", "text": "Signed", "state": "done", "gates": "merge", "stories": ["FX-3"]})
        [wait], held = self.waits(fx)
        self.assertEqual(wait["data"], {"on": "the operator", "text": "The release", "holds": "merge",
                                        "approval": "approval-3"})
        self.assertTrue(held)
        self.assertEqual(self.verdict(fx, fx.tmp / "record")[:2], (True, "ok"))

    def test_doctor_names_a_hand_edited_approval_gating_a_story_the_delivery_lacks(self) -> None:
        fx = self.gated()
        path = fx.main / ".agents/deliveries/FX-1.json"
        d = json.loads(path.read_text())
        d["approvals"][0].update({"gates": "merge", "state": "done", "stories": ["FX-99"]})
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: an approval by hand")
        code, out = fx.flow("lead-brief", cwd=fx.main)
        self.assertEqual(code, 0, out)
        current, row, detail = self.verdict(fx, fx.tmp / "record")
        self.assertEqual((current, row), (False, "wrong"), detail)
        self.assertIn("approval approval-1 gates FX-99, which isn't a story of the delivery", detail)


if __name__ == "__main__":
    unittest.main()
