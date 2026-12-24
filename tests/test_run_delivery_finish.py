"""`lead-finish`: the lead marks a finish line the record can't prove met, with its evidence.

The cases run on the supervisor's fixture delivery, `lead-run --once` one pass at a time, with two finish lines: `deploy`,
whose `covers` names no criteria and no proofs, so only the lead marks it, and `merged`, which the record proves once
every story merges. The fixture is built once for the class and put back for each case. The last cases show that a
line the record can't prove waits for the lead, that a covered line is still marked once its stories merge, and that a
deferral a later round lists as fixed files no follow-up.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.test_run_delivery import Fixture, commit, installed_release, kept_fixture, nothing_was_hard, sh
from tests.test_run_delivery_supervisor import (hand_off, kinds, listed, loaded_run_delivery, passes, queue_run,
                                                record, state_tool, stop_supervisors, supervised)

EVIDENCE = "release v3.4.0 applied"
PROVES = "the record proves this line: the supervisor marks it when its criteria and proofs are done"


def status_line(out: str) -> str:
    """The supervisor's status line a lead command ends with."""
    return next(line for line in out.splitlines() if line.startswith("supervisor: "))


class LeadFinishTests(unittest.TestCase):
    """One pass at a time, with `lead-run --once`: what `lead-finish` writes, what it refuses, and the close it
    releases."""

    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        for name, value in vars(installed_release()).items():
            setattr(cls, name, value)

    def fixture(self) -> Fixture:
        return kept_fixture(self, self.build_fixture)

    def build_fixture(self) -> Fixture:
        fx = Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        self.addCleanup(stop_supervisors, fx.tmp)
        path = supervised(fx)
        d = json.loads(path.read_text())
        d["stories"]["FX-2"]["criteria"] = [{"id": "one-works", "text": "One works"}]
        d["stories"]["FX-3"]["criteria"] = [{"id": "two-works", "text": "Two works"}]
        d["finish"] = [{"id": "deploy", "text": "Release v3.4.0 is applied", "covers": {}},
                       {"id": "merged", "text": "Every story merged", "covers": {"criteria": [], "proofs": ["merged"]}}]
        path.write_text(json.dumps(d, indent=2))
        commit(fx.main, "FX-1: a line the lead checks, and one the record proves")
        sh("git", "push", "-q", "origin", "feature/FX-1", cwd=fx.main)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx

    def once(self, fx: Fixture) -> dict:
        code, out = fx.flow("lead-run", "--once", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return listed(self, passes(fx)[-1])

    def merged(self, fx: Fixture, key: str, lane: str) -> None:
        hand_off(fx, key, lane)
        code, out = fx.flow("lead-accept", key, cwd=fx.main)
        self.assertEqual(code, 0, out)
        queue_run(fx, key)
        self.assertTrue([e for e in kinds(fx, "candidate.merged") if e.get("subject") == key], record(fx)["journal"][-3:])

    def met(self, fx: Fixture) -> dict[str, bool]:
        return {line["id"]: line["met"] for line in record(fx)["state"]["finish"]}

    def test_lead_finish_marks_a_lead_held_line_with_its_evidence_and_the_status_line_drops_it(self) -> None:
        fx = self.fixture()
        self.assertIn("finish lines not met: deploy, merged", self.once(fx)["closeHeldBy"])
        code, out = fx.flow("lead-finish", "deploy", "--evidence", EVIDENCE, cwd=fx.main)
        self.assertEqual(code, 0, out)
        [entry] = kinds(fx, "finish.met")
        self.assertEqual((entry["subject"], entry["lane"], entry["data"]),
                         ("deploy", None, {"finish": "deploy", "evidence": EVIDENCE, "by": "lead"}))
        self.assertIn(f"finish line deploy met (journal entry {entry['id']}); views: rendered", out)
        self.assertEqual(self.met(fx), {"deploy": True, "merged": False})
        # With no pass in between, the status line reads the lines not met from the record.
        said = status_line(out)
        self.assertIn("The close waits on: not handed off: FX-2, FX-3; finish lines not met: merged", said)
        self.assertNotIn("deploy", said)
        # The next lead command's status line says the same, and so does the next pass.
        code, out = fx.flow("lead-decide", "--text", "Deploy checked", "--why", "the release is out", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("deploy", status_line(out))
        last = self.once(fx)
        self.assertIn("finish lines not met: merged", last["closeHeldBy"])
        self.assertEqual(len(kinds(fx, "finish.met")), 1)

    def test_the_evidence_is_read_from_a_file(self) -> None:
        fx = self.fixture()
        evidence = fx.tmp / "evidence.md"
        evidence.write_text("Applied in production.\nhttps://example.test/release/3.4.0\n")
        code, out = fx.flow("lead-finish", "deploy", "--evidence", f"@{evidence}", cwd=fx.main)
        self.assertEqual(code, 0, out)
        [entry] = kinds(fx, "finish.met")
        self.assertEqual(entry["data"]["evidence"], "Applied in production.\nhttps://example.test/release/3.4.0")

    def test_lead_decide_carries_a_deferred_finding_into_a_story_and_refuses_one_it_cant_journalling_nothing(self) -> None:
        fx = self.fixture()
        folder = fx.tmp / "evidence/FX-2"
        folder.mkdir(parents=True)
        result = {"lensId": "lens.a", "round": 1, "findings": [
            {"id": "a-r1-1", "severity": "P3", "summary": "later", "state": "deferred", "deferredIssue": "Follow a-r1-1"}]}
        (folder / "round-1.json").write_text(json.dumps({"round": 1, "entries": [
            {"lens": "lens.a", "state": "obtained", "result": result}]}))
        before = len(record(fx)["journal"])
        for argv, said in ((("--carries", "a-r1-9", "--into", "FX-3"), "FX-2's review holds no deferred finding a-r1-9"),
                           (("--carries", "a-r1-1", "--into", "OTHER-7"), "OTHER-7 is not a story of this delivery"),
                           (("--carries", "a-r1-1"), "--carries and --into go together")):
            with self.subTest(argv=argv):
                code, out = fx.flow("lead-decide", "--subject", "FX-2", "--text", "Carry it", "--why", "FX-3 takes it",
                                    *argv, cwd=fx.main)
                self.assertNotEqual(code, 0, out)
                self.assertIn(said, out)
                self.assertEqual(len(record(fx)["journal"]), before, "a refused carry journalled")
        code, out = fx.flow("lead-decide", "--subject", "FX-2", "--text", "Carry it", "--why", "FX-3 takes it",
                            "--carries", "a-r1-1", "--into", "FX-3", cwd=fx.main)
        self.assertEqual(code, 0, out)
        doc = record(fx)
        [carried] = [e for e in doc["journal"] if e["kind"] == "decision.recorded" and (e.get("data") or {}).get("carries")]
        self.assertEqual((carried["subject"], carried["data"]["carries"], carried["data"]["into"]), ("FX-2", "a-r1-1", "FX-3"))
        self.assertIn(f"recorded decision {carried['id']}: a-r1-1 is carried into FX-3", out)
        # What the close reads from that entry: nothing until FX-3 merges, then the carried finding.
        tool = loaded_run_delivery(self, "run_delivery_for_carry_cli")
        c = types.SimpleNamespace(stories={"FX-2": {}, "FX-3": {}})
        self.assertEqual(tool.carried_into_merged(c, doc), [])
        doc["state"]["queue"] = [{"subject": "FX-3", "stage": "merged"}]
        self.assertEqual(tool.carried_into_merged(c, doc), [{"story": "FX-2", "finding": "a-r1-1", "into": "FX-3"}])

    def test_each_refusal_journals_nothing_and_changes_nothing(self) -> None:
        fx = self.fixture()
        empty = fx.tmp / "empty.md"
        empty.write_text(" \n\n")
        refusals = [(("merged", "--evidence", EVIDENCE), f"finish line merged: {PROVES}"),
                    (("nowhere", "--evidence", EVIDENCE), "the record holds no finish line nowhere: its lines are "
                                                          "deploy, merged"),
                    (("deploy", "--evidence", "   "), "--evidence is required"),
                    (("deploy", "--evidence", f"@{empty}"), "--evidence is required"),
                    (("deploy", "--evidence", f"@{fx.tmp / 'missing.md'}"), "the file can't be read")]
        before = record(fx)
        for argv, words in refusals:
            with self.subTest(argv=argv):
                code, out = fx.flow("lead-finish", *argv, cwd=fx.main)
                self.assertEqual(code, 2, out)
                self.assertIn(words, out)
                self.assertEqual(record(fx), before)
        # A line already met is refused, and its one entry stands.
        code, out = fx.flow("lead-finish", "deploy", "--evidence", EVIDENCE, cwd=fx.main)
        self.assertEqual(code, 0, out)
        marked = record(fx)
        code, out = fx.flow("lead-finish", "deploy", "--evidence", "again", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("finish line deploy is already met", out)
        self.assertEqual(record(fx), marked)

    def test_a_lead_held_line_holds_the_close_until_lead_finish_and_a_covered_line_is_marked_on_its_merges(self) -> None:
        """An external line with empty coverage stays pending, and a covered line is still met. With every story
        merged and nothing else to hold the close, the line the record can't prove stays unmarked across passes and
        alone holds it, while the supervisor marks the covered line. lead-finish releases the close on the next pass,
        which journals no second entry."""
        fx = self.fixture()
        self.merged(fx, "FX-2", "lane-1")
        self.merged(fx, "FX-3", "lane-2")
        for lane in ("lane-1", "lane-2"):
            state_tool(fx, "focus", "--lane", lane, "--text", "done", "--state", "done")
        # The close waits on the compound-learning decision too: recorded once the work is done, so the line alone
        # holds it.
        nothing_was_hard(fx.tmp / "flow-log")
        code, out = fx.flow("lead-compound", "--not-required", "--why", "nothing new", cwd=fx.main)
        self.assertEqual(code, 0, out)
        for _ in range(3):
            last = self.once(fx)
            self.assertEqual(self.met(fx), {"deploy": False, "merged": True})
            # Every story merged, its lane done and its checkout cleaned up: the lead's line is all that holds.
            self.assertEqual(last["closeHeldBy"], ["finish lines not met: deploy"])
        self.assertEqual(kinds(fx, "delivery.closed"), [])
        [entry] = kinds(fx, "finish.met")
        self.assertEqual((entry["subject"], entry["data"]), ("merged", {"finish": "merged", "by": "supervisor"}))
        code, out = fx.flow("lead-finish", "deploy", "--evidence", EVIDENCE, cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("The close waits on", status_line(out))
        self.once(fx)
        self.assertEqual([(e["subject"], e["data"].get("by")) for e in kinds(fx, "finish.met")],
                         [("merged", "supervisor"), ("deploy", "lead")])
        self.assertEqual(len(kinds(fx, "delivery.closed")), 1, record(fx)["journal"][-5:])


class FixedDeferralTests(unittest.TestCase):
    """Only a final review deferral is retained: a deferral that a later round of its lens lists as fixed files no
    follow-up at close-out, while one still deferred files one."""

    def test_a_deferral_a_later_round_lists_as_fixed_files_no_follow_up(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_fixed_deferrals")
        tmp = Path(tempfile.mkdtemp(prefix="fixed-deferrals-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        folder = tmp / "evidence" / "S-1"
        folder.mkdir(parents=True)
        deferred = lambda ident: {"id": ident, "severity": "P3", "summary": "later", "state": "deferred",
                                  "deferredIssue": f"Follow {ident}"}
        rounds = [[deferred("a-r1-1"), deferred("a-r1-2")], []]
        for n, findings in enumerate(rounds, 1):
            resolved = {"resolvedFindings": [{"id": "a-r1-1", "state": "fixed", "resolution": "fixed"}]} if n > 1 else {}
            result = {"lensId": "lens.a", "round": n, "findings": findings, **resolved}
            (folder / f"round-{n}.json").write_text(json.dumps({"round": n, "entries": [
                {"lens": "lens.a", "state": "obtained", "result": result}]}))
        c = types.SimpleNamespace(stories={"S-1": {}}, lane_checkout=lambda key: tmp / "gone", work="work",
                                  no_deferrals=False)
        doc = {"state": {"queue": [{"subject": "S-1", "stage": "merged"}], "followups": []}, "journal": []}
        filed, patched = [], []

        def journal(*argv, **_):
            filed.append(json.loads(argv[argv.index("--data") + 1]))
            return types.SimpleNamespace(stdout=json.dumps({"entry": {"id": len(filed)}}))
        for name, value in (("evidence_dir", lambda key: tmp / "evidence" / key), ("state_tool", journal),
                            ("marked_decision", lambda c, **_: contextlib.nullcontext([])),
                            ("patch_from", lambda compute, what: patched.append(compute(doc))),
                            ("render_views", lambda c: "rendered"), ("load_state", lambda: doc),
                            ("tracker_conf", lambda c: {"mode": "hand"})):
            self.enterContext(mock.patch.object(tool, name, value))
        self.assertEqual([f["finding"] for f in tool.deferred_findings(c)], ["a-r1-2"])
        tool.followups_step(c, doc)
        self.assertEqual(filed, [{"finding": "a-r1-2", "followup": "S-1-a-r1-2", "title": "Follow a-r1-2"}])
        self.assertEqual([[item["id"] for item in body["followups"]] for body in patched], [["S-1-a-r1-2"]])


    def test_a_finding_carried_into_a_story_that_merged_is_not_filed_and_the_friction_note_lists_it(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_carried_findings")
        tmp = Path(tempfile.mkdtemp(prefix="carried-findings-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        folder = tmp / "evidence" / "S-1"
        folder.mkdir(parents=True)
        deferred = lambda ident: {"id": ident, "severity": "P3", "summary": "later", "state": "deferred",
                                  "deferredIssue": f"Follow {ident}"}
        result = {"lensId": "lens.a", "round": 1, "findings": [deferred("a-r1-1"), deferred("a-r1-2"), deferred("a-r1-3")]}
        (folder / "round-1.json").write_text(json.dumps({"round": 1, "entries": [
            {"lens": "lens.a", "state": "obtained", "result": result}]}))
        # S-2 merged; S-3 is still in the record, unmerged; S-4 was removed from the plan.
        c = types.SimpleNamespace(stories={"S-1": {}, "S-2": {}, "S-3": {}}, lane_checkout=lambda key: tmp / "gone",
                                  work="work", no_deferrals=False, delivery="D-1", flow_log=tmp / "flow-log",
                                  state=tmp / "record")
        carry = lambda n, finding, into: {"id": n, "kind": "decision.recorded", "subject": "S-1", "data": {
            "text": f"Carry {finding}", "why": "it belongs there", "carries": finding, "into": into}}
        doc = {"state": {"queue": [{"subject": "S-1", "stage": "merged"}, {"subject": "S-2", "stage": "merged"},
                                   {"subject": "S-3", "stage": "queued"}], "followups": []},
               "journal": [carry(1, "a-r1-1", "S-2"), carry(2, "a-r1-2", "S-3"), carry(3, "a-r1-3", "S-4")]}
        filed = []

        def journal(*argv, **_):
            filed.append(json.loads(argv[argv.index("--data") + 1]))
            return types.SimpleNamespace(stdout=json.dumps({"entry": {"id": len(filed)}}))
        for name, value in (("evidence_dir", lambda key: tmp / "evidence" / key), ("state_tool", journal),
                            ("marked_decision", lambda c, **_: contextlib.nullcontext([])),
                            ("patch_from", lambda compute, what: compute(doc)),
                            ("render_views", lambda c: "rendered"), ("load_state", lambda: doc),
                            ("tracker_conf", lambda c: {"mode": "hand"}),
                            ("friction_stub_path", lambda c: tmp / "flow-log" / "D-1.friction.md")):
            self.enterContext(mock.patch.object(tool, name, value))
        self.assertEqual(tool.carried_into_merged(c, doc), [{"story": "S-1", "finding": "a-r1-1", "into": "S-2"}])
        # The latest decision on a finding stands: carried on into a story still unmerged, it is filed again.
        later = {**doc, "journal": [*doc["journal"], carry(4, "a-r1-1", "S-3")]}
        self.assertEqual(tool.carried_into_merged(c, later), [])
        tool.followups_step(c, doc)
        # Carried into a story that merged: not filed. Into one still unmerged, or one removed: filed as before.
        self.assertEqual([f["finding"] for f in filed], ["a-r1-2", "a-r1-3"])
        note = tool.write_friction_stub(c, [], []).read_text()
        self.assertIn("## Carried, not filed\n\n- a-r1-1 of S-1, carried into S-2, which merged\n", note)
        # The section is generated: rewritten on the next pass, and never taken for what the lead wrote.
        self.assertIn("## Carried, not filed", tool.GENERATED)
        stub = tool.friction_stub_path(c)
        stub.write_text(note.replace("- (yours: what was hard, and why)", "- the forge was slow"))
        again = tool.write_friction_stub(c, [], []).read_text()
        self.assertEqual(again.count("## Carried, not filed"), 1)
        self.assertIn("- the forge was slow\n", again)

    def test_lead_decide_refuses_a_carry_its_story_does_not_hold_deferred_or_into_a_key_outside_the_delivery(self) -> None:
        tool = loaded_run_delivery(self, "run_delivery_for_carry_refusals")
        c = types.SimpleNamespace(stories={"S-1": {}, "S-2": {}})
        self.enterContext(mock.patch.object(tool, "deferred_findings", lambda c: [
            {"story": "S-1", "finding": "a-r1-1", "title": "Follow a-r1-1"}]))
        self.enterContext(mock.patch.object(tool, "shared_seat", lambda c: None))
        self.assertIsNone(tool.check_carry(c, "S-1", "a-r1-1", "S-2"))
        # On a shared record the deferrals come from the journal, as followups_step reads them: a lane another seat
        # holds deferred it there.
        with mock.patch.object(tool, "shared_seat", lambda c: ("seat",)), \
                mock.patch.object(tool, "load_state", lambda: {"journal": []}), \
                mock.patch.object(tool, "held_deferrals", lambda journal: [{"story": "S-2", "finding": "b-r1-1", "title": "x"}]):
            self.assertIsNone(tool.check_carry(c, "S-2", "b-r1-1", "S-1"))
            with self.assertRaisesRegex(tool.Stop, "S-1's review holds no deferred finding a-r1-1"):
                tool.check_carry(c, "S-1", "a-r1-1", "S-2")
        for subject, finding, into, said in (
                ("S-1", "a-r1-9", "S-2", "S-1's review holds no deferred finding a-r1-9"),
                ("S-2", "a-r1-1", "S-1", "S-2's review holds no deferred finding a-r1-1"),
                ("S-1", "a-r1-1", "OTHER-7", "OTHER-7 is not a story of this delivery"),
                (None, "a-r1-1", "S-2", "--carries needs --subject, the story whose review deferred it"),
                ("S-1", "a-r1-1", None, "--carries and --into go together"),
                ("S-1", None, "S-2", "--carries and --into go together")):
            with self.subTest(subject=subject, finding=finding, into=into):
                with self.assertRaisesRegex(tool.Stop, re.escape(said)):
                    tool.check_carry(c, subject, finding, into)


class LeadFinishReadsTests(unittest.TestCase):
    """What lead-finish and the status line read, with the record and the state tool stood in for: the retry after a
    stale write, the covers plan.json gives, and where the record's unmet lines go among the last pass's holds."""

    def setUp(self) -> None:
        self.tool = loaded_run_delivery(self, "run_delivery_for_lead_finish_reads")
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.version = 7
        self.finish = [{"id": "deploy", "text": "Deployed", "met": False}]
        self.calls: list[tuple] = []
        self.answers: list[tuple[int, dict]] = []
        self.c = types.SimpleNamespace(state=self.tmp, release=self.tmp, finish=[{"id": "deploy", "text": "Deployed", "covers": {}}],
                                       flow_log=self.tmp, delivery="FX-1")

        def state_tool(*argv, check=True):
            self.calls.append(argv)
            code, answer = self.answers.pop(0)
            return types.SimpleNamespace(returncode=code, stdout=json.dumps(answer), stderr="")
        self.owed = False
        for name, value in (("cfg", lambda: self.c), ("state_tool", state_tool), ("render_views", lambda c: "rendered"),
                            ("shown_record", lambda release, state: {"journal": []}),
                            ("decision_owed", lambda c, doc: self.owed),
                            ("load_state", lambda: {"state": {"version": self.version, "finish": self.finish},
                                                    "journal": []})):
            self.enterContext(mock.patch.object(self.tool, name, value))

    def test_one_check_for_two_criteria_and_a_unit_owing_none_never_turn_a_waiver_into_a_pass(self):
        unit = dict(subject="FX-2", proofs=["app"], criteria=[{"id": "first"}, {"id": "second"}])
        other = dict(subject="FX-3", proofs=[], criteria=[])
        proof = {"state": "waived", "head": "h", "reason": "Device unavailable"}
        plan = {"units": [unit, other], "evidence": {"FX-2": {"app": proof}},
                "proofKinds": [{"id": "app", "source": "producer"}],
                "finish": [{"id": "deploy", "covers": {"criteria": "all", "proofs": ["app"]}},
                           {"id": "units", "covers": {"criteria": [], "proofs": ["app"]}}]}
        doc = {"state": {"queue": [{"subject": "FX-2", "head": "h"}]}}
        (self.tmp / self.tool.PLAN_FILE).write_text(json.dumps(plan))
        self.assertEqual(self.tool.finished_lines(self.c, plan, doc), [])
        with self.assertRaisesRegex(self.tool.Stop, "the supervisor marks it"):
            self.finish_line()
        self.assertEqual(self.calls, [])
        proof.update(state="done", head="old")
        self.assertEqual(self.tool.finished_lines(self.c, plan, doc), [])
        proof.update(head="h")
        self.assertEqual(self.tool.finished_lines(self.c, plan, doc), ["deploy", "units"])

    def finish_line(self, line: str = "deploy") -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.tool.lead_finish(types.SimpleNamespace(line=line, evidence=EVIDENCE))
        return out.getvalue()

    def test_a_stale_write_is_read_again_and_retried_once_journalling_one_entry(self) -> None:
        stale = (1, {"ok": False, "code": "version_stale", "error": "patch is pinned to version 7; state is at 8"})

        def moved(*argv, check=True):
            self.version = 8  # another writer moved the record between the read and the write
            return original(*argv, check=check)
        original = self.tool.state_tool
        self.enterContext(mock.patch.object(self.tool, "state_tool", moved))
        self.answers = [stale, (0, {"ok": True, "entry": {"id": 12}})]
        self.assertIn("finish line deploy met (journal entry 12); views: rendered", self.finish_line())
        self.assertEqual(len(self.calls), 2, self.calls)
        self.assertEqual([argv[argv.index("--version") + 1] for argv in self.calls], ["7", "8"])
        self.assertTrue(all(argv[:2] == ("journal", "--kind") and argv[2] == "finish.met" for argv in self.calls))
        # Any other refusal is the state tool's, said, and not retried.
        self.calls.clear()
        self.answers = [(1, {"ok": False, "code": "field_not_owned", "error": "not the lead's"})]
        with self.assertRaises(self.tool.Stop) as refused:
            self.finish_line()
        self.assertIn("the state tool refused finish line deploy: not the lead's", str(refused.exception))
        self.assertEqual(len(self.calls), 1)

    def test_the_covers_plan_json_gives_decide_whose_line_it_is(self) -> None:
        plan = self.tmp / self.tool.PLAN_FILE
        # The delivery file calls deploy the lead's, but plan.json, as the supervisor reads it, has it proved.
        plan.write_text(json.dumps({"finish": [{"id": "deploy", "covers": {"criteria": [], "proofs": ["merged"]}}]}))
        with self.assertRaises(self.tool.Stop) as refused:
            self.finish_line()
        self.assertIn(PROVES, str(refused.exception))
        self.assertEqual(self.calls, [])
        # And the other way about: the delivery file has it proved, plan.json calls it the lead's.
        self.c.finish = [{"id": "deploy", "text": "Deployed", "covers": {"criteria": [], "proofs": ["merged"]}}]
        plan.write_text(json.dumps({"finish": [{"id": "deploy", "covers": {"criteria": [], "proofs": []}}]}))
        self.answers = [(0, {"ok": True, "entry": {"id": 3}})]
        self.assertIn("finish line deploy met", self.finish_line())

    def test_the_records_unmet_lines_go_where_close_holds_puts_them(self) -> None:
        log = self.tmp / "FX-1.supervisor.jsonl"
        state = self.tmp / "state.json"
        state.write_text(json.dumps({"finish": [{"id": "deploy", "met": False}, {"id": "docs", "met": True}]}))
        cases = [
            # The last pass named no lines: they go after what is not handed off or not merged, before the rest.
            (["not handed off: FX-2", "not merged: FX-3", "lanes not idle or done: lane-1"],
             "not handed off: FX-2; not merged: FX-3; finish lines not met: deploy; lanes not idle or done: lane-1"),
            (["a Needs you item"], "finish lines not met: deploy; a Needs you item"),
            # The pass named lines since marked or unmarked: the record's stand in their place.
            (["not merged: FX-3", "finish lines not met: docs", "a Needs you item"],
             "not merged: FX-3; finish lines not met: deploy; a Needs you item"),
        ]
        for held, said in cases:
            with self.subTest(held=held):
                log.write_text(json.dumps({"pass": 1, "closeHeldBy": held}) + "\n")
                self.assertEqual(self.tool.waits_on(self.c), f". The close waits on: {said}")
        # The compound-learning decision is read from the record too: owed, it stands after the close condition's
        # parts, where close_holds puts it; recorded since the pass, it goes.
        self.owed = True
        log.write_text(json.dumps({"pass": 1, "closeHeldBy": ["not merged: FX-3", "a Needs you item"]}) + "\n")
        self.assertEqual(self.tool.waits_on(self.c), ". The close waits on: not merged: FX-3; finish lines not met: "
                         "deploy; the compound-learning decision; a Needs you item")
        self.owed = False
        log.write_text(json.dumps({"pass": 1, "closeHeldBy": ["the compound-learning decision"]}) + "\n")
        self.assertEqual(self.tool.waits_on(self.c), ". The close waits on: finish lines not met: deploy")
        # Every line met, the part goes, and so does the whole when nothing else held.
        state.write_text(json.dumps({"finish": [{"id": "deploy", "met": True}]}))
        log.write_text(json.dumps({"pass": 1, "closeHeldBy": ["finish lines not met: deploy"]}) + "\n")
        self.assertEqual(self.tool.waits_on(self.c), "")
        log.unlink()
        self.assertEqual(self.tool.waits_on(self.c), "", "a status line before the first pass named a hold")


if __name__ == "__main__":
    unittest.main()
