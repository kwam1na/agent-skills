from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.delivery_views_fixtures import RENDER, Repository, Runs, block, config, render, views_common


FAR = 10_000
TRACKER = {"name": "Tracker", "issueUrl": "https://tracker.example/issue/{key}", "keyPattern": "^ABC-[0-9]+$"}


def run_export(run_id: str, ticket: str, last_at: str, *, rounds: int = 1, open_: bool = False) -> dict:
    return {
        "spec": "delivery-run-export/2",
        "runId": run_id,
        "events": [{"kind": "run.started", "at": "2026-10-20T09:00:00Z"}] + [
            {"kind": "review.round.closed", "at": last_at,
             "payload": {"round": number, "outcome": "aligned", "findings": {"P1": 1}}} for number in range(1, rounds + 1)],
        "summary": {"ticket": ticket, "open": open_, "startedAt": "2026-10-20T09:00:00Z", "lastAt": last_at,
                    "durationSeconds": 5400, "roundsClosed": rounds, "findings": {"P0": 0, "P1": 1, "P2": 0, "P3": 2}},
        "readout": {"status": "incomplete" if open_ else "complete"},
    }


def legacy(branch: str) -> dict:
    return {"schemaVersion": 1, "generatedAt": "2026-08-13T17:38:52.076Z", "branch": branch, "status": "pass",
            "reviewLoop": {"iterationCount": 5, "findingCounts": {"P0": 0, "P1": 1, "P2": 2, "P3": 3}}}


def inventory(*rows: dict) -> dict:
    return {"spec": "run-inventory/1", "runs": list(rows)}


def listed(run_id: str, size: int = 100) -> dict:
    return {"runId": run_id, "status": "complete", "open": False, "durationSeconds": 60, "bytes": size}


class ExportSummaryTests(unittest.TestCase):
    def test_reads_the_ticket_state_timing_rounds_and_findings_of_a_run_export(self) -> None:
        summary = render.summarize_run_export(run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z", open_=True))
        self.assertEqual(summary, {
            "runId": "run-a", "ticket": "ABC-1", "open": True, "status": "incomplete", "startedAt": "2026-10-20T09:00:00Z",
            "lastAt": "2026-10-20T10:30:00Z", "durationSeconds": 5400, "rounds": 1,
            "findings": {"P0": 0, "P1": 1, "P2": 0, "P3": 2},
            "roundDetail": [{"round": 1, "at": "2026-10-20T10:30:00Z", "outcome": "approve",
                             "findings": {"P0": 0, "P1": 1, "P2": 0, "P3": 0}}]})

    def test_keeps_every_round_however_many_closed(self) -> None:
        detail = render.summarize_run_export(run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z", rounds=22))["roundDetail"]
        self.assertEqual([entry["round"] for entry in detail], list(range(1, 23)))

    def test_anything_that_is_not_a_run_export_has_no_summary(self) -> None:
        for value in (None, [], {"spec": "run-view/1"}, {"spec": 7}, legacy("codex/abc-1-x")):
            self.assertIsNone(render.summarize_run_export(value))

    def test_an_older_telemetry_record_takes_its_ticket_from_its_branch_by_the_trackers_key_pattern(self) -> None:
        self.assertEqual(render._legacy_summary(legacy("codex/abc-12-review-scope"), TRACKER)["ticket"], "ABC-12")
        self.assertIsNone(render._legacy_summary(legacy("claude/realign-finish-line"), TRACKER)["ticket"])
        self.assertIsNone(render._legacy_summary(legacy("codex/abc-12-review-scope"), None)["ticket"])

    def test_a_lowercase_key_pattern_still_finds_the_key(self) -> None:
        lowercase = {**TRACKER, "keyPattern": "^abc-[0-9]+$"}
        self.assertEqual(render._legacy_summary(legacy("codex/abc-12-review-scope"), lowercase)["ticket"], "ABC-12")


class CollectHistoryTests(unittest.TestCase):
    # Its deadline cases time real reads, which a runner with every core busy can make miss.
    run_serially = True

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.runs = Runs(self.root)
        self.cache = self.root / "state" / ".cache" / "delivery-views" / "history.json"
        self.exports = self.root / "exports"
        self.exports.mkdir()

    def tearDown(self) -> None:
        self.folder.cleanup()

    def write(self, name: str, value: object) -> None:
        (self.exports / name).write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def collect(self, document=None, *, deadline=FAR, runs=True, exports=True, ignore=("delivery-record--*",), timeout=10):
        overrides = {"tracker": TRACKER, "timeout": timeout}
        if exports:
            overrides["exports"] = {"directory": "exports", "ignore": list(ignore)}
        chosen = config(self.runs if runs else None, **overrides)
        return render.collect_history(document or {}, chosen, self.root, self.cache, time.monotonic() + deadline,
                                      "2026-10-22T12:00:00Z")

    def answer(self, rows: list[dict], shows: dict) -> None:
        table = {"runs list --json": inventory(*rows)}
        table.update({f"runs show {run_id} --json": value for run_id, value in shows.items()})
        self.runs.answer(table)

    def test_lists_each_run_and_export_once_newest_first_skipping_the_ignored_patterns(self) -> None:
        self.answer([listed("run-a"), listed("run-b")], {
            "run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z"),
            "run-b": run_export("run-b", "ABC-2", "2026-10-21T10:30:00Z")})
        self.write("run-b.json", run_export("run-b", "ABC-STALE", "2026-10-21T09:10:00Z"))
        self.write("run-c.json", run_export("run-c", "ABC-3", "2026-10-19T10:00:00Z"))
        self.write("2026-08-13-codex-abc-9-x.json", legacy("codex/abc-9-x"))
        self.write("delivery-record--0c21.json", {"gateId": "gate"})
        self.write("notes.txt", "not json")
        history = self.collect()
        self.assertEqual([(row["key"], row["source"]) for row in history["rows"]], [
            ("run-b", "product"), ("run-a", "product"), ("run-c", "export"), ("2026-08-13-codex-abc-9-x.json", "telemetry")])
        self.assertEqual(history["rows"][0]["summary"]["ticket"], "ABC-2")
        self.assertEqual(history["notes"], [])

    def test_an_ignore_pattern_is_a_whole_name_pattern(self) -> None:
        self.write("run-a.json", run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z"))
        self.write("run-b.json", run_export("run-b", "ABC-2", "2026-10-20T10:30:00Z"))
        self.assertEqual([row["key"] for row in self.collect(runs=False, ignore=["run-a*"])["rows"]], ["run-b"])
        self.assertEqual(len(self.collect(runs=False, ignore=["run-"])["rows"]), 2)

    def test_names_the_delivery_the_record_gives_a_run(self) -> None:
        self.answer([listed("run-a"), listed("run-b")], {
            "run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z"),
            "run-b": run_export("run-b", "ABC-2", "2026-10-21T10:30:00Z")})
        document = {"state": {"meta": {"headline": "Epic", "trackerParent": "ABC-0"},
                              "queue": [{"subject": "ABC-1", "runId": "run-a"}]}}
        rows = {row["key"]: row for row in self.collect(document)["rows"]}
        self.assertEqual(rows["run-a"]["delivery"], {"headline": "Epic", "parent": "ABC-0", "subject": "ABC-1"})
        self.assertIsNone(rows["run-b"]["delivery"])

    def test_without_exports_configured_no_directory_is_read(self) -> None:
        self.answer([], {})
        self.write("run-c.json", run_export("run-c", "ABC-3", "2026-10-19T10:00:00Z"))
        self.assertEqual(self.collect(exports=False)["rows"], [])

    def test_without_runs_configured_no_command_runs_and_the_exports_are_listed(self) -> None:
        self.answer([listed("run-a")], {"run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        self.write("run-c.json", run_export("run-c", "ABC-3", "2026-10-19T10:00:00Z"))
        history = self.collect(runs=False)
        self.assertEqual([row["key"] for row in history["rows"]], ["run-c"])
        self.assertEqual(history["notes"], [])
        self.assertEqual(self.runs.calls(), [])

    def test_an_unreadable_run_list_is_one_note_and_the_exports_are_still_listed(self) -> None:
        self.runs.answer({"runs list --json": None})
        self.write("run-c.json", run_export("run-c", "ABC-3", "2026-10-19T10:00:00Z"))
        history = self.collect()
        self.assertEqual([row["key"] for row in history["rows"]], ["run-c"])
        self.assertEqual(history["notes"], ["The product's run list could not be read; only the tracked exports are listed."])

    def test_without_exports_the_run_list_note_names_no_exports(self) -> None:
        self.runs.answer({"runs list --json": None})
        self.assertEqual(self.collect(exports=False)["notes"], ["The product's run list could not be read."])

    def test_an_unchanged_run_is_not_read_again_and_a_moved_one_is(self) -> None:
        self.answer([listed("run-a")], {"run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        first = self.collect()
        self.answer([listed("run-a")], {})
        self.assertEqual(self.collect(), first)
        self.assertEqual(self.runs.calls(), ["runs list --json"])
        self.answer([listed("run-a", 200)], {"run-a": run_export("run-a", "ABC-1", "2026-10-21T10:30:00Z")})
        self.assertEqual(self.collect()["rows"][0]["summary"]["lastAt"], "2026-10-21T10:30:00Z")
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs show run-a --json"])

    def test_an_unreadable_run_list_keeps_the_cache_and_a_run_no_longer_listed_leaves_it(self) -> None:
        self.answer([listed("run-a"), listed("run-b")], {
            "run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z"),
            "run-b": run_export("run-b", "ABC-2", "2026-10-21T10:30:00Z")})
        self.collect()
        self.runs.answer({"runs list --json": None})
        self.collect()
        self.assertEqual(sorted(views_common.read_runs_cache(self.cache)), ["run-a", "run-b"])
        self.answer([listed("run-a")], {})
        self.assertEqual([row["key"] for row in self.collect()["rows"]], ["run-a"])
        self.assertEqual(self.runs.calls(), ["runs list --json"])
        self.assertEqual(sorted(views_common.read_runs_cache(self.cache)), ["run-a"])

    def test_shows_past_the_deadline_are_noted_and_not_cached(self) -> None:
        slow = {"sleep": 2, "then": run_export("run-b", "ABC-2", "2026-10-21T10:30:00Z")}
        self.answer([listed("run-a"), listed("run-b"), listed("run-c")], {
            "run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z"), "run-b": slow, "run-c": slow})
        rows = {row["key"]: row for row in self.collect(deadline=1)["rows"]}
        self.assertIsNone(rows["run-a"]["note"])
        for run_id in ("run-b", "run-c"):
            self.assertEqual(rows[run_id]["note"], "Its run could not be read from the product.")
        self.assertEqual(sorted(views_common.read_runs_cache(self.cache)), ["run-a"])

    def test_47_slow_runs_are_read_within_the_default_deadline_six_at_a_time(self) -> None:
        names = [f"run-{index:02d}" for index in range(47)]
        self.answer([listed(name) for name in names],
                    {name: {"sleep": 0.5, "then": run_export(name, "ABC-1", "2026-10-20T10:30:00Z")} for name in names})
        history = self.collect(deadline=render.DEFAULT_DEADLINE_SECONDS, exports=False)
        self.assertEqual([row["note"] for row in history["rows"]], [None] * len(names))
        self.assertEqual(self.runs.most_at_once(), 6)

    def test_a_hanging_read_holds_only_its_own_run(self) -> None:
        names = ["run-hang"] + [f"run-{index}" for index in range(12)]
        shows = {name: {"sleep": 0.5, "then": run_export(name, "ABC-1", "2026-10-20T10:30:00Z")} for name in names}
        shows["run-hang"]["sleep"] = 60
        self.answer([listed(name) for name in names], shows)
        started = time.monotonic()
        rows = {row["key"]: row for row in self.collect(exports=False, timeout=2)["rows"]}
        # One at a time this takes about 8 s; six at a time, about 2 s.
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(rows["run-hang"]["note"], "Its run could not be read from the product.")
        self.assertEqual([rows[name]["note"] for name in names[1:]], [None] * (len(names) - 1))

    def test_a_missing_export_directory_lists_nothing_and_fails_nothing(self) -> None:
        self.exports.rmdir()
        self.assertEqual(self.collect(runs=False)["rows"], [])

    def test_an_export_that_is_not_text_or_too_deep_is_noted_and_a_directory_is_not_an_export(self) -> None:
        (self.exports / "binary.json").write_bytes(b"\xff\xfe{}")
        self.write("deep.json", "[" * 100000)
        (self.exports / "d.json").mkdir()
        rows = {row["key"]: row["note"] for row in self.collect(runs=False)["rows"]}
        self.assertEqual(rows, {"binary.json": "This export could not be read.", "deep.json": "This export could not be read."})

    def test_an_unreadable_export_of_a_listed_run_leaves_the_products_row(self) -> None:
        self.answer([listed("run-a")], {"run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        self.write("run-a.json", "{ not json")
        [row] = self.collect()["rows"]
        self.assertEqual((row["key"], row["source"], row["note"]), ("run-a", "product", None))

    def test_a_run_export_without_a_run_id_takes_its_file_name(self) -> None:
        exported = run_export("run-z", "ABC-1", "2026-10-20T10:30:00Z")
        del exported["runId"]
        self.write("run-z.json", exported)
        [row] = self.collect(runs=False)["rows"]
        self.assertEqual((row["key"], row["summary"]["runId"]), ("run-z", "run-z"))

    def test_a_telemetry_record_without_a_branch_is_not_a_run_export(self) -> None:
        self.write("old.json", {"schemaVersion": 1, "generatedAt": "2026-08-13T17:38:52.076Z"})
        [row] = self.collect(runs=False)["rows"]
        self.assertEqual((row["source"], row["note"]), ("export", "This file is not a run export."))

    def test_tied_rows_are_ordered_by_key_in_code_point_order(self) -> None:
        for run_id in ("run-a", "run-B", "run_c"):
            self.write(f"{run_id}.json", run_export(run_id, "ABC-1", "2026-10-20T10:30:00Z"))
        self.assertEqual([row["key"] for row in self.collect(runs=False)["rows"]], ["run-B", "run-a", "run_c"])

    def test_a_run_past_the_deadline_is_noted_unread_and_asked_for_again(self) -> None:
        self.answer([listed("run-a")], {"run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        history = self.collect(deadline=0)
        self.assertEqual(history["notes"], ["The product's run list could not be read; only the tracked exports are listed."])
        self.answer([listed("run-a")], {"run-a": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        self.assertEqual(self.collect()["rows"][0]["summary"]["ticket"], "ABC-1")
        self.assertEqual(self.runs.calls(), ["runs list --json", "runs show run-a --json"])

    def test_a_run_whose_show_fails_is_listed_with_a_note_and_not_cached(self) -> None:
        self.answer([listed("run-x")], {"run-x": None})
        [row] = self.collect()["rows"]
        self.assertEqual(row["note"], "Its run could not be read from the product.")
        self.assertEqual(views_common.read_runs_cache(self.cache), {})


class HistoryBudgetTests(unittest.TestCase):
    def test_the_oldest_rows_give_up_their_summaries_first(self) -> None:
        rows = [{"key": f"run-{index}", "source": "product", "file": None, "label": None, "note": None,
                 "delivery": {"headline": "Epic", "parent": None, "subject": "ABC-1"},
                 "summary": render.summarize_run_export(run_export(f"run-{index}", "ABC-1", "2026-10-20T10:30:00Z", rounds=12))}
                for index in range(4)]
        history = {"asOf": "2026-10-22T12:00:00Z", "rows": rows, "notes": []}
        full = len(render.embed(history).encode("utf-8"))
        kept = render.history_within_budget(history, budget=full - 10)
        self.assertEqual([row["note"] for row in kept["rows"]], [None, None, None, "Its details are over the page's size budget."])
        self.assertEqual(kept["rows"][3]["summary"]["roundDetail"], [])
        self.assertIsNone(kept["rows"][3]["delivery"])
        self.assertLessEqual(len(render.embed(kept).encode("utf-8")), full - 10)
        self.assertEqual(render.history_within_budget(history, budget=full), history)

    def test_a_row_with_an_oversized_label_still_keeps_the_page_within_the_budget(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "exports").mkdir()
        (root / "exports" / "big.json").write_text(json.dumps(legacy("codex/" + "x" * (5 * 1024 * 1024))), encoding="utf-8")
        chosen = config(exports={"directory": "exports"})
        history = render.collect_history({}, chosen, root, root / "cache.json", time.monotonic() + FAR, "2026-10-22T12:00:00Z")
        kept = render.history_within_budget(history)
        self.assertLessEqual(len(render.embed(kept).encode("utf-8")), render.PAGE_BUDGET_BYTES)
        self.assertIsNone(kept["rows"][0]["label"])


class HistoryCommandTests(unittest.TestCase):
    RENDERERS = [
        {"id": "line-map", "argv": ["python3", "-B", "render.py", "line-map"], "output": "line-map.html", "timeoutSeconds": 30},
        {"id": "history", "argv": ["python3", "-B", "render.py", "history"], "output": "history.html", "timeoutSeconds": 60},
    ]

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)

    def tearDown(self) -> None:
        self.folder.cleanup()

    def render(self, document: object, raw_config: dict, *extra: str, renderers=None) -> subprocess.CompletedProcess:
        Repository(self.root, raw_config, renderers if renderers is not None else self.RENDERERS)
        return subprocess.run([sys.executable, "-B", str(RENDER), "history", "--config", ".agents/delivery-views.json",
                               "--binding", ".agents/orchestration.json", *extra], cwd=self.root,
                              input=document if isinstance(document, bytes) else json.dumps(document).encode("utf-8"),
                              capture_output=True, timeout=120)

    def test_prints_a_live_page_with_the_history_and_its_view(self) -> None:
        (self.root / "exports").mkdir()
        (self.root / "exports" / "run-c.json").write_text(json.dumps(run_export("run-c", "ABC-3", "2026-10-19T10:00:00Z")))
        result = self.render({"state": {}}, {"spec": views_common.CONFIG_SPEC, "exports": {"directory": "exports"}},
                             "--now", "2026-10-22T12:00:00Z")
        self.assertEqual(result.returncode, 0, result.stderr)
        page = result.stdout.decode("utf-8")
        self.assertIn('<meta name="delivery-state-live">', page)
        history = block(page, "delivery-history")
        self.assertEqual((history["asOf"], [row["key"] for row in history["rows"]]), ("2026-10-22T12:00:00Z", ["run-c"]))
        self.assertEqual(block(page, "delivery-history-view")["lineMap"], "line-map.html")
        self.assertEqual(block(page, "delivery-history-view")["exports"], "exports")

    def test_names_no_line_map_when_the_binding_declares_none_and_takes_its_time_from_the_clock(self) -> None:
        result = self.render({}, {"spec": views_common.CONFIG_SPEC}, renderers=[self.RENDERERS[1]])
        self.assertEqual(result.returncode, 0, result.stderr)
        page = result.stdout.decode("utf-8")
        self.assertEqual(block(page, "delivery-history-view"), {"lineMap": None, "runs": False, "exports": None})
        self.assertRegex(block(page, "delivery-history")["asOf"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_the_renderers_declared_timeout_caps_every_runs_command(self) -> None:
        runs = Runs(self.root)
        runs.answer({"runs list --json": inventory(listed("run-a")),
                     "runs show run-a --json": {"sleep": 30, "then": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")}})
        renderers = [{**self.RENDERERS[1], "timeoutSeconds": 6}]
        started = time.monotonic()
        result = self.render({}, {"spec": views_common.CONFIG_SPEC, "runs": {"argv": runs.argv, "timeoutSeconds": 10}},
                             renderers=renderers)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(time.monotonic() - started, 10)
        [row] = block(result.stdout.decode("utf-8"), "delivery-history")["rows"]
        self.assertEqual(row["note"], "Its run could not be read from the product.")

    def test_both_pages_are_utf_8_with_plain_newlines_whatever_the_console_uses(self) -> None:
        # A Windows console's default encoding would write the pages' characters as other bytes: an en dash, which
        # both pages hold, is 0x96 in cp1252, which no UTF-8 text holds, so the page decodes only if it was written as UTF-8.
        Repository(self.root, {"spec": views_common.CONFIG_SPEC}, self.RENDERERS)
        for command in ("history", "line-map"):
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, "-B", str(RENDER), command, "--config", ".agents/delivery-views.json",
                                         "--binding", ".agents/orchestration.json"], cwd=self.root, input=b"{}",
                                        capture_output=True, timeout=120, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
                self.assertEqual(result.returncode, 0, result.stderr)
                page = result.stdout.decode("utf-8")
                self.assertIn("\u2013", page)
                self.assertNotIn("\r", page)

    def test_the_views_scripts_leave_no_bytecode_beside_them_without_the_variable(self) -> None:
        skills = Path(RENDER).parents[2]
        for name in ("delivery-views", "orchestrate-work"):
            shutil.copytree(skills / name, self.root / "skills" / name, ignore=shutil.ignore_patterns("__pycache__"))
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"}
        for script in ("render.py", "snapshot.py", "review_projection.py"):
            with self.subTest(script=script):
                subprocess.run([sys.executable, str(self.root / "skills/delivery-views/scripts" / script), "--help"],
                               capture_output=True, timeout=60, env=environment, cwd=self.root)
                self.assertEqual(list((self.root / "skills").rglob("__pycache__")), [])

    def test_the_page_inlines_its_own_and_the_run_summarys_assets(self) -> None:
        result = self.render({}, {"spec": views_common.CONFIG_SPEC})
        page = result.stdout.decode("utf-8")
        for asset in ("page.js", "history.css", "history.js", "run-summary.css", "run-summary.js"):
            self.assertIn((render.ASSETS / asset).read_text(encoding="utf-8"), page, asset)

    def test_a_state_dir_holds_the_history_cache_and_the_bindings_directory_is_never_touched(self) -> None:
        runs = Runs(self.root)
        runs.answer({"runs list --json": inventory(listed("run-a")),
                     "runs show run-a --json": run_export("run-a", "ABC-1", "2026-10-20T10:30:00Z")})
        with tempfile.TemporaryDirectory() as elsewhere:
            served = Path(elsewhere) / "record"
            served.mkdir()
            result = self.render({}, {"spec": views_common.CONFIG_SPEC, "runs": {"argv": runs.argv, "timeoutSeconds": 10}},
                                 "--state-dir", str(served))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(views_common.read_runs_cache(views_common.runs_cache_path(served).with_name("history.json"))), ["run-a"])
        self.assertFalse((self.root / "state").exists(), "the binding's directory is neither read nor written")

    def test_a_document_that_is_not_json_exits_non_zero(self) -> None:
        result = self.render(b"{not json", {"spec": views_common.CONFIG_SPEC})
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"history: the delivery document on stdin is not JSON", result.stderr)

    def test_a_missing_config_exits_non_zero_naming_it(self) -> None:
        Repository(self.root, {"spec": views_common.CONFIG_SPEC}, self.RENDERERS)
        result = subprocess.run([sys.executable, "-B", str(RENDER), "history", "--config", ".agents/missing.json",
                                 "--binding", ".agents/orchestration.json"], cwd=self.root, input=b"{}",
                                capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"--config .agents/missing.json: not found", result.stderr)


if __name__ == "__main__":
    unittest.main()


class NoRecordHistoryTests(unittest.TestCase):
    """The history while the live server has no record, and its link to the runs page."""

    def history(self, document: object, renderers: list) -> str:
        with tempfile.TemporaryDirectory() as folder:
            repository = Repository(Path(folder), {"spec": views_common.CONFIG_SPEC}, renderers)
            done = subprocess.run([sys.executable, "-B", str(RENDER), "history", "--config", ".agents/delivery-views.json",
                                   "--binding", ".agents/orchestration.json", "--now", "2026-11-20T10:00:00Z"],
                                  cwd=repository.root, input=json.dumps(document).encode("utf-8"), capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.decode("utf-8")

    def test_with_no_record_it_says_no_delivery_is_under_way_and_links_the_runs_page(self) -> None:
        absent = {"spec": "delivery-state-absent/1"}
        runs = {"id": "runs", "argv": ["python3", "-B", "render.py", "runs"], "output": "views/all runs.html"}
        page = self.history(absent, [runs])
        self.assertIn("No delivery is under way.", page)
        self.assertIn('href="views/all%20runs.html" data-output="views/all runs.html"', page)
        self.assertIsNone(block(page, "delivery-history"))
        self.assertIn("No runs page is configured.", self.history(absent, []))
        # With a record, the history links the runs page beside the line map.
        self.assertEqual(block(self.history({"state": {}}, [runs]), "delivery-history-view")["runsPage"], "views/all runs.html")
        self.assertNotIn("runsPage", block(self.history({"state": {}}, []), "delivery-history-view"))


class PrivateHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import runpy
        root = Path(__file__).resolve().parents[1]
        cls.data = runpy.run_path(str(root / "tests/fixtures/model-selection/retrospective.py"))
        cls.frozen = root / "docs/plans/model-selection/pilot"
        cls.tool = cls.data["tool"]()
        cls.history = cls.tool.history
        cls.cases = cls.history.protocol.frozen(cls.frozen)
        cls.now = 1_800_000_000_000

    def setUp(self):
        self.doc = self.data["example"](self.now)
        self.study, self.rows = self.data["cohort"](self.now, {})
        self.delivery = self.data["DELIVERY"]

    def compare(self, audited="economy"):
        return self.history.comparison(self.cases, self.study, self.rows, self.delivery, self.now, audited)

    def words(self, result):
        return self.history.presentation(dict(comparison=result, timeline=self.history.timeline(self.doc),
                                              rework=None, consumption=self.tool.consumption(self.rows)))

    def test_parallel_tasks_waits_acceptance_and_publication_have_independent_clocks(self):
        published = self.now - 28 * self.data["DAY"] + 12 * 60_000
        result = self.history.timeline(self.doc, published)
        self.assertEqual(result["accepted"], ["Customers can see their remaining credit."])
        self.assertEqual(result["elapsedMs"], 600_000)
        self.assertEqual(result["taskMs"], 840_000)
        self.assertEqual(result["parallelMs"], 240_000)
        self.assertEqual(result["waitMs"], 180_000)
        self.assertEqual(result["overlapWaitMs"], 60_000)
        self.assertEqual(result["publishedAt"], published)
        self.assertEqual([t["durationMs"] for t in result["tasks"]], [420_000, 420_000])
        self.assertTrue(all(t["waits"][0]["reason"] for t in result["tasks"]))
        self.assertEqual((result["reviews"], result["reviewMs"], result["escalations"]), (1, 60_000, 1))
        self.assertIn(dict(task="SHOP-1", name="totals", result="failed", waived=True, onBase=False), result["checks"])
        self.assertEqual(result["status"], dict(merged=False, released=False, applied=False, verified=False))
        self.doc["journal"] = [e for e in self.doc["journal"] if e["kind"] != "finish.met"]
        missing = self.history.timeline(self.doc, published)
        self.assertIsNone(missing["elapsedMs"])
        self.assertEqual((missing["taskMs"], missing["waitMs"]), (840_000, 180_000))
        self.assertEqual(missing["publishedAt"], published)
        self.assertEqual(missing["checks"], result["checks"])
        self.assertEqual(missing["parallelMs"], 240_000)

    def test_only_the_confirmed_publication_for_the_same_record_is_shown(self):
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder)
            hosted = self.tool.flow.hosted_module(self.tool.flow.GENERATION)
            published = self.now - 28 * self.data["DAY"] + 12 * 60_000
            terminal = dict(spec="hosted-terminal/1", entry=hosted.finished_entry(self.doc), source=".",
                            recordDigest=hosted.record_digest(self.doc), requestedAt=published-5000, retryUntil=published,
                            state="published", digest="d"*64, sourceFingerprint="e"*64)
            receipt = dict(protocolVersion=hosted.PROTOCOL, rendererVersion=hosted.RENDERER, epoch=1, sequence=1,
                           digest="d"*64, sourceFingerprint="e"*64, publishedAt=published, sourceConfirmedAt=published)
            self.data["write"](record / hosted.TERMINAL, terminal)
            self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt))
            self.assertEqual(self.tool.publication(record, self.doc), published)
            for field in ("sourceFingerprint", "digest"):
                self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt | {field: "f"*64}))
                self.assertIsNone(self.tool.publication(record, self.doc))
            self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt))
            self.doc["state"]["meta"]["headline"] += " again"
            self.assertIsNone(self.tool.publication(record, self.doc))

    def test_selected_timed_out_and_waived_base_checks_do_not_imply_a_full_pass(self):
        event = next(item for item in self.doc["journal"] if item["kind"] == "check.excused")
        events = self.doc["journal"]
        events.append(dict(event, kind="check.failed", data={"check": "long", "timedOut": True}))
        events.append(dict(event, kind="base.rerun.finished", data={"verdict": "no_verdict", "results": [
            {"check": "long", "result": "not_started"}, {"check": "totals", "result": "known"}]}))
        results = self.history.timeline(self.doc)["checks"]
        self.assertEqual([(row["name"], row["result"], row["waived"], row["onBase"]) for row in results],
                         [("totals", "failed", True, False), ("long", "timed out", False, False),
                          ("Base rerun", "unverified", False, True), ("long", "not started", False, True),
                          ("totals", "failed", True, True), ("ui", "selected · execution unverified", False, False)])
        self.doc["state"]["queue"][1]["checks"] = [dict(id="ui", state="passed")]
        self.assertEqual(self.history.timeline(self.doc)["checks"][-1]["result"], "passed")

    def test_unique_reviews_repairs_retries_pending_and_partial_meters(self):
        review = next(e for e in self.doc["journal"] if e["kind"] == "review.round")
        repair = dict(review, kind="base.repaired", data={"head": "a"*40})
        self.doc["journal"].extend([review.copy(), repair, dict(repair, id=88)])
        timing = self.history.timeline(self.doc)
        self.assertEqual((timing["reviews"], timing["repairs"]), (1, 1))
        self.rows[0]["receipt"]["usage"].update(value=2, coverage="partial")
        self.rows[1]["receipt"].update(cost=None, billing={"kind": "subscription", "source": "account"})
        self.rows[-1]["conflict"] = True
        self.rows.append(self.rows[0] | dict(attemptId="9"*32, previous=self.rows[0]["attemptId"], receipt=None))
        meters = self.tool.consumption(self.rows)
        self.assertEqual((meters["retries"], meters["pending"], meters["known"], meters["subscriptions"],
                          meters["conflicts"]), (1, 1, 6, 1, 1))
        self.assertEqual(meters["meters"]["tokens"], {"total": 2, "measured": 4, "partial": 1})
        self.assertEqual(meters["meters"]["USD"], {"total": 26, "measured": 3, "partial": 0})

    def test_clocks_hold_only_the_affected_result_and_never_guess_at_ends(self):
        for where in ("assignment", "wait", "acceptance", "clock", "recovered", "review"):
            with self.subTest(where=where):
                entries = self.data["example"](self.now)["journal"]
                kind = {"assignment": "lane.assigned", "wait": "check.started", "clock": "check.started",
                        "acceptance": "finish.met", "recovered": "candidate.merged", "review": "review.round"}[where]
                event = next(e for e in entries if e["kind"] == kind)
                if where == "clock":
                    event["origin"] = {"seat": "elsewhere"}
                elif where == "recovered":
                    event["occurredAt"] = None
                elif where == "review":
                    event["data"]["finishedAt"] = entries[0]["at"]
                elif where == "wait":
                    event["at"] = entries[0]["at"]
                else:
                    entries.remove(event)
                result = self.history.timeline(dict(self.doc, journal=entries))
                self.assertEqual(result["elapsedMs"], None if where == "acceptance" else 600_000)
                self.assertEqual(result["taskMs"], None if where in ("assignment", "recovered") else 840_000)
                if where in ("clock", "wait"):
                    self.assertIsNone(result["waitMs"])
                if where == "review":
                    self.assertIsNone(result["reviewMs"])
        result = self.history.timeline(dict(self.doc, journal=[]))
        self.assertTrue(all(result[k] is None for k in ("taskMs", "elapsedMs", "waitMs", "reviewMs")))

    def test_merge_release_application_and_verification_are_independent(self):
        last = self.doc["journal"][-1]
        proof = {}
        for name, event in (("merged", "integration.landed"), ("released", "release.finished"),
                            ("applied", None), ("verified", None)):
            if event:
                self.doc["journal"].append(dict(last, kind=event, data={"head": "a" * 40, "target": "main"}))
            else:
                proof[name] = True
            status = self.history.timeline(self.doc, external=proof)["status"]
            flags = list(status)
            self.assertEqual([field for field in flags if status[field]], flags[:flags.index(name)+1])
        self.doc["journal"][-1]["data"]["failedAt"] = "release"
        self.assertFalse(self.history.timeline(self.doc)["status"]["released"])
        self.assertTrue(self.history.timeline(self.doc)["status"]["merged"])

    def test_meter_gap_removes_conclusions_even_when_the_study_claims_success(self):
        for state in ("measured", "absent", "restored", "unaudited", "expired", "foreign"):
            with self.subTest(state=state):
                self.setUp()
                if state == "absent":
                    self.rows[-1]["receipt"]["cost"] = None
                if state == "expired":
                    self.rows[-1]["receipt"]["endedAt"] = self.now - 30 * self.data["DAY"]
                if state == "foreign":
                    self.rows[-1]["delivery"] = "OTHER"
                result = self.compare(None if state == "unaudited" else "economy")
                complete = state in ("measured", "restored")
                self.assertEqual(result["verdict"], "recommend" if complete else "inconclusive")
                self.assertEqual(result["savings"], {"USD": 3} if complete else None)
                self.assertEqual(result["recommendation"], "economy" if complete else None)
                words = self.words(result)
                self.assertEqual("USD 3 less" in words["reason"], complete)
                self.assertEqual("Consider Economy" in words["title"], complete)
                self.assertEqual("2/3" in words["reason"], not complete and state != "unaudited")
                self.assertEqual(result["selected"]["attempts"], 3)
                self.assertFalse(result["changeDefaults"])
                if state == "unaudited":
                    self.assertIn("unaudited", result["reasons"])
                else:
                    self.assertEqual(result["selected"]["metered"], 3 if complete else 2)
                    self.assertEqual("meter-gap" in result["reasons"], not complete)
        self.study["outcomes"][-1]["receipts"] = [dict(attemptId=self.rows[-1]["attemptId"],
                                                          cost=self.rows[-1]["receipt"]["cost"])]
        with self.assertRaises(ValueError):
            self.compare()

    def test_frozen_quality_timing_and_confirmation_rules_each_have_a_control(self):
        for change, reason in (("threshold", "sparse"), ("one-pair", "sparse"), ("immature", "immature"),
                               ("different", "unmatched"), ("conflict", "conflict"), ("duplicate", "conflict"),
                               ("effort", "unconfirmed"), ("identity", "unconfirmed"), ("mixed", "currency"),
                               ("critical", "critical"), ("lower", "correct"), ("future", "future-evidence")):
            with self.subTest(change=change):
                self.setUp()
                self.assertEqual(self.compare()["verdict"], "recommend")
                arm, attempt = self.study["outcomes"][-1], self.rows[-1]
                if change == "threshold":
                    self.study["minimumPairs"] = 3
                if change == "one-pair":
                    self.study["expected"].pop()
                    del self.study["outcomes"][2:]
                    del self.rows[2:]
                if change == "immature":
                    arm["defectsThrough"] = arm["endedAt"]
                if change == "different":
                    arm["risk"] = "low"
                if change == "conflict":
                    attempt["conflict"] = True
                if change == "duplicate":
                    arm["attempts"].append(self.rows[1]["attemptId"])
                if change == "effort":
                    attempt["receipt"]["observed"]["effort"] = None
                if change == "identity":
                    attempt["receipt"]["observed"]["model"] = "other"
                if change == "mixed":
                    attempt["receipt"]["cost"]["unit"] = "EUR"
                if change == "critical":
                    self.study["scores"][0]["critical"] = 1
                if change == "lower":
                    self.study["scores"][13]["correct"] = 1
                if change == "future":
                    self.study["asOf"] += 1
                report = self.compare()
                self.assertEqual(report["verdict"], "inconclusive")
                self.assertIn(reason, report["reasons"])
                self.assertIsNone(report["recommendation"])
                self.assertEqual(report["savings"], {"USD": 3} if reason == "sparse" else None)
                words = self.words(report)
                self.assertEqual(words["title"], "We can’t tell yet")
                self.assertIn(self.history.REASONS[reason], " ".join([words["reason"], *words["details"]]))
                self.assertEqual("Observed difference only" in words["reason"], reason == "sparse")
                if change == "duplicate":
                    self.assertEqual(report["selected"]["gaps"]["conflictingAttempts"], 2)
        self.setUp()
        for row in self.study["outcomes"][1::2]:
            row["endedAt"] -= 100
        for row in self.rows[1:4:2]:
            row["receipt"]["cost"]["value"] += 3
        speed = self.compare()
        self.assertEqual(speed["verdict"], "recommend")
        self.assertIsNone(speed["savings"])
        self.assertEqual(speed["selected"]["medianElapsedMs"], 599900)
        self.assertIn("same measured cost", self.words(speed)["reason"])
        self.study = self.data["pilot"]()
        result = self.compare(None)
        self.assertEqual(result["completedPairs"], 12)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIsNone(result["savings"])
        self.assertIn("no-live-cohort", result["reasons"])
        self.assertIn("12/12 pilot pairs", self.words(result)["reason"])
        self.assertIn("No matched live cohort, 14-day follow-up or live cost meters", self.words(result)["reason"])
        self.assertIsNone(result["recommendation"])

    def test_work_must_match_its_cohort_or_be_linked_to_the_matching_assignment(self):
        self.assertEqual(self.compare()["recommendation"], "economy")
        for index, field, value in ((1, "role", "executor"), (1, "stage", "story-review"),
                                    (-1, "parent", self.rows[1]["assignmentId"]), (-1, "story", "OTHER"),
                                    (1, "previous", "f"*32)):
            with self.subTest(field=field, value=value):
                self.setUp()
                self.rows[index][field] = value
                result = self.compare()
                self.assertIsNone(result["recommendation"])
                self.assertIsNone(result["savings"])
                self.assertIn("unconfirmed", result["reasons"])
        self.setUp()
        retry = self.rows[-1] | {"attemptId": "a"*32, "previous": self.rows[-1]["attemptId"]}
        self.rows.append(retry)
        self.assertIn("attempt-gap", self.compare()["reasons"])
        self.assertIsNone(self.compare()["recommendation"])
        self.study["outcomes"][-1]["attempts"].append(retry["attemptId"])
        self.assertEqual(self.compare()["savings"], {"USD": 2.5})

    def workspace(self):
        import contextlib
        from unittest.mock import patch
        stack = self.enterContext(contextlib.ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve() / "shop"
        study, rows = self.data["setup"](root)
        stack.enter_context(contextlib.chdir(root))
        stack.enter_context(patch.object(self.tool.rehearse, "dashboard_installation", return_value={"profile": "fixture"}))
        stack.enter_context(patch.object(self.tool.pairing, "terminal", return_value=True))
        args = self.tool.arguments([self.delivery, "--study", ".git/fixture/study.json", "--frozen", str(self.frozen)])
        reader = self.tool.Reader(args)
        first = reader.read()
        self.assertEqual(first["report"]["comparison"]["verdict"], "inconclusive")
        self.assertIn("unaudited", first["report"]["comparison"]["reasons"])
        self.assertIsNone(first["report"]["comparison"]["savings"])
        reader.save("audit", "economy", first["sourceRevision"])
        self.assertEqual(reader.read()["report"]["comparison"]["recommendation"], "economy")
        return reader, root / ".git/model-observations/v1.json", rows, study

    def test_refresh_and_reopen_after_expiry_purge_conflict_replacement_and_disputed_review(self):
        reader, store, rows, study = self.workspace()
        write = self.data["write"]
        original = store.read_bytes()
        for change in ("purge", "expire", "receipt", "role", "score", "revoke"):
            with self.subTest(change=change):
                complete = reader.read()
                self.assertEqual(complete["report"]["comparison"]["savings"], {"USD": 3})
                audit = reader.audit.read_bytes()
                original = store.read_bytes()
                raw = json.loads(original)
                last = raw["attempts"][-1]
                if change == "expire":
                    last["receipt"]["endedAt"] = 1
                    write(store, raw)
                    self.tool.observer.record("purge", "unrelated")
                if change == "purge":
                    self.assertEqual(self.tool.observer.record("purge", "consultation")["purged"], 1)
                if change == "receipt":
                    last["receipt"]["cost"]["value"] = 0
                    write(store, raw)
                if change == "role":
                    raw["attempts"][1]["role"] = "executor"
                    write(store, raw)
                if change == "score":
                    write(reader.args.study, dict(study, minimumPairs=3))
                if change == "revoke":
                    reader.save("withdraw", None, complete["sourceRevision"])
                for source in (reader, self.tool.Reader(reader.args)):
                    context = source.read()
                    view = self.tool.compare(context, {})
                    result = view["comparison"]
                    self.assertIsNone(result["savings"])
                    self.assertIsNone(result["recommendation"])
                    self.assertEqual(result["verdict"], "inconclusive")
                    self.assertEqual(view["timeline"], complete["report"]["timeline"])
                    self.assertNotIn("USD 3 less", self.tool.describe(view))
                    if change in ("purge", "expire"):
                        self.assertEqual(result["selected"]["metered"], 2)
                        self.assertEqual(result["selected"]["attempts"], 3)
                        self.assertIn("meter-gap", result["reasons"])
                        self.assertIn("2/3", self.tool.describe(view))
                        self.assertEqual(view["consumption"]["known"], 4)
                    self.assertNotIn("attemptId", json.dumps(view))
                with self.assertRaises(ValueError):
                    reader.save("save", "economy", complete["sourceRevision"])
                self.assertFalse(reader.draft.exists())
                store.write_bytes(original)
                reader.audit.write_bytes(audit)
                reader.audit.chmod(0o600)
                write(reader.args.study, study)
        self.assertEqual(reader.read()["report"]["comparison"]["verdict"], "recommend")

    def test_only_the_reviewed_terminal_draft_survives_a_lost_reply_and_never_changes_defaults(self):
        from unittest.mock import patch
        reader, store, rows, study = self.workspace()
        root = reader.root
        defaults = dict(intelligence="balanced", assurance="thorough", autonomy="guided", concurrency=3)
        def fresh(name):
            proposal = self.tool.strategy.propose(dict(version=1, delivery=name, outcome="Add a filter"))
            return dict({k: v["value"] for k, v in proposal["choices"].items()},
                        concurrency=proposal["concurrency"]["value"])

        self.assertEqual(fresh("before"), defaults)
        original = self.tool.model.pin("current")
        first = reader.read()
        self.assertEqual(first["report"]["defaults"], defaults)
        self.assertEqual(first["report"]["rework"]["repairs"], 2)
        self.assertEqual(first["report"]["rework"]["consultations"], [{"task": "SHOP-2", "outcome": "advice"}])
        self.assertEqual(first["report"]["consumption"]["meters"]["tokens"]["total"], 0)
        self.assertIsNone(first["report"]["draft"])
        self.assertEqual(fresh("after-viewing"), defaults)
        for value, revision in (("economy", "stale"), ("quality", first["sourceRevision"])):
            with self.assertRaises(ValueError):
                reader.save("save", value, revision)
        with patch.object(self.tool.pairing, "terminal", return_value=False), self.assertRaises(ValueError):
            reader.save("save", "economy", first["sourceRevision"])
        self.assertFalse(reader.draft.exists())
        saved = os.replace
        def lost(*args):
            saved(*args)
            raise OSError("reply lost")

        with patch.object(os, "replace", lost), self.assertRaises(OSError):
            reader.save("save", "economy", first["sourceRevision"])
        reopened = self.tool.Reader(reader.args).read()
        self.assertEqual(reopened["report"]["draft"]["preferences"], dict(defaults, intelligence="economy"))
        self.assertNotIn("USD", reader.draft.read_text())
        self.assertEqual(reader.draft.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            reader.save("save", "economy", first["sourceRevision"])
        self.assertEqual(fresh("after-saving"), defaults)
        # A new registered commit only affects future choices. The original policy pin is immutable.
        policy_path = root / ".agents/model-policy.json"
        self.data["write"](policy_path, dict(json.loads(policy_path.read_text()), posture="quality"))
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.test", "commit", "--no-gpg-sign", "-qam", "Authorized change"],
                       check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        self.data["write"](root / ".git/model-selection/source.json", dict(commit=head))
        self.assertEqual(fresh("after-change"), dict(defaults, intelligence="quality"))
        self.assertEqual(self.tool.model.resume("current", original["policyDigest"])["posture"], "balanced")
        self.assertIsNone(reader.read()["report"]["comparison"]["recommendation"])
        journal = root / ".orchestration/state/journal.jsonl"
        entries = [json.loads(line) for line in journal.read_text().splitlines()]
        entries[0]["at"] = entries[-1]["at"]
        journal.write_text("".join(json.dumps(e)+"\n" for e in entries))
        with self.assertRaises(ValueError):
            reader.read()
        replacement = self.tool.Reader(reader.args).read()["report"]
        self.assertIsNone(replacement["draft"])
        self.assertEqual(replacement["consumption"]["known"], 0)
        self.assertEqual(replacement["rework"], {"repairs": 0, "consultations": []})

    def test_pairing_refuses_untrusted_inputs_and_rechecks_after_a_slow_read(self):
        from unittest.mock import patch
        reader, store, rows, study = self.workspace()
        clock = [10]
        with self.tool.HistoryDashboard(reader.read, clock=lambda: clock[0]) as panel:
            code, request = panel.begin()
            self.assertTrue(panel.authorize(code))
            access = panel.complete(code, request)
            self.assertEqual(access["status"], "approved")
            proof = {k: access[k] for k in ("grant", "scope", "proof")}
            body = dict(proof, serial=1, edit=None)
            self.assertEqual(panel.request("/read", body)[0], 200)
            for path, sent in (("/read", body), ("/read", dict(body, serial=2, edit={})),
                               ("/read", dict(body, scope="other", serial=2)), ("/save", proof),
                               ("/read", dict(body, study="other", serial=2)), ("/audit", proof)):
                self.assertEqual(panel.request(path, sent)[0], 403)
            def revoke_while_reading():
                view = reader.read()
                panel.revoke()
                return view
            with patch.object(panel, "read", revoke_while_reading):
                self.assertEqual(panel.request("/read", dict(body, serial=2)), self.tool.pairing.DENIED)
            self.assertEqual(panel.request("/access", proof)[0], 403)
            self.assertFalse(reader.draft.exists())
            code, request = panel.begin()
            self.assertTrue(panel.authorize(code))
            credential = panel.complete(code, request)
            clock[0] += 301
            self.assertEqual(panel.request("/access", {k:credential[k] for k in proof})[0], 403)
        reader.args.study.chmod(0o644)
        self.assertIsNone(reader.read()["report"]["comparison"])
        reader.args.study.chmod(0o600)
        self.assertEqual(reader.read()["report"]["comparison"]["verdict"], "recommend")
        link = reader.args.study.with_name("other.json")
        link.symlink_to(reader.args.study.resolve())
        reader.args.study = link
        self.assertIsNone(reader.read()["report"]["comparison"])
        with patch.object(self.tool.rehearse, "dashboard_installation", side_effect=ValueError()):
            with self.assertRaises(ValueError):
                reader.read()
        reader.args.study = link.resolve()
        with patch.object(self.tool.rehearse, "dashboard_installation", return_value={"profile": "another generation"}):
            self.assertIsNone(reader.read()["report"]["comparison"]["recommendation"])
        self.assertFalse(reader.draft.exists())
