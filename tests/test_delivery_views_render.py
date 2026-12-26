from __future__ import annotations

import datetime
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from tests.quiet_git import quieten
from tests.delivery_views_fixtures import (
    FIX, LISTED, RUN_ID, VIEW, Repository, Runs, block, config, document_naming, reading, readings, reference,
    render, report, report_view, table, views_common,
)


ROOT = Path(__file__).resolve().parents[1]
FAR = 10_000


def summarize(view, listed=LISTED, read=None, specs=("review-round-report/1",)):
    summary = render.summarize_run_view(view, listed)
    return summary if read is None else render.with_round_reports(summary, view, read, list(specs))


class OutcomeWordsTests(unittest.TestCase):
    def test_every_approving_or_change_asking_outcome_reads_in_two_words_and_anything_else_is_kept(self) -> None:
        self.assertEqual(
            [render.outcome_word(value) for value in ["approve", "approved", "Aligned", "changes", "changes-requested",
                                                      "changes_requested", "request changes", "blocked", "", 7]],
            ["approve", "approve", "approve", "changes", "changes", "changes", "changes", "blocked", None, None])


# Items whose holder is missing, null or empty: each is the lead's. The supervisor's copy of needs_summary, in
# tests/test_run_delivery_supervisor.py, says the same sentence of the same items.
NO_HOLDER = [{"holding": True, "who": None}, {"holding": False, "who": ""}, {"holding": False}, {"holding": False, "who": "lead"}]
NO_HOLDER_SAID = "4 things need the lead, and 1 of them is holding up the finish."


class NeedsSummaryTests(unittest.TestCase):
    def test_an_item_with_no_holder_is_the_leads(self) -> None:
        self.assertEqual(render.needs_summary(NO_HOLDER), NO_HOLDER_SAID)


class RunViewSummaryTests(unittest.TestCase):
    def test_reads_rounds_verdicts_findings_waits_work_and_latest_activity_with_the_inventory_timing(self) -> None:
        self.assertEqual(render.summarize_run_view(VIEW, LISTED), {
            "runId": "run-7", "ticket": None, "open": True, "status": "incomplete", "startedAt": None,
            "lastAt": "2026-10-22T05:05:00Z", "durationSeconds": 3000, "rounds": 2, "findings": None,
            "roundDetail": [
                {"round": 1, "at": "2026-10-22T04:40:00Z", "outcome": "changes", "findings": {"P0": 0, "P1": 1, "P2": 2, "P3": 0},
                 "verdicts": {"lens.outcome-correctness": "approve", "lens.adversarial-testing": "changes"}},
                {"round": 2, "at": "2026-10-22T04:58:00Z", "outcome": "approve", "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 1},
                 "verdicts": {"lens.outcome-correctness": "approve", "lens.adversarial-testing": "approve"}},
            ],
            "waits": [{"label": "Lead input", "detail": "Waiting on: lead · Reason: Needs the payment sandbox key · Since: 2026-10-22T04:50:00Z"}],
            "work": [{"label": "verify", "detail": "State: running · Next step: Wait for the gate"}],
            "activity": {"label": "verify · running", "at": "2026-10-22T05:05:00Z"},
        })

    def test_takes_the_latest_activity_from_running_work_as_well_as_finished_attempts(self) -> None:
        def at(phase, state, when):
            return {"label": phase, "fields": [{"label": "Phase", "value": phase}, {"label": "State", "value": state},
                                               {"label": "Last observed", "value": when}]}
        view = {"spec": "run-view/1", "sections": [
            {"id": "work", "items": [at("gate", "running", "2026-10-22T06:00:00Z")]},
            {"id": "activity-history", "items": [at("prepare", "completed", "2026-10-22T05:00:00Z")]},
        ]}
        summary = render.summarize_run_view(view, {"runId": "run-w"})
        self.assertEqual(summary["activity"], {"label": "gate · running", "at": "2026-10-22T06:00:00Z"})
        self.assertEqual(summary["lastAt"], "2026-10-22T06:00:00Z")

    def test_a_declared_round_not_yet_closed_has_no_outcome(self) -> None:
        view = {"spec": "run-view/1", "sections": [{"id": "reviews", "items": [
            {"label": "Declared review round", "fields": [{"label": "Round", "value": "3"}]},
            {"label": "lens.a", "fields": [{"label": "Round", "value": "3"}, {"label": "Verdict", "value": "approved"}]},
        ]}]}
        self.assertEqual(render.summarize_run_view(view, {"runId": "run-9"})["roundDetail"],
                         [{"round": 3, "at": None, "outcome": None, "findings": None, "verdicts": {"lens.a": "approve"}}])

    def test_the_summary_stays_bounded_however_busy_the_run_is(self) -> None:
        view = {"spec": "run-view/1", "sections": [
            {"id": "waiting", "items": [{"label": f"wait {index}", "fields": [{"label": "Reason", "value": "x" * 5000}]} for index in range(40)]},
            {"id": "work", "items": [{"label": f"work {index}", "fields": []} for index in range(40)]},
            {"id": "evidence", "items": [{"label": "review.round.closed", "fields": [
                {"label": "Reported at", "value": "2026-10-22T04:40:00Z"},
                {"label": "Observation", "value": json.dumps({"round": index + 1, "outcome": "approved",
                                                              "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 0}})}]}
                for index in range(500)]},
        ]}
        summary = render.summarize_run_view(view, {"runId": "run-busy"})
        self.assertEqual(len(summary["roundDetail"]), 12)
        self.assertEqual(summary["roundDetail"][11]["round"], 500)
        self.assertEqual(summary["rounds"], 500)
        self.assertEqual((len(summary["waits"]), len(summary["work"])), (5, 5))
        self.assertLessEqual(len(summary["waits"][0]["detail"]), 400)
        self.assertLess(len(json.dumps(summary)), 8000)

    def test_anything_that_is_not_a_run_view_has_no_summary(self) -> None:
        self.assertIsNone(render.summarize_run_view({"spec": "delivery-run-export/2"}, {"runId": "run-1"}))
        self.assertIsNone(render.summarize_run_view(None, {"runId": "run-1"}))


class RoundReportTests(unittest.TestCase):
    def rounds(self, view, read=None, specs=("review-round-report/1",)):
        return summarize(view, {**LISTED, "runId": RUN_ID}, readings() if read is None else read, specs)["roundDetail"]

    def test_attaches_each_rounds_findings_with_their_latest_observed_state_and_the_findings_it_settled(self) -> None:
        first, second = self.rounds(report_view())
        self.assertEqual(first["raised"], [
            {"id": "r1-f1", "lens": "lens.adversarial-testing", "severity": "P1", "summary": "A retry after a timeout charges twice", "state": "resolved", "filed": "open", "deferredIssue": None},
            {"id": "r1-f2", "lens": "lens.outcome-correctness", "severity": "P2", "summary": "The receipt keeps the first attempt's total", "state": "resolved", "filed": "open", "deferredIssue": None},
            {"id": "r1-f3", "lens": "lens.adversarial-testing", "severity": "P2", "summary": "No test covers a dropped second attempt", "state": "unresolved", "filed": "open", "deferredIssue": None},
        ])
        self.assertEqual(first["settled"], [])
        self.assertEqual([[note["id"], note["state"]] for note in second["raised"]], [["r2-f1", "unresolved"]])
        self.assertEqual(second["settled"], [
            {"id": "r1-f1", "state": "fixed", "fixCommit": FIX, "deferredIssue": None},
            {"id": "r1-f2", "state": "dropped", "fixCommit": None, "deferredIssue": None},
        ])
        self.assertNotIn("detailsUnavailable", first)

    def test_the_latest_observation_wins_whichever_way_it_moved(self) -> None:
        view = report_view()
        history = next(section for section in view["sections"] if section["id"] == "finding-history")
        history["items"].append({"id": "r1-f1", "label": "r1-f1", "fields": [{"label": "State", "value": "unresolved"}]})
        self.assertEqual(next(note for note in self.rounds(view)[0]["raised"] if note["id"] == "r1-f1")["state"], "unresolved")
        # A finding the run observed no state for keeps the report's own, in the run's words.
        history["items"].clear()
        self.assertEqual([note["state"] for note in self.rounds(view)[0]["raised"]], ["unresolved"] * 3)

    def test_a_round_with_no_report_reference_is_left_as_it_was(self) -> None:
        view = report_view([reference(2, "artifact-round-2")])
        first, second = self.rounds(view)
        self.assertEqual(first, render.summarize_run_view(view, {**LISTED, "runId": RUN_ID})["roundDetail"][0])
        self.assertEqual(len(second["raised"]), 1)

    def test_details_are_unavailable_when_no_reference_reads_as_the_rounds_report(self) -> None:
        cases = [
            ("an unavailable reference", report_view([reference(1, None), reference(2, "artifact-round-2")]), readings()),
            ("a missing attachment", report_view(), readings(**{"artifact-round-1": None})),
            ("a digest failure", report_view(), readings(**{"artifact-round-1": reading(report(1), digest="0" * 64)})),
            ("another run's report", report_view(), readings(**{"artifact-round-1": reading(report(1, runId="run-8"))})),
            ("another round's report", report_view(), readings(**{"artifact-round-1": reading(report(2))})),
            ("another round id", report_view(), readings(**{"artifact-round-1": reading(report(1, roundId="round-9"))})),
            ("another candidate", report_view(), readings(**{"artifact-round-1": reading(report(1, candidateTreeSha="9" * 40))})),
            ("an unlisted spec", report_view(), readings(**{"artifact-round-1": reading(report(1, spec="other-report/1"))})),
            ("a boolean round", report_view(), readings(**{"artifact-round-1": reading(report(1, round=True), round=True)})),
            ("something not a report", report_view(), readings(**{"artifact-round-1": reading("{not json")})),
        ]
        for name, view, read in cases:
            with self.subTest(name):
                first, second = self.rounds(view, read)
                self.assertEqual((first.get("detailsUnavailable"), first.get("raised")), (True, None))
                self.assertEqual(first["findings"], {"P0": 0, "P1": 1, "P2": 2, "P3": 0})
                self.assertEqual(len(second["raised"]), 1)

    def test_any_successful_capture_wins_whatever_the_order(self) -> None:
        read = readings(**{"artifact-bad": None})
        for references in ([reference(1, "artifact-bad"), reference(1, "artifact-round-1")],
                           [reference(1, "artifact-round-1"), reference(1, "artifact-bad")],
                           [reference(1, None), reference(1, "artifact-round-1")]):
            self.assertEqual(len(self.rounds(report_view(references), read)[0]["raised"]), 3)

    def test_both_report_specs_are_read_in_preference_order(self) -> None:
        older = report(1, spec="older-report/1", raised=[])
        read = readings(**{"artifact-old": reading(older, "artifact-old")})
        view = report_view([reference(1, "artifact-old"), reference(1, "artifact-round-1")])
        # The configured order decides, not the order of the references.
        self.assertEqual(len(self.rounds(view, read, ("review-round-report/1", "older-report/1"))[0]["raised"]), 3)
        self.assertEqual(self.rounds(view, read, ("older-report/1", "review-round-report/1"))[0]["raised"], [])
        # Either spec alone is read.
        self.assertEqual(self.rounds(report_view([reference(1, "artifact-old")]), read, ("older-report/1",))[0]["raised"], [])

    def test_hostile_report_text_stays_plain_and_a_fix_commit_must_be_a_commit_id(self) -> None:
        hostile = report(2, raised=[{"id": "r2-f1", "lens": "lens.outcome-correctness", "severity": "P3",
                                     "summary": "a\u0000b\u001bc\u007fd\n" + "x" * 300, "state": "open",
                                     "deferredIssue": "javascript:x\u0000"}],
                         resolved=[{"id": "r1-f1", "state": "fixed", "fixCommit": "javascript:alert(1)", "deferredIssue": None},
                                   {"id": "r1-f2", "state": "fixed", "fixCommit": FIX.upper(), "deferredIssue": None}])
        second = self.rounds(report_view(), readings(**{"artifact-round-2": reading(hostile)}))[1]
        self.assertRegex(second["raised"][0]["summary"], r"^a b c d x+$")
        self.assertEqual(len(second["raised"][0]["summary"]), 280)
        # A deferred issue is free text the page shows as text; one with a control character is dropped.
        self.assertIsNone(second["raised"][0]["deferredIssue"])
        self.assertEqual([entry["fixCommit"] for entry in second["settled"]], [None, None])

    def test_a_fix_commit_with_a_trailing_newline_is_not_a_commit_id(self) -> None:
        resolved = [{"id": "r1-f1", "state": "fixed", "fixCommit": "a" * 40 + "\n", "deferredIssue": None}]
        second = self.rounds(report_view(), readings(**{"artifact-round-2": reading(report(2, resolved=resolved))}))[1]
        self.assertIsNone(second["settled"][0]["fixCommit"])


def briefed(briefs: dict, extra: dict | None = None, view_references: list | None = None):
    """A round 1 report carrying briefs, its readings and its view."""
    body = report(1, briefs=briefs)
    read = readings(**{"artifact-round-1": reading(body), **(extra or {})})
    references = [reference(1, "artifact-round-1"), reference(2, "artifact-round-2"), *(view_references or [])]
    return report_view(references), read


def brief_reference(artifact: str, available: bool = True) -> dict:
    return reference(1, artifact if available else None, item_id=f"brief-round-1-round-1-{artifact}")


class BriefTests(unittest.TestCase):
    def round_one(self, briefs, extra=None, view_references=None):
        view, read = briefed(briefs, extra, view_references)
        return summarize(view, read=read)["roundDetail"][0]

    def test_each_lens_brief_and_result_become_their_text_or_null_when_not_recorded(self) -> None:
        first = self.round_one({"lens.outcome-correctness": {"brief": "b-1", "result": None}},
                               {"b-1": reading("Check the retry.", "b-1")}, [brief_reference("b-1")])
        self.assertEqual(first["briefs"], {"lens.outcome-correctness": {"brief": {"text": "Check the retry.", "shortened": False},
                                                                        "result": None}})

    def test_a_report_without_briefs_records_none(self) -> None:
        self.assertNotIn("briefs", summarize(report_view(), read=readings())["roundDetail"][0])

    def test_an_unreadable_or_unreferenced_text_is_unavailable(self) -> None:
        cases = {
            "a failed read": ({"b-1": None}, [brief_reference("b-1")]),
            "a digest failure": ({"b-1": reading("x", "b-1", digest="0" * 64)}, [brief_reference("b-1")]),
            "an unavailable reference": ({"b-1": reading("x", "b-1")}, [brief_reference("b-1", available=False)]),
            "no reference": ({"b-1": reading("x", "b-1")}, []),
        }
        for name, (extra, references) in cases.items():
            with self.subTest(name):
                first = self.round_one({"lens.a": {"brief": "b-1", "result": None}}, extra, references)
                self.assertEqual(first["briefs"]["lens.a"]["brief"], {"unavailable": True})

    def test_a_text_over_64_kib_is_shortened_at_a_character_boundary(self) -> None:
        # A three-byte character straddles the limit: it is left out whole, never split.
        data = b"a" * (64 * 1024 - 1) + "€".encode("utf-8") + b"tail"
        shown = render._brief_text(data)
        self.assertTrue(shown["shortened"])
        self.assertEqual(shown["text"], "a" * (64 * 1024 - 1))
        self.assertEqual(render._brief_text("€".encode("utf-8") * 10), {"text": "€" * 10, "shortened": False})

    def test_continuation_bytes_at_the_limit_are_never_walked_back_over_the_whole_text(self) -> None:
        shown = render._brief_text(b"\x80" * 70000)
        self.assertTrue(shown["shortened"])
        self.assertGreaterEqual(len(shown["text"]), 64 * 1024 - 3)
        self.assertEqual(set(shown["text"]), {"\ufffd"})

    def test_a_binary_text_renders_with_replacement_characters(self) -> None:
        shown = render._brief_text(bytes(range(256)) * 400)
        self.assertTrue(shown["shortened"])
        self.assertIn("�", shown["text"])
        json.dumps(shown)

    def test_brief_and_result_references_are_never_read_as_round_reports(self) -> None:
        view = report_view([reference(1, "artifact-round-1"), brief_reference("artifact-round-2")])
        self.assertEqual(render.report_references(view), {1: ["artifact-round-1"]})

    def test_the_page_budget_keeps_run_summaries_and_drops_the_oldest_rounds_texts_first(self) -> None:
        text = {"text": "t" * 1000, "shortened": False}
        def run(run_id):
            return {"runId": run_id, "roundDetail": [
                {"round": number, "briefs": {"lens.a": {"brief": dict(text), "result": dict(text)}}} for number in (1, 2)]}
        runs = {"run-a": run("run-a"), "run-b": run("run-b")}
        bare = {run_id: {"runId": run_id, "roundDetail": [
            {"round": number, "briefs": {"lens.a": {"brief": {"unavailable": True}, "result": {"unavailable": True}}}}
            for number in (1, 2)]} for run_id in runs}
        base = len(render.embed(bare).encode("utf-8"))
        kept = render.within_budget(runs, ["run-a", "run-b"], budget=base + 2 * 1050)
        def shown(run_id, index):
            return [part for part in ("brief", "result")
                    if "text" in kept[run_id]["roundDetail"][index]["briefs"]["lens.a"][part]]
        # The newest stop's newest round keeps its texts; everything older is unavailable.
        self.assertEqual(shown("run-b", 1), ["brief", "result"])
        self.assertEqual([shown("run-b", 0), shown("run-a", 1), shown("run-a", 0)], [[], [], []])
        self.assertEqual(kept["run-a"]["roundDetail"][0]["briefs"]["lens.a"]["brief"], {"unavailable": True})
        self.assertNotIn("unavailable", kept["run-a"])

    def test_a_malformed_cached_brief_is_skipped_not_a_failure(self) -> None:
        runs = {"r1": {"runId": "r1", "roundDetail": [{"round": 1, "briefs": {"lens.a": "oops", "lens.b": {"brief": 5}}}]}}
        self.assertEqual(render.within_budget(runs, ["r1"]), runs)

    def test_run_data_over_the_budget_leaves_the_oldest_stops_runs_unavailable(self) -> None:
        def run(run_id):
            return {"runId": run_id, "roundDetail": [], "work": [{"label": "x" * 1_500_000, "detail": ""}]}
        named = ["run-old", "run-mid", "run-new"]
        kept = render.within_budget({run_id: run(run_id) for run_id in named}, named)
        self.assertEqual(kept["run-old"], {"runId": "run-old", "unavailable": True})
        self.assertNotIn("unavailable", kept["run-new"])
        self.assertLessEqual(len(render.embed(kept).encode("utf-8")), render.PAGE_BUDGET_BYTES)


class CollectRunsTests(unittest.TestCase):
    # Its deadline cases time real reads, which a runner with every core busy can make miss.
    run_serially = True

    LISTED = [{"runId": "run-7", "status": "incomplete", "open": True, "durationSeconds": 3000, "bytes": 4000},
              {"runId": "run-8", "status": "complete", "open": False, "durationSeconds": 900, "bytes": 1200}]

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.runs = Runs(self.root)
        self.cache = self.root / "state" / ".cache" / "delivery-views" / "runs.json"

    def tearDown(self) -> None:
        self.folder.cleanup()

    def collect(self, document, deadline=FAR, **overrides):
        return render.collect_runs(document, config(self.runs, **overrides), self.root, self.cache, time.monotonic() + deadline)

    def test_summarizes_each_stops_run_through_the_runs_view_joined_on_run_id(self) -> None:
        self.runs.answer(table(self.LISTED, {"run-7": VIEW, "run-8": VIEW}))
        runs = self.collect(document_naming(["run-7", None], ["run-8"]))
        calls = self.runs.calls()
        self.assertEqual(calls[0], "runs list --json")
        self.assertCountEqual(calls[1:], ["runs view run-7 --json", "runs view run-8 --json"])
        self.assertEqual(runs, {"run-7": render.summarize_run_view(VIEW, self.LISTED[0]),
                                "run-8": render.summarize_run_view(VIEW, self.LISTED[1])})

    def test_an_unchanged_run_is_not_read_again_and_a_moved_one_is(self) -> None:
        document = document_naming(["run-7", "run-8"])
        self.runs.answer(table(self.LISTED, {"run-7": VIEW, "run-8": VIEW}))
        fresh = self.collect(document)
        later = [{**self.LISTED[0], "durationSeconds": 3100, "open": False, "status": "complete"}, self.LISTED[1]]
        self.runs.answer(table(later, {}))
        self.assertEqual(self.collect(document), {
            **fresh, "run-7": {**fresh["run-7"], "durationSeconds": 3100, "open": False, "status": "complete"}})
        self.assertEqual(self.runs.calls(), ["runs list --json"])
        self.runs.answer(table([{**self.LISTED[0], "bytes": 4800, "durationSeconds": 3600}, self.LISTED[1]], {"run-7": VIEW}))
        self.assertEqual(self.collect(document)["run-7"]["durationSeconds"], 3600)
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs view run-7 --json"])

    def test_an_unknown_or_unreadable_run_is_unavailable_and_asked_for_again(self) -> None:
        self.runs.answer(table([*self.LISTED, {"runId": "run-bad", "bytes": 1}, {"runId": "run-garbled", "bytes": 1}],
                               {"run-7": VIEW, "run-garbled": "{not json"}))
        runs = self.collect(document_naming(["run-7", "run-gone", "run-bad", "run-garbled"]))
        for run_id in ("run-gone", "run-bad", "run-garbled"):
            self.assertEqual(runs[run_id], {"runId": run_id, "unavailable": True})
        self.assertNotIn("runs view run-gone --json", self.runs.calls())
        self.runs.answer(table([*self.LISTED, {"runId": "run-bad", "bytes": 1}], {"run-bad": VIEW}))
        self.assertNotIn("unavailable", self.collect(document_naming(["run-bad"]))["run-bad"])
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs view run-bad --json"])

    def test_every_run_is_unavailable_when_the_inventory_cannot_be_read(self) -> None:
        self.runs.answer(table(None, {"run-7": VIEW}))
        self.assertEqual(self.collect(document_naming(["run-7"])), {"run-7": {"runId": "run-7", "unavailable": True}})
        self.assertEqual(self.runs.calls(), ["runs list --json"])

    def test_nothing_is_asked_when_no_stop_names_a_run(self) -> None:
        self.runs.answer(table(self.LISTED, {}))
        self.assertEqual(self.collect(document_naming([None, None])), {})
        self.assertEqual(self.collect({"state": {"queue": "x"}}), {})
        self.assertEqual(self.runs.calls(), [])

    def test_no_runs_configured_runs_no_command(self) -> None:
        self.runs.answer(table(self.LISTED, {"run-7": VIEW}))
        self.assertEqual(render.collect_runs(document_naming(["run-7"]), config(), self.root, self.cache, time.monotonic() + FAR), {})
        self.assertEqual(self.runs.calls(), [])

    def test_a_cache_of_another_spec_is_rebuilt(self) -> None:
        self.cache.parent.mkdir(parents=True)
        self.cache.write_text(json.dumps({"spec": "delivery-views-runs/0", "runs": {
            "run-7": {"bytes": 4000, "summary": render.summarize_run_view(VIEW, self.LISTED[0])}}}))
        self.runs.answer(table(self.LISTED, {"run-7": VIEW}))
        self.collect(document_naming(["run-7"]))
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs view run-7 --json"])
        self.assertEqual(json.loads(self.cache.read_text())["spec"], "delivery-views-runs/2")

    def test_a_cache_read_with_other_report_specs_is_read_again(self) -> None:
        older = report(1, spec="older-report/1")
        answers = table(self.LISTED, {"run-7": report_view()}, readings(**{"artifact-round-1": reading(older)}))
        self.runs.answer(answers)
        before = self.collect(document_naming(["run-7"]))["run-7"]["roundDetail"][0]
        self.assertTrue(before.get("detailsUnavailable"))
        self.assertIn("run-7", json.loads(self.cache.read_text())["runs"])
        self.runs.answer(answers)
        after = self.collect(document_naming(["run-7"]), findings={"reportSpecs": ["review-round-report/1", "older-report/1"]})
        self.assertEqual(self.runs.calls()[:2], ["runs list --json", "runs view run-7 --json"])
        self.assertEqual(len(after["run-7"]["roundDetail"][0]["raised"]), 3)

    def test_a_deeply_nested_cache_is_rebuilt(self) -> None:
        self.cache.parent.mkdir(parents=True)
        self.cache.write_text("[" * 200000)
        self.runs.answer(table(self.LISTED, {"run-7": VIEW}))
        self.assertNotIn("unavailable", self.collect(document_naming(["run-7"]))["run-7"])

    def test_a_corrupt_cache_is_rebuilt_keeping_only_the_runs_the_record_names(self) -> None:
        self.cache.parent.mkdir(parents=True)
        self.cache.write_text("{broken")
        self.runs.answer(table(self.LISTED, {"run-7": VIEW, "run-8": VIEW}))
        self.collect(document_naming(["run-7", "run-8"]))
        self.collect(document_naming(["run-7"]))
        self.assertEqual(list(json.loads(self.cache.read_text())["runs"]), ["run-7"])

    def test_an_unwritable_cache_only_costs_a_read(self) -> None:
        self.cache.parent.parent.mkdir(parents=True)
        # The cache's directory is a file, so nothing can be written there.
        self.cache.parent.write_text("not a directory")
        self.runs.answer(table(self.LISTED, {"run-7": VIEW}))
        first = self.collect(document_naming(["run-7"]))
        second = self.collect(document_naming(["run-7"]))
        self.assertEqual(first, second)
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs view run-7 --json"] * 2)

    def test_each_round_report_is_read_once_and_none_again_while_the_run_is_unchanged(self) -> None:
        view = report_view()
        self.runs.answer(table(self.LISTED, {"run-7": view}, readings()))
        runs = self.collect(document_naming(["run-7"]))
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs view run-7 --json",
                                             "runs artifact run-7 artifact-round-1 --json", "runs artifact run-7 artifact-round-2 --json"])
        self.assertEqual(runs["run-7"], summarize(view, self.LISTED[0], readings()))
        self.runs.answer(table(self.LISTED, {}))
        self.assertEqual(self.collect(document_naming(["run-7"])), runs)
        self.assertEqual(self.runs.calls(), ["runs list --json"])

    def test_a_run_whose_reports_cannot_be_read_keeps_those_rounds_with_details_unavailable(self) -> None:
        self.runs.answer(table(self.LISTED, {"run-7": report_view()}, {"artifact-round-2": readings()["artifact-round-2"]}))
        detail = self.collect(document_naming(["run-7"]))["run-7"]["roundDetail"]
        self.assertEqual([[entry["round"], entry.get("detailsUnavailable", False), len(entry["raised"]) if "raised" in entry else None]
                          for entry in detail], [[1, True, None], [2, False, 1]])

    def test_briefs_and_results_are_read_after_their_report(self) -> None:
        view, read = briefed({"lens.a": {"brief": "b-1", "result": "r-1"}}, {"b-1": reading("brief", "b-1"), "r-1": reading("result", "r-1")},
                             [brief_reference("b-1"), brief_reference("r-1")])
        self.runs.answer(table(self.LISTED, {"run-7": view}, read))
        first = self.collect(document_naming(["run-7"]))["run-7"]["roundDetail"][0]
        self.assertEqual(self.runs.calls()[-2:], ["runs artifact run-7 b-1 --json", "runs artifact run-7 r-1 --json"])
        self.assertEqual(first["briefs"]["lens.a"]["result"], {"text": "result", "shortened": False})

    def test_a_hung_oversize_failing_or_garbled_run_is_unavailable_and_the_rest_render(self) -> None:
        listed = [{"runId": name, "bytes": 1} for name in ("run-hang", "run-big", "run-exit", "run-text", "run-ok")]
        self.runs.answer({**table(listed, {"run-ok": VIEW, "run-text": "not json", "run-exit": {"exit": 3},
                                           "run-big": {"bytes": 17 * 1024 * 1024}, "run-hang": {"sleep": 30, "then": VIEW}})})
        started = time.monotonic()
        runs = self.collect(document_naming([entry["runId"] for entry in listed]), timeout=1)
        self.assertLess(time.monotonic() - started, 15)
        for name in ("run-hang", "run-big", "run-exit", "run-text"):
            self.assertEqual(runs[name], {"runId": name, "unavailable": True})
        self.assertNotIn("unavailable", runs["run-ok"])

    def test_a_report_or_brief_read_past_the_deadline_is_unavailable_and_the_run_uncached(self) -> None:
        view, read = briefed({"lens.a": {"brief": "b-1", "result": None}}, {"b-1": {"sleep": 30, "then": reading("brief", "b-1")}},
                             [brief_reference("b-1")])
        read["artifact-round-2"] = {"sleep": 30, "then": read["artifact-round-2"]}
        self.runs.answer(table(self.LISTED, {"run-7": view}, read))
        started = time.monotonic()
        # One command may take 10 seconds, but the render's shared deadline is 2.
        detail = self.collect(document_naming(["run-7"]), deadline=2)["run-7"]["roundDetail"]
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(detail[0]["briefs"]["lens.a"]["brief"], {"unavailable": True})
        self.assertTrue(detail[1].get("detailsUnavailable"))
        self.assertEqual(json.loads(self.cache.read_text())["runs"], {})

    def test_a_read_that_times_out_alone_keeps_the_run_uncached(self) -> None:
        read = readings()
        read["artifact-round-2"] = {"sleep": 30, "then": read["artifact-round-2"]}
        self.runs.answer(table(self.LISTED, {"run-7": report_view()}, read))
        self.assertTrue(self.collect(document_naming(["run-7"]), timeout=1)["run-7"]["roundDetail"][1].get("detailsUnavailable"))
        self.assertEqual(json.loads(self.cache.read_text())["runs"], {})

    def test_runs_past_the_deadline_are_unavailable_and_stay_uncached(self) -> None:
        # Six at a time, two rounds of reads fit the deadline, the third is still running at it, and the fourth can
        # only be handed out after it. Which reads miss it is otherwise the machine's: a read that stalls in the second
        # round misses it too, as on a loaded runner. So each run is held to what its own read did: a read handed out
        # after the deadline is refused, one still running at the deadline is stopped, and only a read that finished in
        # time is shown and cached.
        names = [f"run-{index}" for index in range(24)]
        listed = [{"runId": name, "bytes": 1} for name in names]
        self.runs.answer(table(listed, {name: {"sleep": 1, "then": VIEW} for name in names}))
        reads, lock, run_json = {}, threading.Lock(), views_common.run_json

        def observed(argv, **options):  # every command the deadline let through, with when it ran and how it ended
            key, began, ended = argv[len(self.runs.argv):], time.monotonic(), "failed"
            try:
                answer = run_json(argv, **options)
                ended = "read"
                return answer
            finally:
                if key[:2] == ["runs", "view"]:
                    with lock:
                        reads[key[2]] = (ended, began, time.monotonic())

        with mock.patch.object(views_common, "run_json", observed):
            started = time.monotonic()
            deadline = started + 2.5
            runs = render.collect_runs(document_naming(names), config(self.runs), self.root, self.cache, deadline)
        self.assertLess(time.monotonic() - started, 5)
        # Reads are handed out in order, so the runs refused at the deadline are the last ones, and the fourth round's
        # are among them.
        refused = [name for name in names if name not in reads]
        self.assertEqual(refused, names[len(names) - len(refused):])
        self.assertTrue(set(names[18:]) <= set(refused), refused)
        for name in names:
            with self.subTest(run=name):
                if name in refused:
                    self.assertTrue(runs[name].get("unavailable"))
                    continue
                ended, began, finished = reads[name]
                self.assertLess(began, deadline + 0.25, "a read began after the deadline")
                # Whether it finished or was stopped, no read outlives the deadline.
                self.assertLess(finished, deadline + 0.25, "a read ran past the deadline")
                self.assertEqual(bool(runs[name].get("unavailable")), ended == "failed")
        shown = [name for name in names if not runs[name].get("unavailable")]
        # The deadline did bite, and not on everything.
        self.assertTrue(shown and len(shown) < len(names), shown)
        # A read handed out before the deadline runs until it: some read was running at the deadline and was stopped
        # there, not refused while time remained.
        self.assertTrue(any(ended == "failed" for ended, _, _ in reads.values()), reads)
        self.assertEqual(sorted(json.loads(self.cache.read_text())["runs"]), sorted(shown))
        # The next render reads them again.
        self.runs.answer(table(listed, {name: VIEW for name in names}))
        self.assertFalse(any(run.get("unavailable") for run in self.collect(document_naming(names)).values()))

    def test_runs_are_read_six_at_a_time(self) -> None:
        names = [f"run-{index}" for index in range(13)]
        listed = [{"runId": name, "bytes": 1} for name in names]
        self.runs.answer(table(listed, {name: {"sleep": 0.5, "then": VIEW} for name in names}))
        started = time.monotonic()
        runs = self.collect(document_naming(names))
        self.assertLess(time.monotonic() - started, 0.5 * len(names) / 2)
        self.assertEqual(self.runs.most_at_once(), 6)
        self.assertFalse(any(run.get("unavailable") for run in runs.values()))

    def test_one_runs_failed_read_does_not_keep_a_concurrent_run_from_the_cache(self) -> None:
        listed = [{"runId": "run-bad", "bytes": 1}, {"runId": "run-good", "bytes": 1}]
        self.runs.answer(table(listed, {"run-good": {"sleep": 0.5, "then": VIEW}}))
        runs = self.collect(document_naming(["run-bad", "run-good"]))
        self.assertTrue(runs["run-bad"].get("unavailable"))
        self.assertFalse(runs["run-good"].get("unavailable"))
        self.assertEqual(sorted(json.loads(self.cache.read_text())["runs"]), ["run-good"])

    def test_a_hanging_read_holds_only_its_own_run(self) -> None:
        names = ["run-hang"] + [f"run-{index}" for index in range(12)]
        listed = [{"runId": name, "bytes": 1} for name in names]
        views = {name: {"sleep": 0.5, "then": VIEW} for name in names}
        views["run-hang"] = {"sleep": 60, "then": VIEW}
        self.runs.answer(table(listed, views))
        started = time.monotonic()
        runs = self.collect(document_naming(names), timeout=2)
        # One at a time this takes about 8 s; six at a time, about 2 s.
        self.assertLess(time.monotonic() - started, 4)
        self.assertTrue(runs["run-hang"].get("unavailable"))
        self.assertFalse(any(runs[name].get("unavailable") for name in names[1:]))
        self.assertEqual(sorted(json.loads(self.cache.read_text())["runs"]), sorted(names[1:]))


class LinkTests(unittest.TestCase):
    EXAMPLE = config(tracker={"name": "Jira", "issueUrl": "https://example.atlassian.net/browse/{key}", "keyPattern": "^(APP|ABC)-[0-9]+$"},
                    forges=[{"name": "Bitbucket", "repository": "example/app",
                             "pullUrl": "https://bitbucket.org/{repository}/pull-requests/{number}",
                             "commitUrl": "https://bitbucket.org/{repository}/commits/{sha}"}])

    def test_jira_and_bitbucket_configuration_produce_their_addresses(self) -> None:
        document = {"state": {"meta": {"trackerParent": "APP-1"}, "queue": [
            {"subject": "APP-12", "changeRequest": "https://bitbucket.org/example/app/pull-requests/34"},
            {"subject": "ABC-3", "changeRequest": "#35"},
            {"subject": "OTHER-1", "changeRequest": "https://bitbucket.org/someone/else/pull-requests/1"}]}}
        sha = "a" * 40
        runs = {"run-1": {"roundDetail": [{"settled": [{"fixCommit": sha}, {"fixCommit": "javascript:alert(1)"}]}]}}
        links = render.page_links(document, runs, self.EXAMPLE)
        self.assertEqual(links["issues"], {"APP-1": "https://example.atlassian.net/browse/APP-1",
                                           "APP-12": "https://example.atlassian.net/browse/APP-12",
                                           "ABC-3": "https://example.atlassian.net/browse/ABC-3"})
        self.assertEqual(links["changes"], {
            "https://bitbucket.org/example/app/pull-requests/34": {"label": "#34", "href": "https://bitbucket.org/example/app/pull-requests/34", "repository": "example/app"},
            "#35": {"label": "#35", "href": "https://bitbucket.org/example/app/pull-requests/35", "repository": "example/app"},
            "https://bitbucket.org/someone/else/pull-requests/1": {"label": "#1", "href": "https://bitbucket.org/someone/else/pull-requests/1", "repository": "someone/else"}})
        self.assertEqual(links["commits"], {sha: f"https://bitbucket.org/example/app/commits/{sha}"})

    def test_cross_repository_github_links_have_short_labels_and_repository_metadata(self) -> None:
        forge = {"name": "GitHub", "repository": "v26-technologies/athena",
                 "pullUrl": "https://github.com/{repository}/pull/{number}",
                 "commitUrl": "https://github.com/{repository}/commit/{sha}"}
        urls = [f"https://github.com/v26-technologies/agent-delivery-harness/pull/{n}" for n in (180, 181)]
        unknown = "https://unknown.test/a/b/pull/180"
        wrong_path = "https://github.com/a/b/issues/180"
        document = {"state": {"queue": [{"changeRequest": value} for value in [*urls, unknown, wrong_path]]}}
        links = render.page_links(document, {}, config(forges=[forge, self.EXAMPLE["forges"][0]]))["changes"]
        self.assertEqual(links, {url: {"label": f"#{n}", "href": url, "repository": "v26-technologies/agent-delivery-harness"}
                                 for n, url in zip((180, 181), urls)})
        other = "https://bitbucket.org/another/repo/pull-requests/180"
        links = render.page_links({"state": {"planned": [{"changeRequest": other}]}}, {},
                                  config(forges=[forge, self.EXAMPLE["forges"][0]]))["changes"]
        self.assertEqual(links[other], {"label": "#180", "href": other, "repository": "another/repo"})

    def test_a_native_review_and_an_entrys_facts_name_commits_and_the_story_is_told_unless_left_out(self) -> None:
        reviewed, handed = "b" * 40, "c" * 40
        document = {"state": {"queue": [{"subject": "APP-12"}]}, "journal": [
            {"id": 1, "at": "2026-11-16T10:00:00Z", "kind": "candidate.handed", "lane": "lane-1", "subject": "APP-12",
             "data": {"head": handed, "checks": [], "changeRequest": "#36"}}]}
        reviews = {"APP-12": {"roundDetail": [{"candidateRef": reviewed}]}}
        links = render.page_links(document, {}, self.EXAMPLE, reviews)
        self.assertEqual(set(links["commits"]), {reviewed, handed})
        self.assertEqual(set(links["changes"]), {"#36"})
        self.assertEqual(set(render.page_links(document, {}, self.EXAMPLE)["commits"]), {handed})
        told = render.line_map_data(document, {}, self.EXAMPLE, theme_key="local", history=None)
        self.assertEqual(told["document"]["story"]["schemaVersion"], "story/1")
        untold = render.line_map_data(document, {}, self.EXAMPLE, theme_key="local", history=None, story=False)
        self.assertNotIn("story", untold["document"])

    FILES = config(forges=[{"name": "Bitbucket", "repository": "example/app",
                            "pullUrl": "https://bitbucket.org/{repository}/pull-requests/{number}",
                            "commitUrl": "https://bitbucket.org/{repository}/commits/{sha}",
                            "fileUrl": "https://bitbucket.org/{repository}/src/{sha}/{path}#lines-{line}"}])

    def repository_with(self, folder: Path, files: dict[str, str]) -> tuple[Path, str]:
        """A repository whose one commit holds ``files``; returns it and the commit."""
        subprocess.run(["git", "init", "-q", str(folder)], check=True)
        quieten(folder)
        for name, body in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(body)
        subprocess.run(["git", "-C", str(folder), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=Lens", "-c", "user.email=lens@example.invalid",
                        "commit", "-q", "-m", "plan"], check=True)
        head = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True).stdout.strip()
        return folder, head

    def test_a_review_notes_line_reference_opens_the_file_at_the_commit_its_words_were_written_about(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, head = self.repository_with(Path(temporary), {
                "docs/plans/phase-1.md": "plan\n", "src/a/index.ts": "a\n", "src/b/index.ts": "b\n"})
            runs = {"run-1": {"roundDetail": [
                {"candidateRef": head, "raised": [{"summary": "Read (docs/plans/phase-1.md:84-89) and (phase-1.md:3)."}],
                 "settled": [{"fixCommit": head, "resolution": "Fixed (index.ts:4, src/a/index.ts:7, gone.md:1)."}]},
                {"candidateRef": "javascript", "raised": [{"summary": "(docs/plans/phase-1.md:1)"}]}]}}
            links = render.page_links({}, runs, self.FILES, repository=repository)
        base = f"https://bitbucket.org/example/app/src/{head}"
        # By its path from the root, or by a path only one file ends with; one several files end with, or none, stays words.
        self.assertEqual(links["files"], {
            f"{head} docs/plans/phase-1.md:84-89": f"{base}/docs/plans/phase-1.md#lines-84",
            f"{head} phase-1.md:3": f"{base}/docs/plans/phase-1.md#lines-3",
            f"{head} src/a/index.ts:7": f"{base}/src/a/index.ts#lines-7"})

    def commit_in(self, repository: Path, files: dict[str, str]) -> str:
        """A second commit in ``repository`` holding ``files`` as well; returns it."""
        for name, body in files.items():
            (repository / name).parent.mkdir(parents=True, exist_ok=True)
            (repository / name).write_text(body)
        subprocess.run(["git", "-C", str(repository), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(repository), "-c", "user.name=Lens", "-c", "user.email=lens@example.invalid",
                        "commit", "-q", "-m", "fix"], check=True)
        return subprocess.run(["git", "-C", str(repository), "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True).stdout.strip()

    def test_a_settled_notes_reference_opens_at_its_own_fix_commit_not_the_rounds_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, candidate = self.repository_with(Path(temporary), {"src/app/main.py": "a\n"})
            # The fix adds a file the candidate lacks: a reference read at the candidate would name no file.
            fix = self.commit_in(repository, {"src/app/fixed.py": "b\n"})
            runs = {"run-1": {"roundDetail": [{"candidateRef": candidate, "settled": [
                {"fixCommit": fix, "resolution": "Fixed (src/app/fixed.py:2) and (src/app/main.py:1)."}]}]}}
            links = render.page_links({}, runs, self.FILES, repository=repository)
        base = f"https://bitbucket.org/example/app/src/{fix}"
        self.assertNotEqual(fix, candidate)
        self.assertEqual(links.get("files"), {f"{fix} src/app/fixed.py:2": f"{base}/src/app/fixed.py#lines-2",
                                          f"{fix} src/app/main.py:1": f"{base}/src/app/main.py#lines-1"})
        # Its commit is linked as a commit too, beside the round's candidate.
        self.assertTrue({fix, candidate} <= set(render.page_links({}, runs, self.FILES)["commits"]))

    def test_a_reference_from_the_current_folder_is_keyed_as_written_and_resolved_from_the_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, head = self.repository_with(Path(temporary), {"src/app/main.py": "a\n"})
            runs = {"run-1": {"roundDetail": [{"candidateRef": head, "raised": [{"summary": "Read (./src/app/main.py:3)."}]}]}}
            links = render.page_links({}, runs, self.FILES, repository=repository)
        # Without its leading "./" it names the file from the root; kept, it would name no file and stay words.
        self.assertEqual(links.get("files"), {
            f"{head} ./src/app/main.py:3": f"https://bitbucket.org/example/app/src/{head}/src/app/main.py#lines-3"})

    def test_file_links_stop_at_their_cap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, head = self.repository_with(Path(temporary), {"a.md": "a\n", "b.md": "b\n", "c.md": "c\n"})
            runs = {"run-1": {"roundDetail": [{"candidateRef": head, "raised": [{"summary": "(a.md:1, b.md:1, c.md:1)"}]}]}}
            with mock.patch.object(render, "FILE_LINKS_MAX", 2):
                links = render.page_links({}, runs, self.FILES, repository=repository)
            self.assertEqual(set(links["files"]), {f"{head} a.md:1", f"{head} b.md:1"})
            self.assertEqual(len(render.page_links({}, runs, self.FILES, repository=repository)["files"]), 3)

    def test_no_file_links_without_a_file_url_or_a_repository_and_the_hosted_cut_carries_none(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository, head = self.repository_with(Path(temporary), {"plan.md": "plan\n"})
            plan = {"plan": {"planReview": {"rounds": [{"candidateRef": head, "raised": [{"summary": "(plan.md:2)"}]}]}}}
            self.assertEqual(render.page_links({}, {}, self.FILES, plan=plan, repository=repository)["files"],
                             {f"{head} plan.md:2": f"https://bitbucket.org/example/app/src/{head}/plan.md#lines-2"})
            self.assertNotIn("files", render.page_links({}, {}, self.EXAMPLE, plan=plan, repository=repository))
            self.assertNotIn("files", render.page_links({}, {}, self.FILES, plan=plan))

    def test_a_file_url_takes_only_its_placeholders_and_a_path_keeps_its_slashes_but_never_climbs(self) -> None:
        forge = self.FILES["forges"][0]
        self.assertEqual(views_common.file_link("a" * 7, "docs/a b.md", "12", forge),
                         "https://bitbucket.org/example/app/src/aaaaaaa/docs/a%20b.md#lines-12")
        self.assertIsNone(views_common.file_link("a" * 7, "docs/../secret", "1", forge))
        self.assertIsNone(views_common.file_link("a" * 7, "/etc/passwd", "1", forge))
        self.assertIsNone(views_common.file_link("not-a-sha", "a.md", "1", forge))
        self.assertIsNone(views_common.file_link("a" * 7, "a.md", "1", self.EXAMPLE["forges"][0]))

    def test_a_commit_a_facts_words_name_cut_short_is_linked_and_a_plain_word_or_number_is_not(self) -> None:
        commits, changes = [], []
        render._facts_named({"text": "Reverted 1a2b3c4 and deadbeef7, not 1234567, decafbad or 1a2b3c",
                             "why": "See 0123456789abcdef0123456789abcdef01234567 too."}, commits, changes)
        # A full id is a commit only as a fact of its own: in words, an id cut short is taken, and a full one is not.
        self.assertEqual(commits, ["1a2b3c4", "deadbeef7"])
        self.assertEqual(changes, [])
        forge = self.EXAMPLE["forges"][0]
        for sha in ("1a2b3c4", "a" * 39, "a" * 40):
            with self.subTest(sha=sha):
                self.assertEqual(views_common.commit_link(sha, forge), f"https://bitbucket.org/example/app/commits/{sha}")
        for sha in ("1a2b3c", "a" * 41, "1A2B3C4", "1a2b3c4 "):
            with self.subTest(sha=sha):
                self.assertIsNone(views_common.commit_link(sha, forge))
        document = {"state": {"queue": [{"subject": "APP-12"}]}, "journal": [
            {"id": 1, "at": "2026-11-16T10:00:00Z", "kind": "decision.recorded", "lane": None, "subject": "APP-12",
             "data": {"text": "Keep 1a2b3c4", "why": "It holds."}}]}
        self.assertEqual(render.page_links(document, {}, self.EXAMPLE)["commits"],
                         {"1a2b3c4": "https://bitbucket.org/example/app/commits/1a2b3c4"})

    def test_the_skill_says_a_row_opens_to_nothing_and_its_sentence_links_its_evidence(self) -> None:
        text = " ".join((Path(__file__).resolve().parents[1] / "skills/delivery-views/SKILL.md").read_text(encoding="utf-8").split())
        self.assertIn("A row opens to nothing; the ticket, the commit, in full or cut short, and the change request its "
                      "sentence names are links, and they lead to the evidence. Only a run of bookkeeping folds, listing "
                      "its entries.", text)

    def test_with_no_tracker_or_forge_nothing_is_linked(self) -> None:
        document = {"state": {"queue": [{"subject": "APP-12", "changeRequest": "#34"}]}}
        self.assertEqual(render.page_links(document, {}, config()), {"issues": {}, "changes": {}, "commits": {}})


class RendererTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.runs = Runs(self.root)

    def tearDown(self) -> None:
        self.folder.cleanup()

    def repository(self, **overrides) -> Repository:
        raw = {"spec": views_common.CONFIG_SPEC, "runs": {"argv": self.runs.argv, "timeoutSeconds": 5}, **overrides}
        return Repository(self.root, raw)

    def test_renders_from_a_subdirectory_of_the_repository(self) -> None:
        repository = self.repository()
        (self.root / "deep" / "er").mkdir(parents=True)
        self.runs.answer(table([LISTED], {"run-7": VIEW}))
        result = repository.render(document_naming(["run-7"]), cwd=self.root / "deep" / "er")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(block(result.stdout.decode(), "delivery-runs")["run-7"]["rounds"], 2)
        self.assertTrue((self.root / "state" / ".cache" / "delivery-views" / "runs.json").is_file())

    def test_no_runs_configured_gives_no_run_section_and_runs_no_command(self) -> None:
        repository = Repository(self.root, {"spec": views_common.CONFIG_SPEC})
        self.runs.answer(table([LISTED], {"run-7": VIEW}))
        page = repository.render(document_naming(["run-7"])).stdout.decode()
        self.assertEqual(block(page, "delivery-runs"), {})
        self.assertFalse(block(page, "delivery-view")["runs"])
        self.assertEqual(self.runs.calls(), [])

    def test_a_forge_snapshot_whose_item_carries_checks_renders_nothing_of_them(self) -> None:
        # No producer writes an item's checks (work-snapshot/1 forbids them); one built by hand still says nothing.
        repository = self.repository()
        request = "https://github.com/example/app/pull/7"
        with tempfile.TemporaryDirectory() as elsewhere:
            served = Path(elsewhere) / "record"
            (served / "snapshots").mkdir(parents=True)
            (served / "snapshots" / "forge.json").write_text(json.dumps({"items": [{
                "changeRequest": request, "checks": {"pending": 2, "failing": [{"name": "lint", "onTarget": True}]}}]}))
            document = {"state": {"meta": {"integration": {"target": "main"}}}, "journal": [
                {"id": 1, "at": "2026-11-16T09:00:00Z", "kind": "integration.requested", "lane": None, "subject": None,
                 "data": {"head": "a" * 40, "changeRequest": request}}]}
            result = repository.render(document, "--state-dir", str(served))
        self.assertEqual(result.returncode, 0, result.stderr)
        page = result.stdout.decode()
        self.assertIsNone(block(page, "delivery-integration"))
        self.assertNotIn("delivery-integration", page)

    def test_no_page_text_renderer_or_skill_page_names_the_forge_checks_fact(self) -> None:
        skill = Path(render.__file__).resolve().parents[1]
        for path in (skill / "assets" / "line-map.js", skill / "scripts" / "render.py", skill / "SKILL.md"):
            with self.subTest(path=path.name):
                said = " ".join(path.read_text(encoding="utf-8").split()).lower()
                for words in ("forge check", "forge's checks", "checks are still running", "read_forge_block"):
                    self.assertFalse(words in said, f"{path.name} names {words!r}")

    def test_a_missing_config_or_binding_fails_naming_it(self) -> None:
        repository = self.repository()
        (self.root / ".agents" / "delivery-views.json").unlink()
        result = repository.render({"state": {}})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".agents/delivery-views.json", result.stderr.decode())
        self.assertEqual(result.stdout, b"")

    def test_a_document_that_is_not_an_object_fails(self) -> None:
        result = self.repository().render([1, 2])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")

    def test_a_state_dir_wins_over_the_bindings_directory_which_is_never_touched(self) -> None:
        repository = self.repository()
        self.runs.answer(table([LISTED], {"run-7": VIEW}))
        with tempfile.TemporaryDirectory() as elsewhere:
            served = Path(elsewhere) / "record"
            served.mkdir()
            result = repository.render(document_naming(["run-7"]), "--state-dir", str(served))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(views_common.runs_cache_path(served).is_file())
            self.assertIn(views_common.theme_key(served), result.stdout.decode())
        self.assertFalse((self.root / "state").exists(), "the binding's directory is neither read nor written")

    def test_two_state_directories_have_distinct_cache_files_and_theme_keys(self) -> None:
        first, second = self.root / "one", self.root / "two"
        self.assertNotEqual(views_common.runs_cache_path(first), views_common.runs_cache_path(second))
        self.assertNotEqual(views_common.theme_key(first), views_common.theme_key(second))
        repository = self.repository()
        page = repository.render({"state": {}}).stdout.decode()
        self.assertEqual(block(page, "delivery-view")["themeKey"], views_common.theme_key(self.root / "state"))

    def test_the_history_link_names_the_declared_history_renderers_output(self) -> None:
        line_map = {"argv": ["python3", "-B", "scripts/render.py", "line-map"], "output": "line-map.html"}
        history = {"argv": ["python3", "-B", "scripts/render.py", "history"], "output": "delivery-history.html"}
        self.assertEqual(render._renderer_output({"state": {"renderers": [line_map, history]}}, "history"), "delivery-history.html")
        self.assertEqual(render._renderer_output({"state": {"renderers": [line_map, history]}}, "line-map"), "line-map.html")
        self.assertIsNone(render._renderer_output({"state": {"renderers": [line_map]}}, "history"))
        self.assertIsNone(render._renderer_output({"state": {"renderers": [{**history, "argv": ["python3", "other.py", "history"]}]}}, "history"))

    def test_the_runs_deadline_is_capped_by_this_renderers_declared_timeout(self) -> None:
        binding = {"state": {"renderers": [
            {"argv": ["python3", "render.py", "history"], "timeoutSeconds": 60},
            {"argv": ["python3", "render.py", "line-map"], "timeoutSeconds": 15}]}}
        self.assertEqual(render._runs_deadline(binding, "line-map", 20), 10)
        self.assertEqual(render._runs_deadline(binding, "history", 20), 20)

    def test_concurrent_renders_all_succeed_and_leave_a_readable_cache(self) -> None:
        repository = self.repository()
        names = [f"run-{index}" for index in range(4)]
        self.runs.answer(table([{"runId": name, "bytes": 1} for name in names], {name: VIEW for name in names}))
        results = []
        threads = [threading.Thread(target=lambda: results.append(repository.render(document_naming(names)))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([result.returncode for result in results], [0] * 4)
        for result in results:
            self.assertEqual(set(block(result.stdout.decode(), "delivery-runs")), set(names))
        cache = json.loads((self.root / "state" / ".cache" / "delivery-views" / "runs.json").read_text())
        self.assertEqual(set(cache["runs"]), set(names))
        self.assertEqual([path.name for path in (self.root / "state" / ".cache" / "delivery-views").iterdir()], ["runs.json"])

    def test_the_embedded_blocks_hold_no_raw_markup_or_line_separators(self) -> None:
        hostile = "</script><img src=x onerror=alert(1)>  <!--"
        page = self.repository(title="</script><img src=x>").render({"state": {"meta": {"headline": hostile}}}).stdout.decode()
        self.assertNotIn("</script><img", page)
        self.assertNotIn(" ", page)
        self.assertEqual(block(page, "delivery-state")["state"]["meta"]["headline"], hostile)
        self.assertIn("<title>&lt;/script&gt;&lt;img", page)



def plan_document(changes: int = 2, text: str = "Because the operator asked.") -> dict:
    """A valid delivery-plan/1 document with `changes` changes, oldest first."""
    unit = {"subject": "PAY-1", "title": "Pay", "criteria": [{"id": "AC1", "text": "It pays."}],
            "proofs": ["review", "merged"]}
    finish = [{"id": "acs", "label": "Criteria", "text": "Every criterion is proven", "at": "2026-10-30T10:00:00Z",
               "covers": {"criteria": "all", "proofs": ["review"]}}]
    return {
        "schemaVersion": "delivery-plan/1", "updated": "2026-10-30T12:00:00Z",
        "outcome": {"summary": "Payments work.", "text": "Every payment goes through."},
        "requiredLenses": ["lens.outcome-correctness"],
        "proofKinds": [{"id": "review", "label": "Review", "source": "record"},
                       {"id": "merged", "label": "Merged", "source": "record"}],
        "units": [unit], "finish": finish,
        "approved": {"at": "2026-10-30T09:00:00Z", "snapshot": {"units": [unit], "finish": finish}},
        "changes": [{"id": f"c{index}", "at": f"2026-10-30T11:{index // 60:02d}:{index % 60:02d}Z", "kind": "changed",
                     "subjects": ["PAY-1"], "by": "the operator", "why": text, "title": text, "source": "log",
                     "ref": "https://tracker.test/PAY-1", "before": text, "after": text} for index in range(changes)],
        "evidence": {},
    }


class PlanRenderTests(unittest.TestCase):
    """The line map embeds the plan chapter's input as C3 and C10 say: nothing without it, one line for a file it
    can't trust, and a valid plan within its share."""

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.runs = Runs(self.root)
        self.repository = Repository(self.root, {"spec": views_common.CONFIG_SPEC,
                                                 "runs": {"argv": self.runs.argv, "timeoutSeconds": 5}})
        self.runs.answer(table([LISTED], {"run-7": VIEW}))
        (self.root / "state").mkdir()
        self.plan_path = self.root / "state" / "plan.json"

    def tearDown(self) -> None:
        self.folder.cleanup()

    def page(self) -> str:
        result = self.repository.render(document_naming(["run-7"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode("utf-8")

    def test_without_a_plan_the_page_has_no_plan_block(self) -> None:
        page = self.page()
        # The page script looks the block up by its id; the page itself carries no block, and no plan.
        self.assertNotIn('id="delivery-plan"', page)
        self.assertIsNone(block(page, "delivery-plan"))
        self.assertEqual(render.render_line_map({"state": {}}, {}, config(), theme_key="k", history=None),
                         render.render_line_map({"state": {}}, {}, config(), theme_key="k", history=None, plan=None))

    def test_an_unreadable_plan_renders_as_if_absent_plus_one_line_naming_the_key_path(self) -> None:
        self.page()  # the first render fills the runs cache; compare cached pages with cached pages
        absent = self.page()
        secret = "SENTINEL-not-to-be-echoed"
        broken = plan_document()
        broken["units"][0][secret] = secret
        cases = {
            "an unknown key": (json.dumps(broken), "units[0]: holds an unknown key"),
            "not JSON": ("{" + secret, "plan.json: isn't JSON"),
            "over 1 MiB": (" " * (views_common.PLAN_LIMIT_BYTES + 1), "plan.json: holds"),
            "a dangling link": (None, "plan.json: doesn't exist"),
        }
        for name, (content, opening) in cases.items():
            with self.subTest(case=name):
                self.plan_path.unlink(missing_ok=True)
                if content is None:
                    self.plan_path.symlink_to(self.root / "nowhere.json")
                else:
                    self.plan_path.write_text(content, encoding="utf-8")
                page = self.page()
                self.assertEqual(block(page, "delivery-plan"), {"unreadable": block(page, "delivery-plan")["unreadable"]})
                message = block(page, "delivery-plan")["unreadable"]
                self.assertTrue(message.startswith(opening), message)
                self.assertNotIn(secret, page)
                self.assertNotIn(str(self.root), message)
                # Everything else is as if there were no plan.
                self.assertEqual(re.sub(r'<script type="application/json" id="delivery-plan">[^<]*</script>\n', "", page),
                                 absent)

    def test_a_valid_plan_is_embedded_whole_and_takes_its_share_from_the_runs(self) -> None:
        plan = plan_document()
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        page = self.page()
        self.assertEqual(block(page, "delivery-plan"), {"plan": plan})
        self.assertEqual(render.PLAN_SHARE_BYTES, 512 * 1024)
        # Runs that fit the page alone, but not beside the plan's share: the oldest stop's run gives way.
        big = "x" * (1200 * 1024)
        runs = {f"run-{index}": {"runId": f"run-{index}", "note": big} for index in range(3)}
        document = {"state": {"queue": [{"subject": f"PAY-{index}", "runId": f"run-{index}"} for index in range(3)]}}
        without = block(render.render_line_map(document, runs, config(), theme_key="k", history=None), "delivery-runs")
        self.assertFalse(any(run.get("unavailable") for run in without.values()))
        within = block(render.render_line_map(document, runs, config(), theme_key="k", history=None,
                                              plan=render.plan_block(plan)), "delivery-runs")
        # A plan that can't be read leaves the runs as if there were none.
        unreadable = block(render.render_line_map(document, runs, config(), theme_key="k", history=None,
                                                  plan={"unreadable": "plan.json: isn't JSON (at line 1)"}),
                           "delivery-runs")
        self.assertEqual(unreadable, without)
        self.assertTrue(within["run-0"].get("unavailable"))
        self.assertFalse(within["run-2"].get("unavailable"))

    def test_an_oversized_plan_is_clipped_oldest_changes_first_within_its_share_and_says_so(self) -> None:
        plan = plan_document(changes=500, text="t" * 400)
        self.assertGreater(len(render.embed(plan).encode("utf-8")), render.PLAN_SHARE_BYTES)
        self.assertLessEqual(len(json.dumps(plan).encode("utf-8")), views_common.PLAN_LIMIT_BYTES)
        embedded = render.plan_block(plan)
        self.assertLessEqual(len(render.embed(embedded).encode("utf-8")), render.PLAN_SHARE_BYTES)
        kept = embedded["plan"]
        # The snapshot and every count are kept.
        self.assertEqual(kept["approved"], plan["approved"])
        self.assertEqual([c["id"] for c in kept["changes"]], [c["id"] for c in plan["changes"]])
        self.assertEqual(kept["units"], plan["units"])
        self.assertEqual(kept["finish"], plan["finish"])
        # The oldest changes lost their text first; the newest kept theirs.
        clipped = [c["id"] for c in kept["changes"] if c.get("clipped")]
        self.assertEqual(clipped, [c["id"] for c in plan["changes"][:len(clipped)]])
        self.assertTrue(clipped)
        self.assertEqual(kept["changes"][-1], plan["changes"][-1])
        for change in kept["changes"][:len(clipped)]:
            self.assertEqual({k: change[k] for k in ("why", "title", "source", "ref", "before", "after")},
                             {"why": "", "title": "", "source": "", "ref": "", "before": "", "after": ""})
        self.assertEqual(embedded["clipped"], {"changes": len(clipped), "texts": 0})
        # What a superseded part said goes before a decision's reasons, and a decision keeps its number and headline.
        plan = plan_document(changes=1, text="t")
        plan["decisions"] = [{"n": 1, "head": "The halving", "body": ["b" * 600, {"items": ["i" * 600]}], "kept": True}]
        plan["superseded"] = [{"heading": "Sensors", "text": "s" * 600}]
        whole = len(render.embed({"plan": plan}).encode("utf-8"))
        first = render.plan_block(plan, share=whole - 500)["plan"]
        self.assertEqual((first["superseded"], first["decisions"]), ([{"heading": "Sensors", "text": ""}], plan["decisions"]))
        both = render.plan_block(plan, share=whole - 1000)
        self.assertEqual(both["plan"]["decisions"], [{"n": 1, "head": "The halving", "body": [], "kept": True}])
        self.assertEqual(both["clipped"], {"changes": 1, "texts": 2})
        # What a decision said before, and a dropped decision's reasons, go before today's; each list stays, empty.
        plan.pop("superseded")
        plan["decisions"][0]["said"] = ["s" * 600]
        plan["removedDecisions"] = [{"n": 2, "head": "Dropped", "body": ["d" * 600]}]
        whole = len(render.embed({"plan": plan}).encode("utf-8"))
        kept = render.plan_block(plan, share=whole - 1100)["plan"]
        self.assertEqual((kept["decisions"], kept["removedDecisions"]),
                         ([{**plan["decisions"][0], "said": []}], [{"n": 2, "head": "Dropped", "body": []}]))
        # Whatever the text length, the block fits its share or says it doesn't.
        for length in (373, 401, 450, 520, 600):
            for changes in (300, 420, 500):
                with self.subTest(length=length, changes=changes):
                    plan = plan_document(changes=changes, text="t" * length)
                    if len(json.dumps(plan).encode("utf-8")) > views_common.PLAN_LIMIT_BYTES:
                        continue
                    embedded = render.plan_block(plan)
                    # Only change text is over, and clipping it is enough: the block fits, and says nothing else.
                    self.assertLessEqual(len(render.embed(embedded).encode("utf-8")), render.PLAN_SHARE_BYTES)
                    self.assertEqual(set(embedded.get("clipped", {"changes": 0, "texts": 0})), {"changes", "texts"})
        # Oldest first by time, a fractional second included.
        plan = plan_document(changes=2, text="t" * 400)
        plan["changes"][0]["at"], plan["changes"][1]["at"] = "2026-10-30T11:00:00.5Z", "2026-10-30T11:00:00Z"
        embedded = render.plan_block(plan, share=len(render.embed({"plan": plan}).encode("utf-8")) - 100)
        self.assertEqual([c.get("clipped", False) for c in embedded["plan"]["changes"]], [False, True])
        # Oldest by time, not by position: the last change in the list is the earliest.
        plan = plan_document(changes=500, text="t" * 400)
        plan["changes"][-1]["at"] = "2026-10-29T00:00:00Z"
        clipped_ids = {c["id"] for c in render.plan_block(plan)["plan"]["changes"] if c.get("clipped")}
        self.assertIn(plan["changes"][-1]["id"], clipped_ids)
        self.assertNotIn(plan["changes"][-2]["id"], clipped_ids)
        plan = plan_document(changes=500, text="t" * 400)
        embedded = render.plan_block(plan)
        # On the page, too.
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        self.assertEqual(block(self.page(), "delivery-plan"), embedded)

    def test_past_the_changes_other_text_outside_the_snapshot_is_clipped_and_the_snapshot_never(self) -> None:
        plan = plan_document(changes=0)
        plan["units"] = [{"subject": f"PAY-{index}", "title": "t" * 300,
                          "criteria": [{"id": f"AC{index}-{n}", "text": "c" * 500} for n in range(5)],
                          "proofs": ["review"]} for index in range(200)]
        embedded = render.plan_block(plan)
        self.assertLessEqual(len(render.embed(embedded).encode("utf-8")), render.PLAN_SHARE_BYTES)
        self.assertGreater(embedded["clipped"]["texts"], 0)
        self.assertNotIn("overShare", embedded["clipped"])
        kept = embedded["plan"]
        self.assertEqual([[c["id"] for c in u["criteria"]] for u in kept["units"]],
                         [[c["id"] for c in u["criteria"]] for u in plan["units"]])
        self.assertEqual(kept["approved"], plan["approved"])
        self.assertEqual(kept["outcome"]["summary"], plan["outcome"]["summary"])
        # A snapshot over the share on its own is kept whole; the block says it is over, and the page gives it room.
        plan = plan_document(changes=0)
        plan["approved"]["snapshot"]["units"] = [{"subject": f"PAY-{index}", "title": "t",
                                                  "criteria": [{"id": f"AC{index}-{n}", "text": "c" * 560}
                                                               for n in range(5)], "proofs": ["review"]}
                                                 for index in range(200)]
        embedded = render.plan_block(plan)
        self.assertEqual(embedded["plan"]["approved"], plan["approved"])
        self.assertTrue(embedded["clipped"]["overShare"])
        size = len(render.embed(embedded).encode("utf-8"))
        self.assertGreater(size, render.PLAN_SHARE_BYTES)
        page = render.render_line_map({"state": {}}, {}, config(), theme_key="k", history=None, plan=embedded)
        self.assertEqual(block(page, "delivery-plan"), embedded)
        # Runs that fit beside a 512 KiB share, but not beside this block: the page still keeps its budget.
        each = (render.PAGE_BUDGET_BYTES - 2 - render.PLAN_SHARE_BYTES - 4096) // 3 - 64
        runs = {f"run-{index}": {"runId": f"run-{index}", "note": "x" * each} for index in range(3)}
        document = {"state": {"queue": [{"subject": f"PAY-{index}", "runId": f"run-{index}"} for index in range(3)]}}
        page = render.render_line_map(document, runs, config(), theme_key="k", history=None, plan=embedded)
        kept = block(page, "delivery-runs")
        self.assertTrue(kept["run-0"].get("unavailable"))
        self.assertLessEqual(len(render.embed(kept).encode("utf-8")) + size, render.PAGE_BUDGET_BYTES)

    def test_every_share_across_the_clipping_boundaries_is_met_exactly(self) -> None:
        # Shares a few bytes apart, between all-clipped and nothing-clipped: the running count and the note's cost
        # must be exact enough that the block always fits, and never claims it doesn't.
        plan = plan_document(changes=40, text="t" * 400)
        floor = len(render.embed(render.plan_block(plan, share=0)).encode("utf-8"))
        whole = len(render.embed({"plan": plan}).encode("utf-8"))
        for share in range(floor, whole, 7):
            embedded = render.plan_block(plan, share=share)
            self.assertLessEqual(len(render.embed(embedded).encode("utf-8")), share, share)
            self.assertNotIn("overShare", embedded.get("clipped", {}), share)

    def test_a_plan_review_gives_up_its_oldest_texts_first_and_keeps_every_verdict_count_and_commit(self) -> None:
        lens = "lens.outcome-correctness"
        plan = plan_document(changes=2)

        def entry(number: int) -> dict:
            return {"round": number, "candidateRef": f"{number:040x}", "at": "2026-10-30T10:00:00Z",
                    "outcome": "changes", "verdicts": {lens: "changes"}, "findings": {"P0": 0, "P1": 10, "P2": 0, "P3": 0},
                    "raised": [{"id": f"f{number}-{i}", "lens": lens, "severity": "P1", "summary": "s" * 280,
                                "state": "unresolved"} for i in range(10)],
                    "settled": [{"id": f"f{number - 1}-{i}", "lens": lens, "state": "fixed", "fixCommit": f"{number:040x}",
                                 "resolution": "r" * 600} for i in range(10)] if number > 1 else []}

        plan["planReview"] = {"lenses": [lens], "state": "open", "rounds": [entry(n) for n in range(1, 4)]}
        views_common.validate_plan(plan)
        whole = len(render.embed({"plan": plan}).encode("utf-8"))
        self.assertEqual(render.plan_block(plan, share=whole + 100), {"plan": plan})
        # A little over: the oldest round's resolutions go first, one by one; summaries and changes stay.
        embedded = render.plan_block(plan, share=whole - 3000)
        rounds = embedded["plan"]["planReview"]["rounds"]
        self.assertEqual([note["resolution"] for note in rounds[1]["settled"]][:5], [""] * 5)
        self.assertIn("r" * 600, [note["resolution"] for note in rounds[1]["settled"]])
        self.assertEqual({note["resolution"] for note in rounds[2]["settled"]}, {"r" * 600})
        self.assertEqual({note["summary"] for entry in rounds for note in entry["raised"]}, {"s" * 280})
        self.assertEqual([change["why"] for change in embedded["plan"]["changes"]], [plan["changes"][0]["why"]] * 2)
        self.assertEqual(embedded["clipped"], {"changes": 0, "texts": 6})
        # All the way: every review text goes, and every entry's coverage, verdicts, counts and fix commits stay.
        embedded = render.plan_block(plan, share=1024)
        kept = embedded["plan"]["planReview"]
        self.assertEqual({note["resolution"] for entry in kept["rounds"] for note in entry["settled"]}, {""})
        self.assertEqual({note["summary"] for entry in kept["rounds"] for note in entry["raised"]}, {""})
        for before, after in zip(plan["planReview"]["rounds"], kept["rounds"]):
            for key in ("round", "candidateRef", "verdicts", "findings", "outcome"):
                self.assertEqual(after[key], before[key], key)
            self.assertEqual([note["fixCommit"] for note in after["settled"]], [note["fixCommit"] for note in before["settled"]])
            self.assertEqual([note["id"] for note in after["raised"]], [note["id"] for note in before["raised"]])

    def test_the_second_pass_clips_the_least_needed_text_first_and_never_the_summary(self) -> None:
        plan = plan_document(changes=0)
        plan["proofKinds"].append({"id": "in-app", "label": "In-app", "source": "producer"})
        plan["units"] = [{"subject": f"PAY-{index}", "title": "T" * 500,
                          "criteria": [{"id": f"AC{index}-{n}", "text": "c" * 500} for n in range(2)],
                          "proofs": ["review", "in-app"]} for index in range(40)]
        plan["evidence"] = {f"PAY-{index}": {"in-app": {"state": "waived", "head": "a" * 40, "reason": "r" * 500}}
                            for index in range(40)}
        plan["approvals"] = [{"text": "a" * 500, "state": "waiting"} for _ in range(40)]
        plan["finish"] = [{**plan["finish"][0], "id": f"f{index}", "text": "f" * 500} for index in range(30)]
        plan["finish"][0]["covers"] = {"criteria": "all", "proofs": ["review"]}
        plan["outcome"]["text"] = "o" * 2000
        plan["outOfScope"] = ["s" * 500 for _ in range(40)]
        whole = len(render.embed({"plan": plan}).encode("utf-8"))
        texts = lambda kept: {
            "reasons": [e["in-app"]["reason"] for e in kept["evidence"].values()],
            "approvals": [a["text"] for a in kept["approvals"]], "finish": [f["text"] for f in kept["finish"]],
            "criteria": [c["text"] for u in kept["units"] for c in u["criteria"]],
            "titles": [u["title"] for u in kept["units"]], "outcome": [kept["outcome"]["text"]],
            "outOfScope": kept["outOfScope"]}
        # Partway: reasons, approvals and finish texts go, then some criteria; titles, outcome and outOfScope stay.
        kept = texts(render.plan_block(plan, share=whole - 120 * 520)["plan"])
        for name in ("reasons", "approvals", "finish"):
            self.assertEqual(set(kept[name]), {""}, name)
        self.assertIn("", kept["criteria"])
        self.assertIn("c" * 500, kept["criteria"])
        for name in ("titles", "outcome", "outOfScope"):
            self.assertNotIn("", kept[name], name)
        # All the way: everything but the summary, the ids and the snapshot.
        embedded = render.plan_block(plan, share=1024)
        kept = texts(embedded["plan"])
        for name, values in kept.items():
            self.assertEqual(set(values), {""}, name)
        self.assertEqual(embedded["plan"]["outcome"]["summary"], plan["outcome"]["summary"])
        self.assertEqual(embedded["plan"]["approved"], plan["approved"])
        self.assertTrue(embedded["clipped"]["overShare"])



class NeedsBlockTests(unittest.TestCase):
    """The renderer's read of the supervisor's needs-you.json: bounded, refused whole when it can't be trusted."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.state = Path(holder.name)

    def write(self, written: object) -> None:
        (self.state / render.NEEDS_FILE).write_text(json.dumps(written))

    def listed(self, items: list, running: bool = True) -> dict:
        return {"spec": render.NEEDS_SPEC, "running": running, "pass": 1, "at": "2026-01-01T00:00:00Z",
                "staleAfter": "2026-01-01T00:02:00Z", "items": items}

    def test_no_file_is_no_block(self) -> None:
        self.assertIsNone(render.read_needs_block(self.state))

    def test_texts_are_cut_and_items_capped_with_the_rest_counted(self) -> None:
        item = lambda n: {"holding": n % 2 == 0, "source": "s" * 700, "text": f"item {n}", "clears": "c"}
        self.write(self.listed([item(n) for n in range(render.NEEDS_ITEMS + 3)]))
        block = render.read_needs_block(self.state)
        self.assertEqual(len(block["items"]), render.NEEDS_ITEMS)
        self.assertEqual(block["more"], 3)
        self.assertEqual(len(block["items"][0]["source"]), render.NEEDS_TEXT)
        self.assertTrue(block["items"][0]["source"].endswith("…"))
        self.assertEqual(block["items"][0]["text"], "item 0")

    def test_a_rows_facts_and_words_and_the_lists_own_words_pass_through_and_nothing_else(self) -> None:
        item = {"holding": True, "source": "s", "text": "t", "clears": "c", "kind": "stopped", "who": "lead",
                "lane": "lane-1", "subject": "APP-1", "state": "stopped", "since": "2026-01-01T00:00:00Z",
                "blocker": {"subject": "APP-0", "lane": "lane-2", "state": "review", "extra": "x"},
                "said": {"headline": "h", "why": "w" * 700, "clears": "c", "who": "The lead", "extra": "x"},
                "fields": {"detail": "x"}, "waiting": 2}
        written = self.listed([item])
        written.update(summary="1 thing needs the lead.", words={"heading": "H", "holding": "M", "age": "for {age}", "x": "y"})
        self.write(written)
        block = render.read_needs_block(self.state)
        [row] = block["items"]
        self.assertEqual(set(row), {"holding", "source", "text", "clears", "kind", "who", "lane", "subject", "state", "since",
                                    "blocker", "said"})
        self.assertEqual(row["blocker"], {"subject": "APP-0", "lane": "lane-2", "state": "review"})
        self.assertEqual(set(row["said"]), {"headline", "why", "clears", "who"})
        self.assertEqual(len(row["said"]["why"]), render.NEEDS_TEXT)
        self.assertEqual((block["summary"], block["words"]), ("1 thing needs the lead.", {"heading": "H", "holding": "M", "age": "for {age}"}))

    def test_a_shared_lists_stamps_wordings_and_summary_pass_through_and_nothing_else(self) -> None:
        """On a shared record the supervisor stamps each item's owner and words it for each reader: the page is given
        the stamp, all three wordings and both sentences, cut as the rest are, and still nothing it doesn't draw."""
        said = lambda who: {"headline": f"{who} marks the draft ready", "why": "w" * 700, "clears": "c", "who": who, "extra": "x"}
        item = {"holding": False, "source": "acceptance", "text": "t", "clears": "c", "kind": "drafts", "who": "operator",
                "scope": "queue", "seat": "s-bbbbbbbbbbbb", "said": said("You"), "saidAll": said("Ben"),
                "saidRole": said("Someone"), "saidOther": said("Cy"), "seats": {"s-bbbbbbbbbbbb": "Ben"}}
        unstamped = {"holding": False, "source": "lane-2's state", "text": "t", "clears": "c", "kind": "laneAsks",
                     "who": "lead", "scope": "lane:lane-2", "scopeSeat": "x", "said": said("The lead")}
        written = self.listed([item, unstamped])
        written.update(summary="1 thing needs you.", summaryAll="1 thing needs Ben.", summaryOther="x" * 700)
        self.write(written)
        block = render.read_needs_block(self.state)
        stamped, unresolved = block["items"]
        self.assertEqual(set(stamped), {"holding", "source", "text", "clears", "kind", "who", "scope", "seat",
                                        "said", "saidAll", "saidRole"})
        self.assertEqual((stamped["scope"], stamped["seat"]), ("queue", "s-bbbbbbbbbbbb"))
        for wording, who in (("said", "You"), ("saidAll", "Ben"), ("saidRole", "Someone")):
            with self.subTest(wording=wording):
                self.assertEqual(set(stamped[wording]), {"headline", "why", "clears", "who"})
                self.assertEqual(stamped[wording]["who"], who)
                self.assertEqual(len(stamped[wording]["why"]), render.NEEDS_TEXT)
        # An item whose seat the pass couldn't resolve carries its scope and no seat.
        self.assertEqual(set(unresolved), {"holding", "source", "text", "clears", "kind", "who", "scope", "said"})
        self.assertEqual((block["summary"], block["summaryAll"]), ("1 thing needs you.", "1 thing needs Ben."))
        self.assertNotIn("summaryOther", block)
        written["summaryAll"] = "s" * 700
        self.write(written)
        self.assertEqual(len(render.read_needs_block(self.state)["summaryAll"]), render.NEEDS_TEXT)

    def test_an_unshared_list_draws_no_stamp_wording_or_second_sentence(self) -> None:
        item = {"holding": True, "source": "s", "text": "t", "clears": "c", "kind": "stopped", "who": "lead",
                "said": {"headline": "h", "why": "w", "clears": "c", "who": "The lead"}}
        written = self.listed([item])
        written["summary"] = "1 thing needs the lead, and it's holding up the finish."
        self.write(written)
        block = render.read_needs_block(self.state)
        self.assertEqual(set(block), {"running", "at", "staleAfter", "items", "summary"})
        self.assertEqual(set(block["items"][0]), {"holding", "source", "text", "clears", "kind", "who", "said"})

    def test_a_tracker_lag_on_a_shared_list_drops_both_sentences_rather_than_reword_them(self) -> None:
        """A shared list's sentences name seats, which only the pass can say: a tracker lag that stops holding takes
        both away, as when the table can't say one, rather than say them again in the unshared form."""
        lag = {"holding": True, "source": "tracker publisher", "text": "behind", "clears": "c", "kind": "trackerLag",
               "who": "lead", "scope": "delivery", "seat": "s-aaaaaaaaaaaa"}
        blocked = {"holding": True, "source": "lane-2's state", "text": "blocked", "clears": "c", "kind": "laneBlocked",
                   "who": "lead", "scope": "lane:lane-2", "seat": "s-aaaaaaaaaaaa"}
        for marked in ("summaryAll", "scope"):
            with self.subTest(marked=marked):
                items = [dict(lag), dict(blocked)]
                written = self.listed(items)
                written["summary"] = "2 things need the lead, and both are holding up the finish."
                if marked == "summaryAll":
                    written["summaryAll"] = "2 things need Ama's lead, and both are holding up the finish."
                    for each in items:
                        each.pop("scope")
                else:
                    # The scope alone marks the list shared: an item whose seat the pass couldn't resolve has none.
                    for each in items:
                        each.pop("seat")
                self.write(written)
                block = render.read_needs_block(self.state)
                self.assertNotIn("summary", block)
                self.assertNotIn("summaryAll", block)
                self.assertEqual([row["holding"] for row in block["items"]], [False, True])
        # Without a tracker lag, a shared list keeps both sentences as the pass wrote them.
        written = self.listed([blocked])
        written.update(summary="1 thing needs the lead.", summaryAll="1 thing needs Ama's lead.")
        self.write(written)
        block = render.read_needs_block(self.state)
        self.assertEqual((block["summary"], block["summaryAll"]), ("1 thing needs the lead.", "1 thing needs Ama's lead."))

    def test_a_tracker_lag_keeps_its_row_and_stops_claiming_to_hold_up_the_finish(self) -> None:
        lag = {"holding": True, "source": "tracker publisher", "text": "behind", "clears": "c", "kind": "trackerLag", "who": "lead"}
        blocked = {"holding": True, "source": "lane-2's state", "text": "blocked", "clears": "c", "kind": "laneBlocked", "who": "lead"}
        asks = {"holding": False, "source": "acceptance", "text": "drafts", "clears": "c", "kind": "drafts", "who": "operator"}
        cases = [([lag], "1 thing needs the lead. Nothing is holding up the finish.", [False]),
                 ([lag, blocked], "2 things need the lead, and 1 of them is holding up the finish.", [False, True]),
                 ([asks, lag], "1 thing needs you and 1 thing needs the lead. Nothing is holding up the finish.", [False, False])]
        for items, summary, holding in cases:
            with self.subTest(summary=summary):
                written = self.listed(items)
                written["summary"] = "the supervisor's own sentence, and it's holding up the finish."
                self.write(written)
                block = render.read_needs_block(self.state)
                self.assertEqual(block["summary"], summary)
                self.assertEqual([row["holding"] for row in block["items"]], holding)
        # A list with no tracker lag keeps the supervisor's sentence as it wrote it.
        written = self.listed([blocked])
        written["summary"] = "1 thing needs the lead, and it's holding up the finish."
        self.write(written)
        self.assertEqual(render.read_needs_block(self.state)["summary"], written["summary"])
        # When the table can't say the sentence again, the list goes without one rather than keep the claim.
        written = self.listed([lag])
        written["summary"] = "1 thing needs the lead, and it's holding up the finish."
        self.write(written)
        with mock.patch.object(render.review_state, "load_wait_words", side_effect=OSError("gone")):
            block = render.read_needs_block(self.state)
        self.assertNotIn("summary", block)
        self.assertEqual(block["items"][0]["holding"], False)

    def test_a_stopped_list_needs_no_stale_after(self) -> None:
        written = self.listed([], running=False)
        del written["staleAfter"]
        self.write(written)
        self.assertEqual(render.read_needs_block(self.state), {"running": False, "at": "2026-01-01T00:00:00Z", "items": []})

    def test_a_symlink_an_oversized_file_or_one_bad_item_is_unreadable(self) -> None:
        elsewhere = self.state / "elsewhere.json"
        elsewhere.write_text(json.dumps(self.listed([])))
        (self.state / render.NEEDS_FILE).symlink_to(elsewhere)
        self.assertEqual(render.read_needs_block(self.state), {"unreadable": True})
        (self.state / render.NEEDS_FILE).unlink()
        # A list that is valid in every way but its size.
        padded = self.listed([{"holding": True, "source": "s", "text": "t" * render.NEEDS_LIMIT_BYTES, "clears": "c"}])
        self.write(padded)
        self.assertGreater((self.state / render.NEEDS_FILE).stat().st_size, render.NEEDS_LIMIT_BYTES)
        self.assertEqual(render.read_needs_block(self.state), {"unreadable": True})
        padded["items"][0]["text"] = "t"
        self.write(padded)
        self.assertEqual(render.read_needs_block(self.state)["items"][0]["text"], "t")
        for bad in ({"holding": True, "source": "s", "text": "t"}, {"holding": 1, "source": "s", "text": "t", "clears": "c"}):
            with self.subTest(bad=bad):
                self.write(self.listed([bad]))
                self.assertEqual(render.read_needs_block(self.state), {"unreadable": True})

SEAT_A, SEAT_B = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb"


def shared_record(key: str = "SHOP-90") -> dict:
    """A record two seats share: Ama's and Ben's."""
    return {"state": {"meta": {"collab": {"key": key, "seats": {
        SEAT_A: {"label": "Ama", "admitted": True, "approver": True},
        SEAT_B: {"label": "Ben", "admitted": True, "approver": True}}}}, "planned": [], "queue": []}, "journal": []}


class SuiteProgressBlockTests(unittest.TestCase):
    """The renderer's read of a running lead-suite's suite-progress.json: only while it is the running suite's own, cut
    to what the page draws."""

    HEAD = "0123456789abcdef0123456789abcdef01234567"

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.state = Path(holder.name)

    def running(self, *kinds: str, head: str = HEAD) -> dict:
        return {"journal": [{"id": n, "kind": kind, "data": {"head": head, "result": "failed"}}
                            for n, kind in enumerate(kinds, 1)]}

    def write(self, **changes) -> dict:
        written = {"version": "suite-progress/1", "commit": self.HEAD, "units": {"done": 2, "total": 3}, "passed": 41,
                   "final": False, "found": {"failures": [{"id": "tests.a.B.test_c", "message": "m" * 700,
                                                           "log": "/state/suite-progress.json.logs/2.log",
                                                           "where": {"file": "tests/a.py", "line": 3}}],
                                             "totals": {"ran": 42, "failed": 1, "skipped": 0}}, **changes}
        (self.state / render.SUITE_PROGRESS_FILE).write_text(json.dumps(written))
        return written

    def test_the_running_suite_s_progress_is_read_cut_to_what_the_page_draws(self) -> None:
        self.write()
        read = render.read_suite_block(self.state, self.running("integration.suite.started"))
        self.assertEqual({key: read[key] for key in ("version", "commit", "units", "passed", "final")},
                         {"version": "suite-progress/1", "commit": self.HEAD, "units": {"done": 2, "total": 3},
                          "passed": 41, "final": False})
        [failure] = read["found"]["failures"]
        self.assertEqual(sorted(failure), ["id", "log", "message"])
        self.assertEqual(len(failure["message"]), render.SUITE_TEXT)
        self.assertEqual(read["found"]["totals"], {"ran": 42, "failed": 1, "skipped": 0})
        # Failures past the listed ones are counted.
        many = [{"id": f"t.{n}", "message": "x"} for n in range(render.SUITE_FAILURES + 2)]
        self.write(found={"failures": many, "more": 3})
        found = render.read_suite_block(self.state, self.running("integration.suite.started"))["found"]
        self.assertEqual((len(found["failures"]), found["more"]), (render.SUITE_FAILURES, 5))
        # The local page embeds it as its own block, and leaves the block out when there is none.
        document = {"state": {}, **self.running("integration.suite.started")}
        page = render.render_line_map(document, {}, config(), theme_key="k", history=None, suite={"commit": self.HEAD})
        self.assertEqual(block(page, "delivery-suite"), {"commit": self.HEAD})
        self.assertNotIn('id="delivery-suite"', render.render_line_map(document, {}, config(), theme_key="k", history=None))

    def test_a_record_that_isn_t_the_running_suite_s_is_not_read(self) -> None:
        started = self.running("integration.suite.started")
        self.assertIsNone(render.read_suite_block(self.state, started), "no file")
        for changes in ({"commit": "f" * 40}, {"final": True}, {"final": True, "stopped": True},
                        {"version": "suite-progress/2"}):
            with self.subTest(changes=changes):
                self.write(**changes)
                self.assertIsNone(render.read_suite_block(self.state, started))
        self.write()
        # No run going: none started, one that has ended (stopped part way or not), or the last start at another head.
        for document in ({"journal": []}, self.running("integration.suite.started", "integration.suite"),
                         self.running("integration.suite.started", head="e" * 40)):
            with self.subTest(document=document):
                self.assertIsNone(render.read_suite_block(self.state, document))
        (self.state / render.SUITE_PROGRESS_FILE).write_text("{not json")
        self.assertIsNone(render.read_suite_block(self.state, started))

    def test_a_run_started_after_an_earlier_one_ended_is_read(self) -> None:
        self.write()
        document = {"journal": [{"id": 1, "kind": "integration.suite.started", "data": {"head": "e" * 40}},
                                {"id": 2, "kind": "integration.suite", "data": {"head": "e" * 40, "result": "failed"}},
                                {"id": 3, "kind": "integration.suite.started", "data": {"head": self.HEAD}}]}
        self.assertEqual(render.read_suite_block(self.state, document)["commit"], self.HEAD)

    def test_the_line_map_page_carries_the_running_suite_s_progress_and_drops_it_once_final(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        repository = Repository(Path(holder.name), {"spec": views_common.CONFIG_SPEC})
        self.state = repository.root / "state"
        self.state.mkdir()
        document = {"state": {}, **self.running("integration.suite.started")}
        self.write()
        page = repository.render(document).stdout.decode()
        self.assertEqual((block(page, "delivery-suite")["commit"], block(page, "delivery-suite")["units"]),
                         (self.HEAD, {"done": 2, "total": 3}))
        self.write(final=True)
        self.assertIsNone(block(repository.render(document).stdout.decode(), "delivery-suite"))


class LaneRunBlockTests(unittest.TestCase):
    """The renderer's read of the file a lane's run keeps beside the record: the story's latest unanswered start names it,
    and only its counts, results, check in hand, wait and times are kept. The file is the run's own writer's."""

    FIXTURE = ROOT / "tests" / "delivery_views_page" / "lane-run-file.json"

    def setUp(self) -> None:
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = json.loads(self.FIXTURE.read_text())

    def write(self, story: str = "E1", **changes) -> None:
        (self.state / "lane-runs").mkdir(exist_ok=True)
        (self.state / "lane-runs" / f"{story}.json").write_text(json.dumps({**self.file, **changes}))

    def started(self, *more: dict, run: str | None = None, story: str = "E1") -> dict:
        return {"journal": [{"id": 1, "kind": "lane.run.started", "lane": "lane-3", "subject": story,
                             "data": {"run": run or self.file["run"], "kind": "check", "head": self.file["head"], "total": 5}}, *more]}

    def test_the_pages_fixture_is_what_the_runs_own_writer_writes(self) -> None:
        scripts = str(ROOT / "skills" / "orchestrate-work" / "scripts")
        sys.path.insert(0, scripts)
        self.addCleanup(sys.path.remove, scripts)
        import merge_queue as queue
        path = self.state / "lane-runs" / "E1.json"
        run = queue.RunProgress.begin(path, story="E1", kind="check", head=self.file["head"], total=5, pid=41712,
                                      pidStarted="Fri Oct 30 11:00:00 2026")
        for result in self.file["results"]:
            failing = result.get("failing", [])
            run.ended({"check": result["check"], "result": result["result"], "seconds": result["seconds"], "log": "/planted/log",
                       **({"failures": failing, "more": result["more"]} if failing else {})})
        run.write(advanced=True, preparing=False, check=self.file["check"])
        written = json.loads(path.read_text())
        moving = ("run", "startedAt", "advancedAt")
        self.assertEqual({**written, **{name: self.file[name] for name in moving}}, self.file)
        block = render.read_lane_runs_block(self.state, self.started(run=written["run"]))["E1"]
        self.assertEqual((block["done"], block["total"]), (written["done"], written["total"]))
        self.assertEqual(block["results"], self.file["results"])

    def test_a_runs_block_holds_what_a_page_draws_and_nothing_of_the_process(self) -> None:
        self.write(output="/planted/log", results=[{**self.file["results"][1], "log": "/planted/log",
                                                    "failing": [f"t.{n}" for n in range(12)] + ["x" * 700]}, {"check": "odd"}, "odd"],
                   waiting={"check": "tests.test_cart", "slots": 2, "since": "2026-10-30T11:55:00Z"})
        block = render.read_lane_runs_block(self.state, self.started())
        self.assertEqual(block, {"E1": {
            "run": self.file["run"], "total": 5, "done": 3, "preparing": False, "startedAt": self.file["startedAt"],
            "advancedAt": self.file["advancedAt"], "check": self.file["check"],
            "waiting": {"check": "tests.test_cart", "since": "2026-10-30T11:55:00Z"},
            "results": [{"check": "tests.test_pay", "result": "failed", "seconds": 61.5, "failing": [f"t.{n}" for n in range(10)], "more": 6}]}})

    def test_a_file_that_isn_t_an_open_run_s_is_not_read(self) -> None:
        self.assertIsNone(render.read_lane_runs_block(self.state, self.started()), "no folder")
        self.write()
        end = {"id": 2, "kind": "lane.run.finished", "lane": "lane-3", "subject": "E1", "answers": [1], "data": {}}
        later = {**self.started(run="other")["journal"][0], "id": 3}
        for name, document in (("no entry", {"journal": []}), ("answered", self.started(end)), ("another run", self.started(run="other")),
                               ("a later run on another seat", self.started(later)), ("no journal", {})):
            with self.subTest(name):
                self.assertIsNone(render.read_lane_runs_block(self.state, document))
        for name, changes in (("version", {"version": "lane-run/2"}), ("counts", {"done": "3"}), ("run", {"run": 7})):
            with self.subTest(name):
                self.write(**changes)
                self.assertIsNone(render.read_lane_runs_block(self.state, self.started()))
        path = self.state / "lane-runs" / "E1.json"
        path.write_text("{half")
        self.assertIsNone(render.read_lane_runs_block(self.state, self.started()))
        path.unlink()
        self.write("elsewhere")
        path.symlink_to(self.state / "lane-runs" / "elsewhere.json")
        self.assertIsNone(render.read_lane_runs_block(self.state, self.started()), "a link")
        self.assertIsNone(render.read_lane_runs_block(self.state / "x", self.started(story="../state/lane-runs/elsewhere")), "a path for a story")

    def test_what_a_run_s_file_may_hold_is_bounded_as_the_hosted_schemas_bound_it(self) -> None:
        self.write(results=[{"check": f"c{n}", "result": "passed", "partial": n == 0} for n in range(401)], advancedAt="soon")
        block = render.read_lane_runs_block(self.state, self.started())["E1"]
        self.assertEqual((len(block["results"]), block["results"][:2], "advancedAt" in block),
                         (400, [{"check": "c0", "result": "passed", "partial": True}, {"check": "c1", "result": "passed"}], False))
        self.write(padding="x" * render.program_state.LANE_RUN_LIMIT_BYTES)
        self.assertIsNone(render.read_lane_runs_block(self.state, self.started()))
        entries = [{**self.started(story=f"E{n}")["journal"][0], "id": n + 1} for n in range(21)]
        journal = self.state / "journal.jsonl"
        journal.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
        self.assertEqual([run["story"] for run in render.member_runs(self.state)], [f"E{n}" for n in range(20)])
        with journal.open("a") as file:
            file.write(json.dumps({"id": 22, "kind": "delivery.closed", "data": {}}) + "\n")
        self.assertEqual(render.member_runs(self.state), [])


class MachineBlockTests(unittest.TestCase):
    """The machine the line map draws: the ledger, read through orchestrate-work's own reading of it and cut to what the
    page draws. The full reading is the page tests' fixture, so what they draw is what a real ledger gives."""

    FIXTURE = ROOT / "tests" / "delivery_views_page" / "machine-block.json"
    NOW = 1_800_000_000.0

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "machine"
        self.enterContext(mock.patch.dict(os.environ, {"AGENT_SKILLS_MACHINE_DIR": str(self.folder)}))
        self.state = self.root / "state"
        self.state.mkdir()
        self.views = render.state_views()
        self.at = [self.NOW]
        self.ledger = self.views._machine_module().Ledger(self.folder, clock=lambda: self.at[0], stderr=io.StringIO())

    def claim(self, label: str, minutes: float, slots: int, usual: float | None = None, **options) -> object:
        """A claim made so many minutes before now, whose kind usually takes `usual` minutes."""
        self.at[0] = self.NOW - minutes * 60
        if usual is not None:
            measured = self.views._machine_module().Measured(0, usual * 60, None, "passed")
            self.ledger.record_cost("/work/shop/.git", "run", label, measured)
        claim = self.ledger.request("run", label, label=label, slots=slots, repository="/work/shop/.git", **options)
        self.addCleanup(claim.release)
        return claim

    def filled(self) -> None:
        self.ledger.set_capacity(10, "a test's own ledger")
        for number in range(1, 8):
            if number == 6:
                continue
            self.claim(f"forced-{number}", 480 - 60 * number, 1, delivery="APP-10",
                       now_why=f"reason {number}").release()
            if number == 5:
                # One a person let in by hand, past a run that holds the line.
                holding = self.claim("holding", 121, 10)
                by_hand = self.claim("forced-6", 120, 1, delivery="APP-10")
                self.ledger.admit(by_hand.id, "reason 6")
                holding.release()
                by_hand.release()
        self.claim("APP-14-load", 82, 6, delivery="APP-10", story="APP-14b")
        self.claim("Merge APP-25", 40, 3, usual=60, delivery="APP-20")
        self.claim("14-ev", 39, 1, usual=45)
        self.claim("Checks for APP-21", 26, 2, delivery="APP-20")
        self.claim("Merge APP-15 and APP-16", 25, 4, delivery="APP-10")
        self.claim("Base timing for APP-17", 6, 4, delivery="APP-10", exclusive=True)
        self.at[0] = self.NOW

    PRESSURE = {"cores": 10, "load5": 26.04, "diskFreeBytes": 9, "swapUsedBytes": 21 * 2**30}

    def read(self, pressure: dict | None = None) -> dict | None:
        with mock.patch.object(self.views, "machine_reading", return_value=pressure or self.PRESSURE), \
                mock.patch.object(self.views, "_machine_name", return_value="Olorin"):
            block = render.read_machine_block(self.state)
        if block is not None and "unavailable" not in block:
            read_at = datetime.datetime.fromisoformat(block["readAt"].replace("Z", "+00:00")).timestamp()
            self.assertLess(abs(time.time() - read_at), 60)
            block["readAt"] = "2027-01-15T08:00:00Z"
        return block

    def test_a_full_ledger_is_cut_to_what_the_page_draws(self) -> None:
        self.filled()
        (self.state / "lead-wait.json").write_text(json.dumps({
            "pid": os.getpid(), "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "limits": {"loadMultiple": 2.0, "swapGrowthBytes": 4 * 2**30, "swapBaselineBytes": 14 * 2**30}}))
        read = self.read()
        self.assertEqual(read, json.loads(self.FIXTURE.read_text(encoding="utf-8")))
        self.assertEqual([entry["why"] for entry in read["overrides"]], [f"reason {n}" for n in range(3, 8)])
        self.assertEqual([entry["how"] for entry in read["overrides"]], ["now", "now", "now", "admit", "now"])
        # No path, pid or id of the ledger's reaches the page.
        self.assertNotIn("/work", json.dumps(read))
        self.assertNotIn(str(os.getpid()), json.dumps(read))

    def owned(self, name: str = "shop", **meta) -> tuple[Path, str]:
        """A delivery's record inside a repository of its own, and the repository as its claims name it."""
        root = self.root / name
        root.mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        quieten(root)
        state = root / "state"
        state.mkdir()
        (state / "state.json").write_text(json.dumps({"meta": {"headline": "Pay twice", "trackerParent": "APP-10", **meta},
                                                      "queue": [], "planned": []}), encoding="utf-8")
        return state, str((root / ".git").resolve())

    def test_a_claim_of_this_repository_and_delivery_says_so_by_key_or_headline_with_every_story_it_lands(self) -> None:
        self.state, repository = self.owned()
        self.at[0] = self.NOW
        for label, owner, names in (("check", repository, {"delivery": "APP-10", "story": "APP-14"}),
                                    ("turn", repository, {"delivery": "Pay twice", "stories": ["APP-15", "APP-16"]}),
                                    ("by folder", repository, {"delivery": "state", "story": "APP-14"}),
                                    ("another delivery", repository, {"delivery": "APP-20", "story": "APP-14"}),
                                    ("no delivery", repository, {"story": "APP-14"}),
                                    ("another repository", "/work/shop/.git", {"delivery": "APP-10", "story": "APP-14"}),
                                    ("no repository", None, {"delivery": "APP-10", "story": "APP-14"})):
            self.addCleanup(self.ledger.request("run", label, label=label, slots=1, repository=owner, **names).release)
        read = self.read()
        said = {claim["label"]: (claim.get("ours"), claim["story"], claim.get("stories")) for claim in read["running"] + read["waiting"]}
        self.assertEqual(said, {"check": (True, "APP-14", None), "turn": (True, None, ["APP-15", "APP-16"]), "by folder": (True, "APP-14", None),
                                "another delivery": (None, "APP-14", None), "no delivery": (None, "APP-14", None),
                                "another repository": (None, "APP-14", None), "no repository": (None, "APP-14", None)})
        # A record that names nothing owns no claim, one with no delivery included.
        (self.state / "state.json").write_text("{", encoding="utf-8")
        self.assertFalse([claim for claim in self.read()["running"] if "ours" in claim])
        # One kept outside any repository can't tell a claim that names none from its own.
        self.state = self.root / "state"
        (self.state / "state.json").write_text(json.dumps({"meta": {"trackerParent": "APP-10"}}), encoding="utf-8")
        self.assertFalse([claim for claim in self.read()["running"] if "ours" in claim])

    def test_a_record_s_repository_is_the_one_its_claims_name_and_reading_it_starts_no_process(self) -> None:
        state, repository = self.owned()
        root, tree = state.parent, self.root / "tree"
        for argv in (["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"],
                     ["worktree", "add", "-q", str(tree)]):
            subprocess.run(["git", "-C", str(root), *argv], check=True, capture_output=True)
        (tree / "deep").mkdir()
        subprocess.run(["git", "-C", str(root), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(tree), "kept"],
                       check=True, capture_output=True)
        (self.root / "broken").mkdir()
        (self.root / "broken" / ".git").write_text("not a gitdir line", encoding="utf-8")
        identity = self.views._machine_module().repository_identity
        folders = (state, tree, tree / "deep", root / "kept", self.root, self.root / "broken")
        said = [identity(folder) for folder in folders]
        self.assertEqual(said, [repository, repository, repository, str(Path(repository) / "modules" / "kept"), None, None])
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process was started")):
            self.assertEqual([render._repository(folder) for folder in folders], said)

    def test_the_hub_s_block_is_one_reading_for_all_its_members_with_the_nearest_limits_a_live_wait_reports(self) -> None:
        one, repository = self.owned("one")
        two, _ = self.owned("two", trackerParent="APP-20", headline="Refund once")
        archive, archived = self.owned("three", trackerParent="APP-30", headline="Closed")
        # Each reports one of the nearest, so neither the first nor the last to be read decides both.
        for state, multiple, baseline in ((one, 2.0, 3), (two, 3.0, 2)):
            (state / "lead-wait.json").write_text(json.dumps({
                "pid": os.getpid(), "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "limits": {"loadMultiple": multiple, "swapGrowthBytes": 4 * 2**30, "swapBaselineBytes": baseline * 2**30}}))
        self.at[0] = self.NOW
        for owner, delivery in ((repository, "APP-10"), (str((self.root / "two" / ".git").resolve()), "Refund once"),
                                (repository, "Refund once"), (archived, "APP-30")):
            self.at[0] += 1
            self.addCleanup(self.ledger.request("run", f"{delivery} {owner}", slots=1, repository=owner, delivery=delivery).release)
        doc = {"program": {"state": "Underway"}, "lines": [
            {"found": {"source": "record", "path": str(one)}}, {"found": {"source": "record", "path": str(two)}},
            {"found": {"source": "archive", "path": str(archive)}}, {"found": {"source": "none"}}]}
        with mock.patch.object(self.views, "machine_reading", return_value=self.PRESSURE), \
                mock.patch.object(self.views, "_machine_name", return_value="Olorin"), \
                mock.patch.object(self.views, "machine_view", wraps=self.views.machine_view) as reading:
            hub = render.program_machine(doc)
            self.assertEqual(reading.call_count, 1, "one reading, however many members")
            alone = render.read_machine_block(one)
            self.assertIsNone(render.program_machine({**doc, "program": {"state": "Complete"}}))
        self.assertEqual([claim.get("ours") for claim in hub["running"]], [True, True, None, None])
        self.assertEqual(hub["limits"], {"load": 20.0, "swapBytes": 6 * 2**30})
        # The same panel as the line map's: only whose limits and claims are its own differ.
        plain = lambda read: {**read, "limits": None, "readAt": None, "running": [{**claim, "ours": None} for claim in read["running"]]}
        self.assertEqual(plain(hub), plain(alone))

    def test_an_empty_ledger_gives_no_block_and_an_unreadable_one_says_why(self) -> None:
        self.assertIsNone(self.read(), "no ledger")
        self.assertFalse(self.folder.exists())
        self.ledger.request("run", "gone", slots=1).release()
        self.assertIsNone(self.read(), "an empty ledger")
        self.claim("held", 1, 1)
        with self.ledger.locked():
            self.assertEqual(self.read(), {"name": "Olorin", "unavailable": self.views.LEDGER_BUSY})

    def test_a_line_map_drawn_while_the_ledger_was_held_is_known_for_one(self) -> None:
        # The live view draws such a page again once its pace allows, so it must read the page this renderer writes.
        self.claim("held", 1, 1)
        with self.ledger.locked():
            busy = self.read()
        view = self.views.LiveView(self.state, {"renderers": [
            {"id": "line-map", "argv": ["python3"], "output": "line-map.html"}]})
        document = {"state": {}, "journal": [{"id": 1, "kind": "decision.recorded", "text": json.dumps(busy)}]}
        config = views_common.validate_config({"spec": views_common.CONFIG_SPEC})
        for machine, known in ((busy, True), (self.read(), False), (None, False)):
            page = render.render_line_map(document, {}, config, theme_key="t", history=None, machine=machine)
            self.assertIn(self.views.LEDGER_BUSY, page)
            (self.state / "line-map.html").write_text(page, encoding="utf-8")
            self.assertIs(view.drew_a_busy_ledger(), known)

    def test_what_a_claim_says_is_bounded_and_a_claim_that_can_t_be_read_is_still_drawn(self) -> None:
        self.claim("x" * 900, 1, 1, now_why="y" * 900)
        (self.folder / "claims" / "broken.json").write_text('{"slots": 3', encoding="utf-8")
        with self.views.file_lock(self.folder / "claims" / "broken.json"):
            read = self.read({"cores": None, "load5": None, "diskFreeBytes": None, "swapUsedBytes": None})
        broken, long = sorted(read["running"], key=lambda claim: claim["slots"], reverse=True)
        self.assertEqual((broken["label"], broken["slots"], broken["startedAt"], broken["expectedEnd"]),
                         ("unreadable claim broken", 3, None, None))
        self.assertEqual((len(long["label"]), len(read["overrides"][0]["why"])), (render.MACHINE_TEXT, render.MACHINE_TEXT))
        self.assertEqual((read["load"], read["cores"], read["swapUsedBytes"], read["limits"]), (None, None, None, None))

    def test_the_page_carries_the_block_and_no_block_changes_no_byte_of_it(self) -> None:
        (self.root / "shop").mkdir()
        repository = Repository(self.root / "shop", {"spec": views_common.CONFIG_SPEC})
        document = {"state": {}, "journal": []}
        plain = repository.render(document).stdout.decode()
        self.assertNotIn('id="delivery-machine"', plain)
        claim = self.claim("suite </script>", 1, 1, delivery="APP-10")
        drawn = repository.render(document).stdout.decode()
        self.assertEqual([each["label"] for each in block(drawn, "delivery-machine")["running"]], ["suite </script>"])
        claim.release()
        self.assertEqual(repository.render(document).stdout.decode(), plain)


class ViewerSeatTests(unittest.TestCase):
    """The local page is drawn for this checkout's seat on a shared record, and for nobody on any other record: the
    seat is embedded on its own, never in the cut the hosted page shares."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.state = self.root / "state"

    def seated(self, seat: str, key: str = "SHOP-90") -> None:
        if not (self.root / ".git").is_dir():
            subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
            quieten(self.root)
        self.state.mkdir(exist_ok=True)
        subprocess.run(["git", "config", "--local", f"agent-skills.seat.{key}", seat], cwd=self.root, check=True)

    def test_a_shared_record_is_drawn_for_this_checkouts_seat(self) -> None:
        repository = Repository(self.root, {"spec": views_common.CONFIG_SPEC})
        self.seated(SEAT_B)
        self.assertEqual(render.viewer_seat(self.state, shared_record()), SEAT_B)
        result = repository.render(shared_record())
        self.assertEqual(result.returncode, 0, result.stderr)
        page = result.stdout.decode("utf-8")
        self.assertEqual(block(page, "delivery-viewer"), {"seat": SEAT_B})
        # The seat is the page's own: the shared cut's blocks carry none of it.
        self.assertNotIn(SEAT_B, json.dumps(block(page, "delivery-view")))

    def test_an_unshared_record_is_drawn_for_nobody_even_where_the_checkout_holds_a_seat(self) -> None:
        unshared = shared_record()
        del unshared["state"]["meta"]["collab"]
        with mock.patch.object(render.review_state, "local_seat", return_value=SEAT_A) as local:
            self.assertIsNone(render.viewer_seat(self.state, unshared))
            self.assertIsNone(render.viewer_seat(self.state, {"state": {"meta": {"collab": "SHOP-90"}}}))
            self.assertIsNone(render.viewer_seat(self.state, {"state": []}))
        local.assert_not_called()
        page = render.render_line_map(unshared, {}, config(), theme_key="k", history=None)
        self.assertNotIn('id="delivery-viewer"', page)
        self.assertEqual(page, render.render_line_map(unshared, {}, config(), theme_key="k", history=None, viewer=None))

    def test_a_seat_the_record_doesnt_hold_or_no_seat_at_all_is_nobody(self) -> None:
        self.assertIsNone(render.viewer_seat(self.state, shared_record()), "no checkout at all")
        self.seated("s-cccccccccccc")
        self.assertIsNone(render.viewer_seat(self.state, shared_record()))
        self.seated(SEAT_A, key="SHOP-91")
        self.assertIsNone(render.viewer_seat(self.state, shared_record()), "a seat on another record")
        self.assertEqual(render.viewer_seat(self.state, shared_record("SHOP-91")), SEAT_A)
        # A malformed collab member, in a checkout seated for its key, draws for nobody rather than raising.
        for collab in ({"key": "SHOP-91"}, {"key": "SHOP-91", "seats": [SEAT_A]},
                       {"key": ["SHOP-91"], "seats": {SEAT_A: {}}}, {"key": None, "seats": {SEAT_A: {}}}):
            with self.subTest(collab=collab):
                self.assertIsNone(render.viewer_seat(self.state, {"state": {"meta": {"collab": collab}}}))


class LeftOpenTests(unittest.TestCase):
    """What a closed delivery left open, from its record and in the table's words: each stopped piece, the base when its
    last word is a break, and each source's report. An open delivery, or a closed one that left nothing open, has none."""

    def record(self, *kinds: str) -> dict:
        journal = [{"id": n, "at": f"2026-01-01T00:0{n}:00Z", "kind": kind, "lane": None, "subject": None, "data": {}}
                   for n, kind in enumerate(kinds, 1)]
        return {"state": {"meta": {}, "lanes": [], "planned": [], "queue": [
            {"subject": "APP-1", "lane": "lane-1", "stage": "stopped", "checks": [{"id": "e2e", "title": "end to end", "state": "failed"}]},
            {"subject": "APP-2", "lane": "lane-1", "stage": "merged", "checks": []}]}, "journal": journal}

    def test_a_closed_delivery_names_what_it_left_open_in_the_tables_words(self) -> None:
        document = self.record("delivery.closed")
        document["state"]["meta"]["sourceReports"] = [{"subject": "APP-3", "note": "its ticket moved"}]
        self.assertEqual(render.left_open(document), {"heading": "Left open at close", "rows": [
            {"kind": "stopped", "subject": "APP-1", "lane": "lane-1", "state": "stopped",
             "said": {"headline": "APP-1 was stopped", "why": "end to end failed"}},
            {"kind": "report", "said": {"headline": "A report for the lead on APP-3", "why": "its ticket moved"}}]})
        broken = self.record("base.broken", "delivery.closed")
        broken["journal"][0]["data"] = {"source": "queue", "detail": "Main is red"}
        self.assertEqual([row["said"]["headline"] for row in render.left_open(broken)["rows"]],
                         ["APP-1 was stopped", "The main line is broken"])
        self.assertEqual([row["kind"] for row in render.left_open(self.record("base.broken", "base.repaired", "delivery.closed"))["rows"]],
                         ["stopped"])

    def test_an_open_or_reopened_delivery_and_one_that_left_nothing_open_have_none(self) -> None:
        self.assertIsNone(render.left_open(self.record()))
        for reopening in ("lane.assigned", "candidate.handed", "check.started"):
            self.assertIsNone(render.left_open(self.record("delivery.closed", reopening)), reopening)
        quiet = self.record("delivery.closed")
        quiet["state"]["queue"] = []
        self.assertIsNone(render.left_open(quiet))
        self.assertIsNone(render.left_open({"journal": [{"kind": "delivery.closed"}]}))


STORIES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "delivery-views" / "story"
NARRATED = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "narrator"
# The narrator's journals whose stories the page's tests draw, each kept beside them as the narrator tells it.
# Each names only invented pieces, so the corpus keeps no ticket id.
STORY_NAMES = ("standing-break", "thread-at-story", "bookkeeping-run", "batch-of-three", "decision-on-a-break", "break-stops-a-piece")


def narrated(name: str) -> bytes:
    """A named journal's story, as the narrator tells it, in the bytes its fixture holds."""
    folder = NARRATED / name
    journal = [json.loads(line) for line in (folder / "journal.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    state = json.loads((folder / "state.json").read_text(encoding="utf-8")) if (folder / "state.json").is_file() else None
    plan = json.loads((folder / "plan.json").read_text(encoding="utf-8")) if (folder / "plan.json").is_file() else None
    story = render.narrator.narrate(journal, state=state, plan=plan)
    return (json.dumps(story, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


class StoryFixtureTests(unittest.TestCase):
    """The stories the page's tests draw are the narrator's, byte for byte, for named journals of its own."""

    def test_each_story_the_page_draws_is_the_narrators_for_its_journal(self) -> None:
        self.assertEqual(sorted(path.name for path in STORIES.glob("*.json")), sorted(f"{name}.json" for name in STORY_NAMES))
        for name in STORY_NAMES:
            with self.subTest(name=name):
                self.assertEqual((STORIES / f"{name}.json").read_bytes(), narrated(name),
                                 f"tests/fixtures/delivery-views/story/{name}.json is not the narrator's story; write it again from its journal")


if __name__ == "__main__":
    unittest.main()


# The runs page, read from the runtime's captured output (tests/fixtures/run-events/runs): each run's own runs show and runs view, changed only in
# its id and the hour it ran (tests/fixtures/delivery-views/runs/build.py).
RUNS_CASE = Path(__file__).resolve().parent / "fixtures" / "delivery-views" / "runs"
CAPTURED = json.loads((RUNS_CASE / "runs-commands.json").read_text(encoding="utf-8"))
ABSENT = {"spec": "delivery-state-absent/1"}
INSIDE_PLAN, AGENT = "run-open-execute-inside-plan-1", "run-open-waiting-on-an-agent-1"
REVIEW_AGAIN, EXECUTE_AGAIN = "run-open-review-entered-again-1", "run-open-execute-entered-again-1"
ENDED, LEFT_OPEN, PARTIAL = "run-ended-plan-then-execute-1", "run-displaced-then-partial-1", "run-displaced-then-partial-2"


class RunsPageTests(unittest.TestCase):
    """What `render.py runs` reads of every listed run, and the pages each view prints without a record."""

    # Its unavailable case waits on a read held past the render's deadline: bounded, but a real process.
    run_quietly = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        cls.runs = Runs(cls.root)
        cls.runs.answer(CAPTURED)
        document = {"state": {"queue": [{"subject": "V26-0001", "runId": ENDED}],
                              "planned": [{"subject": "PAY-101", "runId": AGENT}]}}
        cls.page = render.collect_run_page(document, config(cls.runs), cls.root, cls.root / "cache.json",
                                           time.monotonic() + FAR)
        cls.by_id = {entry["runId"]: entry for entry in cls.page["runs"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def test_the_fixture_is_the_captured_runtime_output_changed_only_in_ids_and_times(self) -> None:
        built = subprocess.run([sys.executable, "-B", str(RUNS_CASE / "build.py"), "--check"], capture_output=True)
        self.assertEqual(built.returncode, 0, "runs-commands.json differs from a rebuild of the captured runs")

    def test_the_payload_holds_every_captured_run_with_what_each_shows(self) -> None:
        self.assertEqual([entry["runId"] for entry in self.page["runs"]],
                         [INSIDE_PLAN, EXECUTE_AGAIN, REVIEW_AGAIN, AGENT, ENDED, LEFT_OPEN, PARTIAL])
        self.assertEqual(self.page["notes"], [])
        ended = self.by_id[ENDED]
        self.assertEqual((ended["section"], ended["stages"], ended["currentStage"], ended["waits"], ended["needsYou"]),
                         ("ended", ["plan", "execute", "review"], None, [], False))
        self.assertEqual(ended["gates"], [
            {"command": "scripts/validate-registry.py", "outcome": "pass", "durationMs": 4200},
            {"command": "scripts/run-tests.py", "outcome": "fail", "durationMs": 615000}])
        self.assertEqual(ended["decisions"], [{"fork": "the branch name", "choice": "claude/V26-0001, the repository's convention",
                                               "text": None, "why": None}])
        self.assertEqual(ended["blockers"], [{"code": "review.deferral-untracked",
                                              "summary": "One deferral has no tracked follow-up."}])
        self.assertEqual(ended["changeRequest"], "https://github.com/example/repository/pull/1")
        self.assertEqual(ended["result"], {"result": "complete", "unit": "subagent-tokens", "total": 152352, "coverage": "partial"})
        self.assertEqual([round_["round"] for round_ in ended["summary"]["roundDetail"]], [1])
        self.assertEqual((ended["ticket"], ended["piece"]), ("V26-0001", "V26-0001"))
        agent = self.by_id[AGENT]
        self.assertEqual(agent["piece"], "PAY-101")
        self.assertEqual((agent["stages"], agent["currentStage"], agent["activity"]["nextStep"]),
                         (["diagnose"], "diagnose", "Trace the failing assertion."))
        self.assertEqual(agent["waits"], [{"waitId": "reproduction", "waitingOn": "agent", "owner": "claude-code",
                                           "reason": "A subagent is reproducing the failure.",
                                           "nextAction": "Compare its observation with the prediction.",
                                           "since": "2026-11-20T05:00:00Z", "needsYou": False}])
        partial = self.by_id[PARTIAL]
        self.assertEqual((partial["section"], partial["result"]["result"], partial["displaces"]), ("ended", "partial", LEFT_OPEN))
        for entry in self.page["runs"]:
            self.assertNotIn("unavailable", entry)

    def test_the_open_execute_run_inside_plan_draws_three_stages_and_no_verify_or_lens(self) -> None:
        run = self.by_id[INSIDE_PLAN]
        # Its runtime prepare and verify phases and its lens attempt with phase review add no stage.
        self.assertEqual((run["stages"], run["currentStage"]), (["plan", "execute", "review"], "execute"))
        self.assertEqual(run["activity"], {"activityId": "execute-slice-2", "phase": "execute", "state": "running",
                                           "nextStep": "Fix the round's finding.", "at": "2026-11-20T08:00:02Z"})
        self.assertEqual([gate["command"] for gate in run["gates"]], ["scripts/validate-registry.py"])
        self.assertEqual([(wait["waitId"], wait["needsYou"]) for wait in run["waits"]], [("push-approval", True)])
        self.assertTrue(run["needsYou"])

    def test_a_stage_entered_again_is_current_and_still_drawn_once_in_first_entry_order(self) -> None:
        self.assertEqual((self.by_id[REVIEW_AGAIN]["stages"], self.by_id[REVIEW_AGAIN]["currentStage"]),
                         (["plan", "execute", "review"], "review"))
        self.assertEqual((self.by_id[EXECUTE_AGAIN]["stages"], self.by_id[EXECUTE_AGAIN]["currentStage"]),
                         (["plan", "execute", "review"], "execute"))

    def test_only_the_unresolved_human_wait_needs_you(self) -> None:
        # The ended run's human wait was resolved, and the agent wait is no one's to answer here.
        self.assertEqual([entry["runId"] for entry in self.page["runs"] if entry["needsYou"]], [INSIDE_PLAN])

    def test_a_displaced_run_is_listed_with_the_ended_runs_never_under_now(self) -> None:
        left = self.by_id[LEFT_OPEN]
        self.assertEqual((left["open"], left["section"], left["displacedBy"]), (True, "ended", PARTIAL))
        self.assertEqual([entry["runId"] for entry in self.page["runs"] if entry["section"] == "now"],
                         [INSIDE_PLAN, EXECUTE_AGAIN, REVIEW_AGAIN, AGENT])

    def test_a_run_whose_view_fails_or_passes_the_deadline_is_unavailable_and_the_others_render(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            runs = Runs(Path(folder))
            runs.answer({**CAPTURED, f"runs view {AGENT} --json": None, f"runs show {PARTIAL} --json": None,
                         f"runs view {REVIEW_AGAIN} --json": {"sleep": 30, "then": CAPTURED[f"runs view {REVIEW_AGAIN} --json"]}})
            page = render.collect_run_page(ABSENT, config(runs), Path(folder), Path(folder) / "cache.json", time.monotonic() + 5)
        shown = {entry["runId"]: entry for entry in page["runs"]}
        self.assertTrue(shown[AGENT]["unavailable"] and shown[REVIEW_AGAIN]["unavailable"] and shown[PARTIAL]["unavailable"])
        self.assertEqual((shown[AGENT]["section"], shown[REVIEW_AGAIN]["open"]), ("now", True))
        self.assertEqual(sorted(run_id for run_id, entry in shown.items() if not entry.get("unavailable")),
                         sorted([INSIDE_PLAN, EXECUTE_AGAIN, ENDED, LEFT_OPEN]))

    def test_a_run_that_grew_is_read_again_and_an_unchanged_one_comes_from_the_cache(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runs = Runs(root)
            runs.answer(CAPTURED)
            # The runs page's own cache, beside the line map's, which holds another shape.
            cache = views_common.runs_cache_path(root / "state").with_name("runs-page.json")
            render.collect_run_page(ABSENT, config(runs), root, cache, time.monotonic() + FAR)
            show = json.loads(CAPTURED[f"runs show {INSIDE_PLAN} --json"])
            show["events"].append({"seq": 17, "kind": "gate.reported", "at": "2026-11-20T08:00:03Z",
                                   "payload": {"command": "scripts/run-tests.py", "outcome": "pass", "durationMs": 2500}})
            listed = json.loads(CAPTURED["runs list --json"])
            for row in listed["runs"]:
                row["bytes"] += 200 if row["runId"] == INSIDE_PLAN else 0
            runs.answer({**CAPTURED, "runs list --json": json.dumps(listed), f"runs show {INSIDE_PLAN} --json": json.dumps(show)})
            again = {entry["runId"]: entry for entry in
                     render.collect_run_page(ABSENT, config(runs), root, cache, time.monotonic() + FAR)["runs"]}
            asked = runs.calls()
        self.assertEqual([gate["command"] for gate in again[INSIDE_PLAN]["gates"]],
                         ["scripts/validate-registry.py", "scripts/run-tests.py"])
        self.assertEqual(sorted(call for call in asked if not call.startswith("runs list")),
                         sorted([f"runs show {INSIDE_PLAN} --json", f"runs view {INSIDE_PLAN} --json"]))
        self.assertEqual(again[ENDED]["gates"], self.by_id[ENDED]["gates"])
        self.assertFalse(views_common.runs_cache_path(root / "state").exists())

    def test_over_the_budget_the_oldest_ended_runs_give_up_their_details_first(self) -> None:
        size = len(render.embed(self.page).encode("utf-8"))
        partial = len(render.embed(self.by_id[PARTIAL]).encode("utf-8"))
        # Room for all but part of the oldest ended run: it alone is cut.
        cut = render.run_page_within_budget(self.page, size - partial // 2)
        clipped = [entry["runId"] for entry in cut["runs"] if entry.get("clipped")]
        self.assertEqual(clipped, [PARTIAL])
        self.assertLessEqual(len(render.embed(cut).encode("utf-8")), size - partial // 2)
        everything = render.run_page_within_budget(self.page, 1)
        self.assertTrue(all(entry.get("clipped") for entry in everything["runs"]))
        self.assertEqual(render.run_page_within_budget(self.page), self.page)

    def runs_page(self, **given: object) -> str:
        return render.render_runs(self.page, config(self.runs), line_map="line-map.html", history=None, watched="watched",
                                  as_of="2026-11-20T10:00:00Z", own="runs.html", **given)

    def test_with_no_preview_the_runs_page_is_the_same_bytes_whatever_the_variable_says(self) -> None:
        page = self.runs_page()
        self.assertNotIn("previews", block(page, "delivery-run-page-view"))
        for given in (None, "", "[]", "not json", '{"live": "127.0.0.1:1"}', '[1, "x", {"plan": "p.md"}]',
                      '[{"live": "file:///etc/passwd", "plan": "p.md"}]', '[{"live": "127.0.0.1:1/x", "plan": "p.md"}]'):
            with self.subTest(given=given):
                self.assertEqual(render.plan_previews(given), [])
                self.assertEqual(self.runs_page(previews=render.plan_previews(given)), page)

    def test_each_named_preview_is_embedded_with_only_what_it_may_carry(self) -> None:
        named = [{"live": "127.0.0.1:4100", "plan": "docs/plans/a.md", "title": "Plan A",
                  "hosted": "https://views.example/d/" + "a" * 64, "extra": "dropped"},
                 # A hosted link that isn't https, and a title over the limit, are left out; the row stays.
                 {"live": "[::1]:4101", "plan": "b", "title": "t" * (render.PREVIEW_TEXT_LIMIT + 1),
                  "hosted": "http://views.example/d/b"},
                 # No plan, or no local link, is no row.
                 {"live": "127.0.0.1:4102"}, {"plan": "c"}]
        previews = render.plan_previews(json.dumps(named))
        self.assertEqual(previews, [{"live": "http://127.0.0.1:4100/", "plan": "docs/plans/a.md", "title": "Plan A",
                                     "hosted": "https://views.example/d/" + "a" * 64},
                                    {"live": "http://[::1]:4101/", "plan": "b"}])
        self.assertEqual(block(self.runs_page(previews=previews), "delivery-run-page-view")["previews"], previews)
        many = [{"live": f"127.0.0.1:{4000 + index}", "plan": f"p{index}"} for index in range(25)]
        self.assertEqual([row["plan"] for row in render.plan_previews(json.dumps(many))],
                         [f"p{index}" for index in range(render.PREVIEW_LIMIT)])

    def test_each_view_renders_from_the_absent_document(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            runs = Runs(Path(folder))
            runs.answer(CAPTURED)
            renderers = [{"id": name, "argv": ["python3", "-B", "render.py", name], "output": output, "timeoutSeconds": 30}
                         for name, output in (("line-map", "line-map.html"), ("history", "history.html"), ("runs", "runs.html"))]
            repository = Repository(Path(folder), {"spec": views_common.CONFIG_SPEC,
                                                   "runs": {"argv": runs.argv, "timeoutSeconds": 10}}, renderers)
            pages = {}
            for name in ("runs", "line-map", "history"):
                done = subprocess.run([sys.executable, "-B", str(render.__file__), name, "--config", ".agents/delivery-views.json",
                                       "--binding", ".agents/orchestration.json"], cwd=repository.root,
                                      input=json.dumps(ABSENT).encode("utf-8"), capture_output=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr)
                pages[name] = done.stdout.decode("utf-8")
            cached = sorted(path.name for path in (Path(folder) / "state" / ".cache" / "delivery-views").iterdir())
        # The runs page keeps its own cache: the line map's holds another shape.
        self.assertEqual(cached, ["runs-page.json"])
        listed = [entry["runId"] for entry in block(pages["runs"], "delivery-run-page")["runs"]]
        self.assertEqual(sorted(listed), sorted(self.by_id))
        for name in ("line-map", "history"):
            with self.subTest(view=name):
                self.assertIn("No delivery is under way.", pages[name])
                self.assertIn('href="runs.html"', pages[name])
                self.assertIn('<meta name="delivery-state-live">', pages[name])
                self.assertIsNone(block(pages[name], "delivery-state"))

    def test_a_lens_attempt_or_a_runtime_phase_never_reopens_a_stage(self) -> None:
        def observed(seq, activity, phase, state):
            return {"seq": seq, "kind": "activity.observed", "at": f"2026-11-20T09:00:0{seq}Z",
                    "payload": {"activityId": activity, "attemptId": f"{activity}-1", "phase": phase, "state": state}}
        exported = {"spec": "delivery-run-export/2", "runId": "run-1", "summary": {}, "readout": {}, "events": [
            observed(1, "stage-execute", "execute", "running"), observed(2, "stage-review", "review", "running"),
            observed(3, "stage-review", "review", "completed"),
            # After review exits: a lens attempt and a runtime verify, neither a stage.
            observed(4, "review-lens-outcome", "review", "running"), observed(5, "command-0002", "verify", "running")]}
        shown = render.run_of_events(exported)
        self.assertEqual((shown["stages"], shown["currentStage"]), (["execute", "review"], "execute"))
        self.assertEqual(shown["activity"]["activityId"], "command-0002")
        # Once the verify and the lens end, the run is doing what it did before them: execute, and its next step.
        events = exported["events"]
        events[0]["payload"]["nextStep"] = "Build it."
        events.extend([observed(6, "command-0002", "verify", "completed"), observed(7, "review-lens-outcome", "review", "completed")])
        self.assertEqual(render.run_of_events(exported)["activity"],
                         {"activityId": "stage-execute", "phase": "execute", "state": "running", "nextStep": "Build it.",
                          "at": "2026-11-20T09:00:01Z"})
        # A later state of the same activity that names no next step keeps the one it had.
        events.append(observed(8, "stage-execute", "execute", "waiting"))
        self.assertEqual(render.run_of_events(exported)["activity"],
                         {"activityId": "stage-execute", "phase": "execute", "state": "waiting", "nextStep": "Build it.",
                          "at": "2026-11-20T09:00:08Z"})
        # The activity that moved last is current, though another opened after it.
        events.extend([observed(9, "execute-slice-2", "execute", "running"), observed(10, "stage-execute", "execute", "running")])
        self.assertEqual(render.run_of_events(exported)["activity"]["activityId"], "stage-execute")


class LiveRunsPageTests(unittest.TestCase):
    """The real runs renderer as the live server's liveRuns page, with no record."""

    run_quietly = True

    def test_live_over_an_empty_state_directory_answers_with_the_inventorys_runs(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runs = Runs(root)
            runs.answer(CAPTURED)
            argv = [sys.executable, "-B", str(render.__file__)]
            inputs = ["--config", ".agents/delivery-views.json", "--binding", ".agents/orchestration.json"]
            renderers = [{"id": "line-map", "argv": [*argv, "line-map", *inputs], "output": "line-map.html", "timeoutSeconds": 60},
                         {"id": "runs", "argv": [*argv, "runs", *inputs], "output": "runs.html", "timeoutSeconds": 60}]
            repository = Repository(root, {"spec": views_common.CONFIG_SPEC, "runs": {"argv": runs.argv, "timeoutSeconds": 10}},
                                    renderers)
            binding = json.loads((root / ".agents" / "orchestration.json").read_text(encoding="utf-8"))
            binding["state"]["liveHome"] = "line-map"
            binding["state"]["liveRuns"] = {"renderer": "runs", "inventory": {"argv": [*runs.argv, "runs"]}}
            (root / ".agents" / "orchestration.json").write_text(json.dumps(binding), encoding="utf-8")
            (root / "state").mkdir()
            wrapper = Path(render.__file__).resolve().parents[2] / "orchestrate-work" / "scripts" / "render_state.py"
            observer = wrapper.parents[2] / "compound-delivery-kernel/scripts/model_observation.py"

            def observe(command, **data):
                return json.loads(subprocess.check_output([sys.executable, "-B", observer, command], cwd=root,
                                                          input=json.dumps(data).encode()))

            run = json.loads(CAPTURED["runs list --json"])["runs"][0]["runId"]
            assignment = dict(subject="APP-1", stage="execute", role="executor", delivery="APP", story="APP-1",
                              selected=dict(host="codex", surface="session", disposition="substituted",
                                            model="private-sentinel", effort="native"),
                              requested=dict(policyVersion="v1", policyDigest="a"*64, posture="balanced",
                                             floor="standard", preference="advanced", capabilities=["read"],
                                             effort="high", reasons=["risk"]))
            ids = observe("start", run=run, **assignment)
            observe("start", run="unrelated", **assignment)
            # Keep the initial empty-directory render. The test supplies its own subsequent line-map files.
            serve = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import render_state as live; "
                     "live.LiveView.watch = lambda self: self.stopping.wait(); sys.exit(live.main())")
            live = subprocess.Popen([sys.executable, "-B", "-c", serve, str(wrapper.parent), "live", "--dir", "state", "--binding", ".agents/orchestration.json"],
                                    cwd=repository.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                address = json.loads(live.stdout.readline())["live"]
                deadline = time.monotonic() + 60
                status, page = None, ""
                while time.monotonic() < deadline:
                    try:
                        with urllib.request.urlopen(f"http://{address}/", timeout=10) as answer:
                            status, page = answer.status, answer.read().decode("utf-8")
                            break
                    except urllib.error.HTTPError:
                        time.sleep(0.2)
                self.assertEqual(status, 200)
                shown = block(page, "delivery-run-page")
                listed = [row["runId"] for row in json.loads(CAPTURED["runs list --json"])["runs"]]
                self.assertEqual(sorted(entry["runId"] for entry in shown["runs"]), sorted(listed))
                # The fixture's store is not on this machine, so the server says the runs aren't watched.
                self.assertEqual(block(page, "delivery-run-page-view")["watched"], "unwatched")
                self.assertIn("onRuns", page)
                self.assertNotIn("private-sentinel", page)

                def link(name):
                    start = int(time.time())
                    url = json.loads(subprocess.check_output([sys.executable, "-B", wrapper, "models",
                                                              root / "state" / name, "--live"], cwd=root))["local"]
                    self.assertTrue(url.startswith(f"http://{address}/view/{name}#local-models="))
                    grant = url.partition("#local-models=")[2]
                    self.assertTrue(start + 1800 <= int(grant.partition("-")[0]) <= int(time.time()) + 1800)
                    return grant

                def read(name, grant):
                    request = urllib.request.Request(f"http://{address}/view/{name}", headers={"X-Local-Models": grant})
                    with urllib.request.urlopen(request, timeout=10) as answer:
                        self.assertEqual(answer.headers["Cache-Control"], "no-store")
                        return answer.read().decode()

                token = link("runs.html")
                self.assertNotIn(token, page)
                self.assertNotIn("private-sentinel", read("runs.html", token[:-1] + ("1" if token[-1] == "0" else "0")))
                self.assertNotIn("private-sentinel", read("line-map.html", token))
                import hmac
                key = json.loads((root / f".git/delivery-live/{live.pid}.models").read_text())["key"]
                expired = hmac.digest(bytes.fromhex(key), b"1:runs.html", "sha256").hex()
                self.assertNotIn("private-sentinel", read("runs.html", "1-" + expired))
                # Simulate a valid bearer reaching a non-loopback listener without binding a real network port.
                probe = """
import json, sys
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0, sys.argv[1])
import render_state as live
config = json.loads(Path(".agents/orchestration.json").read_text())["state"]
view = live.LiveView(Path("state"), config, common=Path(".git"))
view.model_key = bytes.fromhex(sys.argv[2])
handler = live._live_handler(view, lambda value: True)
for host in ("127.0.0.1", "192.0.2.1"):
    request = Mock(headers={"X-Local-Models": sys.argv[3]})
    request.server.server_address = (host, 80)
    handler._view(request, "runs.html")
    assert b'id="delivery-run-page"' in request._plain.call_args.args[1]
    print(b"private-sentinel" in request._plain.call_args.args[1])
"""
                # Use independent test-only credentials, never send the real link or server key on argv.
                simulated = hmac.digest(bytes(32), b"9999999999:runs.html", "sha256").hex()
                trial = subprocess.check_output([sys.executable, "-B", "-c", probe, wrapper.parent, bytes(32).hex(),
                                                 "9999999999-" + simulated], cwd=root)
                self.assertEqual(trial.splitlines(), [b"True", b"False"])
                page = read("runs.html", token)
                self.assertEqual([r["attemptId"] for r in block(page, "delivery-models")["attempts"]],
                                 [ids["attemptId"]])
                observe("receipt", **ids, status="completed", observed=dict(model="actual", source="host-response"),
                        cost=dict(value=0, coverage="partial", unit="USD"))
                refreshed = block(read("runs.html", token), "delivery-models")
                self.assertEqual(refreshed["attempts"][0]["receipt"]["cost"]["coverage"], "partial")
                self.assertEqual(refreshed["attempts"][0]["receipt"]["observed"]["model"], "actual")
                doc = document_naming([run])
                doc["state"]["meta"] = {"trackerParent": "APP"}
                line = render.render_line_map(doc, {}, config(), theme_key="k", history=None)
                self.assertNotIn("private-sentinel", line)
                line_path = root / "state" / "line-map.html"
                line_path.write_text(line)
                line_token = link("line-map.html")
                self.assertNotIn("private-sentinel", read("line-map.html", token))
                local = block(read("line-map.html", line_token), "delivery-models")
                self.assertIn(refreshed["attempts"][0], local["attempts"])
                self.assertEqual(local["coverage"], "incomplete")
                doc["state"]["meta"]["trackerParent"] = "OTHER"
                line_path.write_text(render.render_line_map(doc, {}, config(), theme_key="k", history=None))
                self.assertNotIn("private-sentinel", read("line-map.html", line_token))
                doc["state"]["meta"]["collab"] = {"key": "shared"}
                line_path.write_text(render.render_line_map(doc, {}, config(), theme_key="k", history=None))
                empty = block(read("line-map.html", line_token), "delivery-models")
                self.assertEqual((empty["attempts"], empty["coverage"]), ([], "incomplete"))
                for parent, key, count in [("APP", "OTHER", 2), ("OTHER", "APP", 0),
                                           (None, "OTHER", 0), (None, "APP", 2)]:
                    meta = {"collab": {"key": key}}
                    if parent:
                        meta["trackerParent"] = parent
                    plan = {"state": {"meta": meta, "planned": [], "queue": []}}
                    line_path.write_text(render.render_line_map(plan, {}, config(), theme_key="k", history=None))
                    shared = block(read("line-map.html", line_token), "delivery-models")
                    self.assertEqual((shared["delivery"], len(shared["attempts"]), shared["coverage"]),
                                     (parent or key, count, "incomplete"))
                self.assertFalse(any(b"private-sentinel" in p.read_bytes()
                                     for p in (root / "state").rglob("*") if p.is_file()))
                observe("receipt", **ids, status="interrupted")
                self.assertNotIn("private-sentinel", read("runs.html", token))
                conflict = block(read("runs.html", token), "delivery-models")
                self.assertEqual([row["attemptId"] for row in conflict["disputes"]], [ids["attemptId"]])
                self.assertEqual(conflict["attempts"], [])
                from tests.delivery_views_page.model_attempts import exercise_receipts

                def send(command, data, fails=False):
                    if fails:
                        with self.assertRaises(subprocess.CalledProcessError):
                            observe(command, **data)
                    else:
                        return observe(command, **data)

                doc["state"]["meta"] = {"trackerParent": "SHOP-1", "collab": {"key": "APP"}}
                saved = render.render_line_map(doc, {}, config(), theme_key="k", history=None)
                line_path.write_text(saved)
                exercise_receipts(self, send, lambda: block(read("line-map.html", line_token), "delivery-models"),
                                  root / ".git")
                self.assertEqual(line_path.read_text(), saved)
                self.assertNotIn("private-ledger", read("line-map.html", token))
                self.assertNotIn("private-ledger", read("line-map.html", ""))
            finally:
                # Stopped by the PID this test recorded.
                live.terminate()
                live.wait(10)
                for stream in (live.stdout, live.stderr):
                    stream.close()


class ProgramHubTests(unittest.TestCase):
    """`render.py program`: the hub's page from program.json, with what each line draws beyond it."""

    def member(self, folder: Path, queue: list, planned: list = (), journal: list = (), wrapped: bool = False) -> Path:
        folder.mkdir(parents=True)
        state = {"queue": queue, "planned": list(planned), "tickets": {"PH-9": {"title": "From the ticket"}}}
        (folder / "state.json").write_text(json.dumps({"state": state} if wrapped else state), encoding="utf-8")
        (folder / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in journal) + "not json\n",
                                              encoding="utf-8")
        return folder

    def test_a_members_stories_are_its_queue_by_order_then_its_planned_work_less_a_stopped_candidate(self) -> None:
        """A story in the queue that hasn't merged is handed off; planned work is still to come."""
        with tempfile.TemporaryDirectory() as temporary:
            for wrapped in (False, True):
                folder = self.member(Path(temporary) / str(wrapped), [
                    {"order": 2, "subject": "PH-2", "stage": "review", "lane": "lane-2", "title": "Second"},
                    {"order": 1, "subject": "PH-1", "stage": "merged", "lane": "lane-1", "title": "  First \n story "},
                    {"order": 3, "subject": "PH-3", "stage": "stopped", "lane": "lane-1"},
                    {"order": 4, "subject": "PH-1", "stage": "merged", "lane": "lane-1"},
                ], planned=[{"subject": "PH-9", "stage": "settled", "lane": "lane-3"}, {"subject": "PH-8", "stage": "planned"}],
                    journal=[{"kind": "candidate.merged", "subject": "PH-1", "at": "2026-12-01T00:30:00Z"},
                             {"kind": "candidate.handed", "subject": "PH-2", "at": "2026-12-01T00:10:00Z"}],
                    wrapped=wrapped)
                self.assertEqual(render.member_stories(folder), [
                    {"subject": "PH-1", "title": "First story", "lane": "lane-1", "landed": True,
                     "landedAt": "2026-12-01T00:30:00Z", "handed": False},
                    {"subject": "PH-2", "title": "Second", "lane": "lane-2", "landed": False, "landedAt": None,
                     "handed": True},
                    {"subject": "PH-9", "title": "From the ticket", "lane": "lane-3", "landed": True, "landedAt": None,
                     "handed": False},
                    {"subject": "PH-8", "title": "PH-8", "lane": None, "landed": False, "landedAt": None,
                     "handed": False},
                ])

    def test_a_record_that_cannot_be_read_or_is_over_its_bound_draws_no_stories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(render.member_stories(root / "absent"), [])
            (root / "broken").mkdir()
            (root / "broken" / "state.json").write_text("{", encoding="utf-8")
            self.assertEqual(render.member_stories(root / "broken"), [])
            big = self.member(root / "big", [{"order": 0, "subject": "PH-1", "stage": "merged"}])
            with mock.patch.object(render, "PROGRAM_RECORD_BYTES", 10):
                self.assertEqual(render.member_stories(big), [])
            landed = self.member(root / "landed", [{"order": 0, "subject": "PH-1", "stage": "merged"}],
                                 journal=[{"kind": "candidate.merged", "subject": "PH-1", "at": "2026-12-01T00:30:00Z"}])
            self.assertEqual(render.member_stories(landed)[0]["landedAt"], "2026-12-01T00:30:00Z")
            # A journal over its bound is not read: the story still landed, when is not known.
            with mock.patch.object(render, "PROGRAM_JOURNAL_BYTES", 10):
                self.assertEqual(render.member_stories(landed)[0]["landedAt"], None)
            many = self.member(root / "many", [{"order": n, "subject": f"PH-{n}", "stage": "review"} for n in range(300)])
            self.assertEqual(len(render.member_stories(many)), render.PROGRAM_STORIES)

    def test_live_servers_keep_only_well_formed_addresses_by_resolved_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            listed = json.dumps([{"stateDirectory": str(folder / "a"), "live": "127.0.0.1:8123"},
                                 {"stateDirectory": str(folder / "b"), "live": "[::1]:9000"},
                                 {"stateDirectory": str(folder / "c"), "live": "evil.example/x:1"},
                                 {"stateDirectory": str(folder / "d"), "live": "javascript:alert(1)"},
                                 {"stateDirectory": 7, "live": "127.0.0.1:1"}, "nonsense"])
            self.assertEqual(render.live_servers(listed), {str((folder / "a").resolve()): "127.0.0.1:8123",
                                                            str((folder / "b").resolve()): "[::1]:9000"})
            self.assertEqual(render.live_servers("not json"), {})
            self.assertEqual(render.live_servers(None), {})

    def test_a_line_opens_its_live_view_or_plan_preview_only_where_a_server_shows_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            record = self.member(root / "record", [{"order": 0, "subject": "PH-1", "stage": "merged"}])
            doc = {"lines": [
                {"row": 1, "found": {"source": "record", "path": str(record)}},
                {"row": 2, "found": {"source": "preview", "path": str(root / "preview")}},
                {"row": 3, "found": {"source": "archive", "path": str(root / "archive")}},
                {"row": 4, "found": {"source": "plan"}},
                {"row": 5, "found": {"source": "record", "path": str(root / "unserved")}},
            ]}
            servers = {str(record.resolve()): "127.0.0.1:1", str((root / "preview").resolve()): "127.0.0.1:2",
                       str((root / "archive").resolve()): "127.0.0.1:3"}
            lines = render.program_lines(doc, servers)
            self.assertEqual({row: (line["live"], line["opens"]) for row, line in lines.items()}, {
                "1": ("http://127.0.0.1:1/", "live"), "2": ("http://127.0.0.1:2/", "preview"),
                # An archive has no live view: whatever a list says serves it, it opens nothing.
                "3": (None, None), "4": (None, None), "5": (None, None)})
            self.assertEqual([story["subject"] for story in lines["1"]["stories"]], ["PH-1"])
            self.assertEqual(lines["2"]["stories"], [])

    def test_the_page_embeds_the_document_its_lines_and_a_theme_key_of_its_own_folder(self) -> None:
        doc = {"schemaVersion": "delivery-program/1", "updated": "2026-12-03T12:00:00Z",
               "program": {"name": "A </script> plan", "plan": "docs/plans/p/plan.md", "folder": "p", "default": "main",
                           "state": "Drafting", "headline": "Planning line 1.", "note": None},
               "lines": [{"row": 1, "key": None, "title": "Reports", "plan": None, "scope": "", "dependsOn": [],
                          "cutFrom": None, "member": False, "found": {"source": "none"}, "state": "Proposed",
                          "marks": [], "stops": None, "release": None, "from": None, "dashed": True}],
               "warnings": []}
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "program" / "p" / "program.json"
            target.parent.mkdir(parents=True)
            target.write_text(json.dumps(doc), encoding="utf-8")
            done = subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "program", "--program", str(target)],
                                  capture_output=True, text=True, cwd=temporary, env={"PATH": "/usr/bin:/bin"})
            self.assertEqual(done.returncode, 0, done.stderr)
            page = done.stdout
            # The name reaches the page escaped everywhere: no text in it closes a script element.
            self.assertNotIn("A </script> plan", page)
            # The page's document is the hub's as read now: its closed count and an attention list beside it.
            self.assertEqual(block(page, "delivery-program"), {**doc, "program": {
                **doc["program"], "closed": [0, 1], "attention": {"needs": [], "waiting": []}}})
            self.assertEqual(block(page, "program-lines"), {"1": {"stories": [], "live": None, "opens": None}})
            self.assertEqual(block(page, "delivery-view"), {"title": "A </script> plan",
                                                            "themeKey": views_common.theme_key(target.parent)})
            self.assertIn('<meta name="delivery-state-live">', page)
            self.assertIn("<title>A &lt;/script&gt; plan</title>", page)
            # Refused: a document the contract refuses, and none at all.
            target.write_text(json.dumps({**doc, "lines": [{**doc["lines"][0], "state": "Running"}]}), encoding="utf-8")
            refused = subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "program", "--program", str(target)],
                                     capture_output=True, text=True, cwd=temporary)
            self.assertEqual((refused.returncode, refused.stdout), (1, ""))
            self.assertIn("is no delivery-program/1 document: $.lines[0]", refused.stderr)
            missing = subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "program", "--program",
                                      str(target.with_name("none.json"))], capture_output=True, text=True, cwd=temporary)
            self.assertEqual(missing.returncode, 1)
            self.assertIn("no program document at", missing.stderr)


class ProgramHubRedrawTests(unittest.TestCase):
    """`render.py program --folder`, as the live server runs it on request: the hub program-view keeps, each record
    and archive line read afresh from its member's record."""

    NOW = "2026-12-03T12:00:00Z"

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve() / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        quieten(self.root)
        self.programs = self.root / ".orchestration" / "program"

    def record(self, name: str, queue: list, journal: list = (), needs: dict | None = None) -> Path:
        folder = Path(self.temporary.name) / "records" / name
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps({"queue": queue, "planned": [], "finish": [{"met": True}]}),
                                           encoding="utf-8")
        (folder / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in journal), encoding="utf-8")
        if needs is not None:
            (folder / "needs-you.json").write_text(json.dumps(needs), encoding="utf-8")
        return folder

    def line(self, row: int, state: str, folder: Path | None = None, **extra) -> dict:
        delivered = folder is not None
        return {"row": row, "key": f"PH-{row}", "title": f"Epic {row}", "plan": f"docs/plans/p/epic-{row}.md",
                "scope": "", "dependsOn": [], "cutFrom": None, "member": True,
                "found": {"source": "record", "path": str(folder)} if delivered else {"source": "plan"},
                "planFile": True, "reviewAligned": True, "state": state,
                "stops": [0, 0] if delivered else None, "release": None, "from": None, "dashed": not delivered, **extra}

    def keyless(self, row: int) -> dict:
        """A title-only row: a Proposed line with no key, plan, member or record."""
        line = {key: value for key, value in self.line(row, "Proposed").items() if key not in ("planFile", "reviewAligned")}
        return {**line, "key": None, "plan": None, "member": False, "found": {"source": "none"}, "stops": None}

    def program(self, folder: str, lines: list, state: str = "Underway", headline: str = "Line 1 is running: 0 of 0 stops.") -> Path:
        doc = {"schemaVersion": "delivery-program/1", "updated": self.NOW,
               "program": {"name": "Hub", "plan": f"docs/plans/{folder}/plan.md", "folder": folder, "default": "main",
                           "state": state, "headline": headline, "note": None},
               "lines": [{**line, "plan": f"docs/plans/{folder}/epic-{line['row']}.md" if line["key"] else None} for line in lines],
               "warnings": []}
        target = self.programs / folder / "program.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        return target

    def draw(self, folder: str, *extra: str, binding: dict | None = None, now: str = "2026-12-03T12:30:00Z",
             env: dict | None = None) -> subprocess.CompletedProcess:
        """`render.py program --folder`, run at the repository's top level as the live server runs it."""
        if binding is not None:
            (self.root / ".agents").mkdir(exist_ok=True)
            (self.root / ".agents" / "orchestration.json").write_text(json.dumps(binding), encoding="utf-8")
        return subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "program", "--folder", folder,
                               "--now", now, *extra], capture_output=True, text=True, cwd=self.root,
                              env={"PATH": "/usr/bin:/bin", **(env or {})})

    def test_the_hub_embeds_the_machine_and_its_stamp_moves_with_the_ledger_alone(self) -> None:
        folder = self.record("one", [{"subject": "PH-11", "stage": "checking"}])
        self.program("p", [self.line(1, "Building", folder)])
        ledger = render.state_views()._machine_module().Ledger(Path(self.temporary.name) / "machine", stderr=io.StringIO())
        env = {"AGENT_SKILLS_MACHINE_DIR": str(ledger.directory)}
        stamp = lambda: self.draw("p", "--stamp", env=env).stdout
        page, before = self.draw("p", env=env).stdout, stamp()
        self.assertNotIn('<script type="application/json" id="delivery-machine">', page)
        self.assertEqual(stamp(), before)
        claim = ledger.request("run", "suite", label="suite </script>", slots=1)
        self.addCleanup(claim.release)
        self.assertNotEqual(stamp(), before)
        drawn = self.draw("p", env=env).stdout
        self.assertEqual([each["label"] for each in block(drawn, "delivery-machine")["running"]], ["suite </script>"])
        claim.release()
        self.assertEqual((stamp(), self.draw("p", env=env).stdout), (before, page))

    def test_folder_facts_reads_a_record_as_record_facts_does_and_none_for_one_it_cannot_read(self) -> None:
        sheet = render._program_model().program_state
        folder = self.record("one", [{"subject": "PH-11", "stage": "merged"}, {"subject": "PH-12", "stage": "review"}],
                             journal=[{"kind": "lane.assigned", "at": "2026-12-03T11:00:00Z"}],
                             needs={"running": True, "at": "2026-12-03T11:59:00Z", "items": [{"text": "Approve it"}]})
        with (folder / "journal.jsonl").open("a", encoding="utf-8") as journal:
            journal.write("not json\n")
        # With no hosted publisher beside it, it has no page mark.
        self.assertEqual(sheet.folder_facts(folder, live=True), {**sheet.record_facts(
            json.loads((folder / "state.json").read_text()), [{"kind": "lane.assigned", "at": "2026-12-03T11:00:00Z"}],
            {"running": True, "at": "2026-12-03T11:59:00Z", "items": [{"text": "Approve it"}]}, live=True), "page": None})
        # A hosted copy was read when its state.json was last written; a record or an archive says no read.
        os.utime(folder / "state.json", (1_764_763_200, 1_764_763_200))
        self.assertEqual(sheet.folder_facts(folder, live=False, copied=True)["readAt"], "2025-12-03T12:00:00Z")
        self.assertIsNone(sheet.folder_facts(folder, live=False)["readAt"])
        (folder / "state.json").write_text("{", encoding="utf-8")
        self.assertIsNone(sheet.folder_facts(folder, live=True))
        self.assertIsNone(sheet.folder_facts(folder / "absent", live=False))

    def test_the_hub_reads_every_record_line_afresh_and_keeps_program_views_releases_and_stacking(self) -> None:
        one = self.record("one", [{"subject": "PH-11", "stage": "merged"}, {"subject": "PH-12", "stage": "review"}],
                          journal=[{"kind": "lane.assigned", "at": "2026-12-03T12:10:00Z"}],
                          needs={"running": True, "at": "2026-12-03T12:20:00Z",
                                 "items": [{"text": "Approve the base merge", "kind": "question", "who": "operator"}]})
        two = self.record("two", [{"subject": "PH-21", "stage": "merged"}],
                          journal=[{"kind": "delivery.closed", "at": "2026-12-02T10:00:00Z"}])
        # As an earlier program-view last built it: line 1 Running with nothing flagged, line 2 still Running.
        target = self.program("p", [self.line(1, "Running", one),
                                    self.line(2, "Running", two, **{"from": 1, "cutFrom": "integration-PH-1"}),
                                    self.line(3, "Ready")])
        before = target.read_bytes()
        done = self.draw("p")
        self.assertEqual(done.returncode, 0, done.stderr)
        doc = block(done.stdout, "delivery-program")
        self.assertEqual([(line["state"], line["marks"], line["stops"], line["from"]) for line in doc["lines"]], [
            ("Needs you", [], [1, 2], None), ("Closed", [], [1, 1], 1), ("Ready", [], None, None)])
        self.assertFalse({"flags", "asks"} & {name for line in doc["lines"] for name in line})
        self.assertEqual(doc["program"]["attention"]["needs"], [
            {"rows": [1], "text": "Approve the base merge", "kind": "question", "since": None, "waitingOn": "operator"}])
        self.assertEqual((doc["program"]["state"], doc["program"]["headline"]),
                         ("Needs you", "Line 1 needs you: Approve the base merge."))
        self.assertEqual(block(done.stdout, "program-lines")["1"]["stories"][0]["subject"], "PH-11")
        # A release program-view found stays: the closed line is In QA, and once nothing needs you the program is
        # Underway, line 1 still running.
        on_disk = json.loads(before)
        on_disk["lines"][1].update(state="In QA", release={"state": "In QA", "branch": "dev-alt-8", "waiting": False})
        target.write_text(json.dumps(on_disk), encoding="utf-8")
        (one / "needs-you.json").write_text(json.dumps({"running": True, "at": "2026-12-03T12:25:00Z", "items": []}),
                                            encoding="utf-8")
        again = block(self.draw("p").stdout, "delivery-program")
        self.assertEqual([(line["state"], line["release"]) for line in again["lines"][:2]],
                         [("Idle", None), ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": False})])
        self.assertEqual(again["program"]["state"], "Underway")
        # Read, never written: nothing new beside it.
        self.assertEqual(sorted(path.name for path in target.parent.iterdir()), ["program.json"])

    def test_a_hosted_copy_read_over_an_hour_ago_is_stale_and_a_lane_now_waiting_moves_its_line_to_waiting(self):
        copy = self.record("copy", [])
        page = "https://views.example/d/" + "a" * 64

        def held(lane: dict) -> None:
            (copy / "state.json").write_text(json.dumps({"queue": [], "planned": [], "finish": [], "lanes": [lane]}),
                                             encoding="utf-8")
            read = render.datetime(2026, 12, 3, 10, 30, tzinfo=render.timezone.utc).timestamp()  # two hours before the draw
            os.utime(copy / "state.json", (read, read))
        held({"id": "lane-1", "state": "working", "since": "2026-12-03T09:00:00Z"})
        target = self.program("p", [self.line(1, "Building", copy)])
        doc = json.loads(target.read_text())
        doc["lines"][0].update(found={"source": "hosted", "path": str(copy)}, plan=None, repository="payroll",
                               hosted=page, reviewAligned=False)
        target.write_text(json.dumps(doc), encoding="utf-8")
        drawn = block(self.draw("p").stdout, "delivery-program")
        # A copy that never said when its page confirmed it is unconfirmed too.
        self.assertEqual((drawn["lines"][0]["state"], drawn["lines"][0]["marks"]),
                         ("Building", [{"kind": "stale", "since": "2026-12-03T10:30:00Z"},
                                       {"kind": "page", "why": "unconfirmed"}]))
        self.assertEqual(drawn["program"]["attention"]["waiting"], [])
        held({"id": "lane-1", "state": "waiting", "waitingOn": "Finance", "since": "2026-12-03T09:00:00Z"})
        drawn = block(self.draw("p").stdout, "delivery-program")
        self.assertEqual((drawn["lines"][0]["state"], drawn["lines"][0]["waitingOn"]), ("Waiting", ["Finance"]))
        self.assertEqual(drawn["program"]["attention"]["waiting"],
                         [{"party": "Finance", "rows": [1], "since": "2026-12-03T09:00:00Z"}])

    def test_an_archive_line_is_read_afresh_too_and_one_it_can_no_longer_read_keeps_its_built_line(self) -> None:
        archived = self.record("archived", [{"subject": "PH-11", "stage": "merged"}],
                               journal=[{"kind": "delivery.closed", "at": "2026-12-02T10:00:00Z"}])
        broken = self.record("broken", [])
        (broken / "state.json").write_text("{", encoding="utf-8")
        gone = Path(self.temporary.name) / "records" / "gone"
        # program-view built them while they ran: one has since closed into its archive; one can't be read now, closed
        # when it was built; one, waiting on Finance and building when built, has had its folder removed.
        archive_line = self.line(1, "Building", archived)
        archive_line["found"] = {"source": "archive", "path": str(archived)}
        target = self.program("p", [archive_line, self.line(2, "Closed", broken, stops=[2, 2]),
                                    self.line(3, "Waiting", gone, stops=[1, 3], waitingOn=["Finance"])], state="Underway")
        doc = json.loads(target.read_text())
        doc["program"]["attention"] = {"needs": [], "waiting": [{"party": "Finance", "rows": [3], "since": "2026-12-03T08:00:00Z"}]}
        target.write_text(json.dumps(doc), encoding="utf-8")
        drawn = block(self.draw("p").stdout, "delivery-program")
        self.assertEqual([(line["state"], line["stops"], line["marks"]) for line in drawn["lines"]],
                         [("Closed", [1, 1], []), ("Closed", [2, 2], []),
                          ("Waiting", [1, 3], [{"kind": "stale", "since": self.NOW}])])
        # A plan-side line keeps the stale mark program-view gave it for a record it couldn't read.
        doc = json.loads(target.read_text())
        doc["lines"].append({**self.line(4, "Planning"), "plan": "docs/plans/p/epic-4.md", "reviewAligned": False, "marks": [{"kind": "stale"}]})
        target.write_text(json.dumps(doc), encoding="utf-8")
        redrawn = self.draw("p")
        self.assertEqual(redrawn.returncode, 0, redrawn.stderr)
        again = block(redrawn.stdout, "delivery-program")
        self.assertEqual((again["lines"][3]["state"], again["lines"][3]["marks"]), ("Planning", [{"kind": "stale"}]))
        # The kept line keeps its party, with the time the last build named it.
        self.assertEqual(drawn["lines"][2]["waitingOn"], ["Finance"])
        self.assertEqual(drawn["program"]["attention"]["waiting"],
                         [{"party": "Finance", "rows": [3], "since": "2026-12-03T08:00:00Z"}])
        before = self.draw("p", "--stamp").stdout
        stat = (archived / "state.json").stat()
        os.utime(archived / "state.json", ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        self.assertNotEqual(self.draw("p", "--stamp").stdout, before)

    def test_the_hubs_folder_is_under_the_bindings_work_directory_and_names_only_a_plain_folder(self) -> None:
        one = self.record("one", [])
        self.program("p", [self.line(1, "Running", one)])
        self.assertEqual(self.draw("p").returncode, 0)
        moved = self.root / "work" / "program"
        moved.mkdir(parents=True)
        (self.programs / "p").rename(moved / "p")
        missing = self.draw("p")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("no program document at", missing.stderr)
        self.assertEqual(self.draw("p", binding={"workRoot": "work/runs"}).returncode, 0)
        for name in ("..", "a/b", ".hidden", ""):
            with self.subTest(name=name):
                self.assertEqual(self.draw(name).returncode, 2)

    def test_the_stamp_moves_with_program_json_a_members_files_the_live_servers_and_the_minute_and_nothing_else(self) -> None:
        one = self.record("one", [{"subject": "PH-11", "stage": "review"}])
        target = self.program("p", [self.line(1, "Running", one), self.line(2, "Ready")])

        def stamp(**given) -> str:
            return self.draw("p", "--stamp", **given).stdout.strip()

        first = stamp()
        self.assertRegex(first, r"^[0-9a-f]{32}$")
        self.assertEqual(stamp(now="2026-12-03T12:30:59Z"), first)
        self.assertNotEqual(stamp(now="2026-12-03T12:31:00Z"), first)
        self.assertNotEqual(stamp(env={"DELIVERY_LIVE_SERVERS": "[]"}), first)
        for touched in (one / "state.json", one / "journal.jsonl", target):
            with self.subTest(touched=touched.name):
                before = stamp()
                stat = touched.stat()
                os.utime(touched, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
                self.assertNotEqual(stamp(), before)
        before = stamp()
        (one / "needs-you.json").write_text("{}", encoding="utf-8")
        self.assertNotEqual(stamp(), before)
        # A lane's run moves without the record.
        for done in (1, 12):
            before = stamp()
            (one / "lane-runs").mkdir(exist_ok=True)
            (one / "lane-runs" / "PH-11.json").write_text(json.dumps({"done": done}), encoding="utf-8")
            self.assertNotEqual(stamp(), before)
        # A file beside the record that the hub doesn't read moves nothing.
        before = stamp()
        (one / "lane-changes.json").write_text("{}", encoding="utf-8")
        self.assertEqual(stamp(), before)

    def test_the_stamp_only_looks_at_files_and_never_checks_program_json_or_reads_a_record(self) -> None:
        one = self.record("one", [{"subject": "PH-11", "stage": "review"}])
        target = self.program("p", [self.line(1, "Running", one)])
        model = render._program_model()
        refuse = lambda what: mock.Mock(side_effect=AssertionError(f"the stamp {what}"))
        read = []
        real = render._bounded_text

        def bounded(path, limit):
            read.append(Path(path))
            return real(path, limit)

        with mock.patch.object(model, "validate", refuse("checked program.json")), \
                mock.patch.object(model.program_state, "folder_facts", refuse("read a record")), \
                mock.patch.object(render, "member_stories", refuse("read a record's stories")), \
                mock.patch.object(render, "render_program", refuse("drew the page")), \
                mock.patch.object(render, "_bounded_text", bounded), \
                mock.patch.object(render, "programs_folder", return_value=self.programs), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as printed:
            done = render.main(["program", "--folder", "p", "--now", "2026-12-03T12:30:00Z", "--stamp"])
        self.assertEqual(done, 0)
        self.assertRegex(printed.getvalue(), r"^[0-9a-f]{32}\n$")
        self.assertEqual(read, [target])
        # A record that isn't even JSON stamps all the same: it is looked at, not read.
        (one / "state.json").write_text("{", encoding="utf-8")
        self.assertRegex(self.draw("p", "--stamp").stdout.strip(), r"^[0-9a-f]{32}$")

    def test_the_line_map_renderer_writes_nothing_for_the_hub(self) -> None:
        state = self.root / ".orchestration" / "state"
        state.mkdir(parents=True)
        (state / "state.json").write_text(json.dumps({"queue": [], "planned": []}), encoding="utf-8")
        self.program("p", [self.line(1, "Running", state)])
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "delivery-views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}),
                                                                   encoding="utf-8")
        (self.root / ".agents" / "orchestration.json").write_text(
            json.dumps({"state": {"directory": ".orchestration/state"}}), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "line-map", "--config",
                               ".agents/delivery-views.json", "--binding", ".agents/orchestration.json"],
                              input=json.dumps({"spec": "delivery-state/1", "state": {}}), capture_output=True,
                              text=True, cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(path.name for path in (self.programs / "p").iterdir()), ["program.json"])


    def test_a_members_crumb_names_its_hub_and_steps_to_its_neighbours_with_their_live_views(self) -> None:
        before, here = self.record("before", []), self.record("here", [])
        preview = Path(self.temporary.name) / "records" / "preview"
        preview.mkdir()
        self.program("p", [self.line(1, "Running", before), self.line(2, "Running", here),
                           {**self.line(3, "Planning"), "found": {"source": "preview", "path": str(preview)},
                            "reviewAligned": False},
                           self.line(4, "Ready"), self.keyless(5)])
        servers = {str(before.resolve()): "127.0.0.1:8411", str(preview.resolve()): "127.0.0.1:8412"}
        crumb = render.program_crumb(here, self.root, {}, servers)
        self.assertEqual(crumb, {
            "name": "Hub", "href": "/program/p/",
            "previous": {"name": "PH-1: Epic 1", "href": "http://127.0.0.1:8411/"},
            "next": {"name": "PH-3: Epic 3", "href": "http://127.0.0.1:8412/"},
            "members": [{"name": "PH-1: Epic 1", "href": "http://127.0.0.1:8411/", "current": False},
                        {"name": "PH-2: Epic 2", "href": None, "current": True},
                        {"name": "PH-3: Epic 3", "href": "http://127.0.0.1:8412/", "current": False},
                        {"name": "PH-4: Epic 4", "href": None, "current": False},
                        # A title-only row is named by its title alone.
                        {"name": "Epic 5", "href": None, "current": False}]})
        # No live server shows a neighbour: it is named, with nothing to open. The first member has no step back.
        alone = render.program_crumb(before, self.root, {}, {})
        self.assertEqual((alone["previous"], alone["next"]), (None, {"name": "PH-2: Epic 2", "href": None}))
        # The binding's work directory places the hubs.
        moved = self.root / "work" / "program"
        (moved / "p").mkdir(parents=True)
        (self.programs / "p" / "program.json").rename(moved / "p" / "program.json")
        self.assertIsNone(render.program_crumb(here, self.root, {}, servers))
        self.assertEqual(render.program_crumb(here, self.root, {"workRoot": "work/state"}, servers)["href"], "/program/p/")

    def test_a_record_no_hub_names_or_two_hubs_name_has_no_crumb(self) -> None:
        here, other = self.record("here", []), self.record("other", [])
        self.assertIsNone(render.program_crumb(here, self.root, {}, {}))
        self.program("p", [self.line(1, "Running", other)])
        self.assertIsNone(render.program_crumb(here, self.root, {}, {}))
        self.program("q", [self.line(1, "Running", here)])
        self.assertEqual(render.program_crumb(here, self.root, {}, {})["href"], "/program/q/")
        # A delivery two hubs name belongs to neither: no crumb.
        self.program("r", [self.line(1, "Running", here)])
        self.assertIsNone(render.program_crumb(here, self.root, {}, {}))
        # A hub whose program.json can't be read, or whose folder isn't a plain name, names nothing.
        (self.programs / "r" / "program.json").write_text("{", encoding="utf-8")
        self.assertEqual(render.program_crumb(here, self.root, {}, {})["href"], "/program/q/")
        (self.programs / "r").rename(self.programs / ".r")
        self.program("r", [self.line(1, "Running", other)])
        self.assertEqual(render.program_crumb(here, self.root, {}, {})["href"], "/program/q/")
        # An archive line is no live record: the archive's own page is not this one.
        self.program("q", [{**self.line(1, "Closed", here), "found": {"source": "archive", "path": str(here)}}])
        self.assertIsNone(render.program_crumb(here, self.root, {}, {}))

    def test_the_line_maps_page_carries_its_crumb_and_the_hosted_cut_does_not(self) -> None:
        state = self.root / ".orchestration" / "state"
        state.mkdir(parents=True)
        (state / "state.json").write_text(json.dumps({"queue": [], "planned": []}), encoding="utf-8")
        before = self.record("before", [])
        self.program("p", [self.line(1, "Running", before), self.line(2, "Running", state)])
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "delivery-views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}),
                                                                   encoding="utf-8")
        (self.root / ".agents" / "orchestration.json").write_text(
            json.dumps({"state": {"directory": ".orchestration/state"}}), encoding="utf-8")
        servers = json.dumps([{"stateDirectory": str(before), "live": "127.0.0.1:8411"}])
        done = subprocess.run([sys.executable, "-B", str(Path(render.__file__)), "line-map", "--config",
                               ".agents/delivery-views.json", "--binding", ".agents/orchestration.json"],
                              input=json.dumps({"spec": "delivery-state/1", "state": {}}), capture_output=True,
                              text=True, cwd=self.root, env={**os.environ, "DELIVERY_LIVE_SERVERS": servers})
        self.assertEqual(done.returncode, 0, done.stderr)
        program = block(done.stdout, "delivery-view")["program"]
        self.assertEqual((program["name"], program["href"], program["previous"], program["next"]),
                         ("Hub", "/program/p/", {"name": "PH-1: Epic 1", "href": "http://127.0.0.1:8411/"}, None))
        # The cut the hosted snapshot is made from never carries the local crumb: its view.program is the hub's link.
        data = render.line_map_data({"spec": "delivery-state/1", "state": {}}, {},
                                    views_common.validate_config({"spec": "delivery-views-config/1"}),
                                    theme_key="t", history=None)
        self.assertNotIn("program", data["view"])

    def test_an_open_ship_pull_request_asks_the_operator_to_merge_and_a_merged_one_keeps_it_on_main(self) -> None:
        closed = self.record("closed", [{"subject": "PH-11", "stage": "merged"}],
                             journal=[{"kind": "delivery.closed", "at": "2026-12-02T10:00:00Z"}])
        shipped = self.record("shipped", [{"subject": "PH-21", "stage": "merged"}],
                              journal=[{"kind": "delivery.closed", "at": "2026-12-01T10:00:00Z"}])
        self.program("p", [
            self.line(1, "Closed", closed, flags=["Waiting"], release={"state": None, "branch": None, "waiting": True}),
            self.line(2, "On main", shipped, release={"state": "On main", "branch": None, "waiting": False})],
            state="Releasing", headline="1 line closed; 0 in QA.")
        done = self.draw("p")
        self.assertEqual(done.returncode, 0, done.stderr)
        doc = block(done.stdout, "delivery-program")
        self.assertEqual([(line["state"], line["marks"], line["release"]) for line in doc["lines"]], [
            ("Closed", [], {"state": None, "branch": None, "waiting": True}),
            ("On main", [], {"state": "On main", "branch": None, "waiting": False})])
        self.assertEqual(doc["program"]["attention"], {"needs": [
            {"rows": [1], "text": "Merge its ship pull request", "kind": "shipPullRequest", "since": None,
             "waitingOn": "operator"}],
            "waiting": []})
        self.assertEqual(doc["program"]["closed"], [2, 2])
        self.assertEqual(doc["program"]["headline"], "2 lines closed; 0 in QA.")

class NeedsHeadlineTests(unittest.TestCase):
    def test_the_programs_needs_you_headline_says_the_items_own_headline_and_its_text_without_one(self) -> None:
        sheet = render._program_model().program_state
        repeated = "lane-1 waits on you: SHFT-7809 review round 3 1 piece waits on it. 1 piece waits on it."
        mine = {"kind": "question", "who": "operator"}
        worded = {"running": True, "items": [{**mine, "text": repeated, "said": {"headline": "Review round 3 of SHFT-7809"}}]}
        plain = {"running": True, "items": [{**mine, "text": "Approve the base merge."}]}
        worded["items"][0]["said"]["headline"] = "  Review round 3 of SHFT-7809 \n"
        blank = {"running": True, "items": [{**mine, "text": "Approve it.", "said": {"headline": "  "}}]}
        heard = []
        for needs in (worded, plain, blank):
            facts = sheet.record_facts({}, [], needs, live=True)
            heard.append(sheet.program_state([sheet.line(4, "Ready", facts, None, render.datetime.now(render.timezone.utc))])["headline"])
        self.assertEqual(heard, ["Line 4 needs you: Review round 3 of SHFT-7809.", "Line 4 needs you: Approve the base merge.",
                                 "Line 4 needs you: Approve it."])

