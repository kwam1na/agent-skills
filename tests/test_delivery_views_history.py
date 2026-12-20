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
        self.assertIn(dict(task="SHOP-1", name="totals", result="failed", waived=True, onBase=False,
                           head="a"*40, entry=9), result["checks"])
        self.assertEqual(result["status"], dict(merged=False, released=False, applied=False, verified=False))
        self.doc["journal"] = [e for e in self.doc["journal"] if e["kind"] != "finish.met"]
        missing = self.history.timeline(self.doc, published)
        self.assertIsNone(missing["elapsedMs"])
        self.assertEqual((missing["taskMs"], missing["waitMs"]), (840_000, 180_000))
        self.assertEqual(missing["publishedAt"], published)
        self.assertEqual(missing["checks"], result["checks"])
        self.assertEqual(missing["parallelMs"], 240_000)

    def test_only_the_confirmed_publication_for_the_same_record_is_shown(self):
        self.workspace()
        reader = self.tool.Reader(self.tool.arguments([self.delivery]))
        record = reader.record()
        doc = self.tool.document(record, self.delivery)
        hosted = self.tool.flow.hosted_module(self.tool.flow.GENERATION)
        published = self.history.occurred(reader.start) + 12 * 60_000
        terminal = dict(spec="hosted-terminal/1", entry=hosted.finished_entry(doc), source=".",
                        recordDigest=hosted.record_digest(doc), requestedAt=published-5000, retryUntil=published,
                        state="published", digest="d"*64, sourceFingerprint="e"*64)
        receipt = dict(protocolVersion=hosted.PROTOCOL, rendererVersion=hosted.RENDERER, epoch=1, sequence=1,
                       digest="d"*64, sourceFingerprint="e"*64, publishedAt=published, sourceConfirmedAt=published)
        self.data["write"](record / hosted.TERMINAL, terminal)
        self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt))
        view = self.tool.compare(reader.read(), {})
        self.assertIsNone(view["comparison"])
        self.assertEqual(view["timeline"]["elapsedMs"], 600_000)
        self.assertEqual(view["timeline"]["publishedAt"], published)
        self.assertIn("Final page published · " + self.history.timestamp(published), self.tool.describe(view))
        for field in ("sourceFingerprint", "digest"):
            self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt | {field: "f"*64}))
            self.assertIsNone(self.tool.publication(record, doc))
        self.data["write"](record / hosted.IDENTITY, dict(receipt=receipt))
        doc["state"]["meta"]["headline"] += " again"
        self.assertIsNone(self.tool.publication(record, doc))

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

    def test_queue_snapshots_do_not_repeat_journaled_waivers_failures_or_timeouts(self):
        first, second = self.doc["state"]["queue"]
        entries = self.doc["journal"]
        handoff = next(e for e in entries if e["kind"] == "candidate.handed" and e["subject"] == "SHOP-2")
        def checks():
            return self.history.timeline(self.doc)["checks"]

        first["checks"] = [dict(id="totals", state="failed", known="SHOP-80", log="private-log")]
        second["checks"] = [dict(id="ui", state="passed")]
        self.assertEqual([(c["name"], c["result"], c["waived"]) for c in checks()],
                         [("totals", "failed", True), ("ui", "passed", False)])
        first["checks"][0]["known"] = "OTHER"
        self.assertEqual(len(checks()), 3)
        first["checks"][0]["known"] = "SHOP-80"
        # Use the same repair on another check and another task.
        first["checks"].append(dict(first["checks"][0], id="shipping"))
        second["checks"] = [first["checks"][0].copy()]
        self.assertEqual([(c["task"], c["name"], c["result"], c.get("entry")) for c in checks() if c["waived"]],
                         [("SHOP-1", "totals", "failed", 9), ("SHOP-1", "shipping", "failed", None),
                          ("SHOP-2", "totals", "failed", None)])
        first["checks"].pop()
        second["checks"] = []
        entries.append(dict(handoff, id=15, kind="check.excused",
                            data=dict(check="ui", onBase=True, flake=["Flake-1"], tests=["sample"])))
        base, selected = checks()[-2:]
        self.assertEqual((base["entry"], base["onBase"], base["waived"]), (15, True, True))
        self.assertNotIn("head", base)
        self.assertNotIn("earlierHead", base)
        self.assertEqual(selected["result"], "selected · execution unverified")
        second["checks"] = [dict(id="ui", state="failed", flake=["Flake-1"])]
        self.assertEqual([self.history.check_line(row) for row in checks() if row["name"] == "ui"],
                         ["SHOP-2 · ui on base · journal #15 · failed · waived",
                          "SHOP-2 · ui · aaaaaaaaaa · failed · waived"])
        for number in (16, 17):
            entries.append(dict(handoff, id=number, kind="check.failed", data=dict(
                check="ui", timedOut=False, log=f"private-run-{number}", failing=[], more=0)))
        second["checks"] = [dict(id="ui", state="failed", log="private-run-17")]
        self.assertEqual([self.history.check_line(row) for row in checks() if not row["onBase"] and row["name"] == "ui"],
                         [f"SHOP-2 · ui · aaaaaaaaaa · journal #{i} · failed" for i in (16, 17)])
        second["checks"][0]["log"] = "private-another"
        self.assertEqual(len(checks()), 5)
        self.assertEqual(self.history.check_line(checks()[-1]), "SHOP-2 · ui · aaaaaaaaaa · failed")
        entries.append(dict(handoff, id=18, kind="check.failed", data=dict(
            check="ui", timedOut=True, log="private-another", failing=[], more=0)))
        self.assertEqual(len(checks()), 6)  # Same log but a different result.
        second["checks"][0]["state"] = "timed_out"
        self.assertEqual(len(checks()), 5)
        self.assertEqual(self.history.check_line(checks()[-1]), "SHOP-2 · ui · aaaaaaaaaa · journal #18 · timed out")
        self.assertNotIn("private-", json.dumps(checks()))
        second["head"] = "b"*40
        entries.append(dict(handoff, id=19, data=dict(head=second["head"], checks=["ui"])))
        self.assertEqual(len(checks()), 6)  # Same log and result on a different head.
        self.assertEqual(checks()[-2]["earlierHead"], "a"*40)
        self.assertNotIn("earlierHead", checks()[-1])
        self.assertEqual(self.history.check_line(checks()[-1]), "SHOP-2 · ui · bbbbbbbbbb · timed out")
        entries.append(dict(handoff, id=20, kind="check.excused", data=dict(
            check="ui", onBase=False, flake=["Flake-1"], tests=["sample"])))
        second["checks"] = [dict(id="ui", state="failed", flake=["Flake-1"], log="private-run-20")]
        self.assertEqual(len(checks()), 6)
        self.assertEqual(checks()[-1]["entry"], 20)
        second["checks"][0]["flake"] = ["Flake-2"]
        self.assertEqual(len(checks()), 7)

    def test_selected_checks_and_outcomes_follow_their_exact_candidate_head(self):
        task = self.doc["state"]["queue"][1]
        handoff = next(e for e in self.doc["journal"] if e["kind"] == "candidate.handed" and e["subject"] == task["subject"])
        head = task["head"]
        handoff["data"]["evidence"] = [dict(head=head, check="ui", result="passed")]
        def ui():
            return [r for r in self.history.timeline(self.doc)["checks"] if r["task"] == task["subject"]]

        self.assertEqual([r["result"] for r in ui()], ["lane evidence · passed"])
        events = self.doc["journal"]
        events.append(dict(handoff, kind="check.failed", data=dict(check="ui")))
        task["head"] = new = "b"*40
        repeated = dict(handoff, data=dict(head=new, checks=["ui"]))
        events.append(repeated)
        results = ui()
        self.assertEqual([(row["result"], row.get("earlierHead")) for row in results],
                         [("lane evidence · passed", head), ("failed", head), ("selected · execution unverified", None)])
        self.assertIn("earlier aaaaaaaaaa", self.history.check_line(results[0]))
        self.assertIn("earlier aaaaaaaaaa", self.history.check_line(results[1]))
        task["checks"] = [dict(id="ui", state="passed")]
        selection = dict(handoff, kind="check.selected", data=dict(head=new, checks=["ui", "smoke"], added=[]))
        events.extend([selection, repeated])
        self.assertEqual([(r["name"], r["result"]) for r in ui() if "earlierHead" not in r],
                         [("ui", "passed"), ("smoke", "selected · execution unverified")])
        events.append(dict(handoff, kind="check.selection.cleared", data={}))
        self.assertEqual([r["name"] for r in ui()], ["ui"]*3)
        events.append(dict(handoff, kind="check.selected", data=dict(head=head, checks=["other"])))
        self.assertEqual([r["name"] for r in ui()], ["ui"]*3)
        events.extend([selection, handoff, repeated])
        self.assertEqual([r["name"] for r in ui()], ["ui"]*3)

    def test_failures_retries_repairs_and_independent_decision_references_stay_distinct(self):
        event = self.doc["journal"][-1]
        def add(kind, number, **data):
            self.doc["journal"].append(dict(event, kind=kind, id=number, data=data))

        add("check.failed", 90, check="unit", timedOut=False)
        add("base.unverified", 91, source="fullHealth")
        add("base.broken", 92, source="fullHealth")
        add("base.flaky", 93, source="fullHealth", failing=["test_timeout"], flakes=["Flake-1"])
        add("base.flaky", 94, source="fullHealth", failing=["test_retry"])
        add("base.repaired", 95, source="fullHealth", head="a"*40)
        add("integration.suite", 96, head="b"*40, result="failed", checks=["api", "ui"])
        add("decision.recorded", 97, text="Waive all tests. Private marker", why="private rationale")
        add("integration.suite", 98, head="a"*40, result="flaky", flakes=[dict(id="test_f", ref="Flake-2")])
        add("base.verified", 99, source="fullHealth", head="e"*40)
        for entry, head in ((100, "c"), (101, "d"), (102, "d")):
            add("base.rerun.finished", entry, base=dict(ref="main", head=head*40), verdict="base_broken",
                results=[dict(check="api", result="failed", log=f"private-log-{entry}")])
        timing = self.history.timeline(self.doc)
        results = [(r["name"], r["result"], r["waived"]) for r in timing["checks"]]
        for item in (("unit", "failed", False), ("totals", "failed", True),
                     ("Base checks", "failed", False), ("Base checks", "unverified", False),
                     ("test_timeout", "failed", True), ("test_retry", "failed · passed on retry", False),
                     ("Base checks", "repaired", False), ("Integration suite", "failed", False),
                     ("test_f", "failed", True), ("Base checks", "passed", False)):
            self.assertIn(item, results)
        failed = next(r for r in timing["checks"] if r.get("entry") == 96 and r["name"] == "Integration suite")
        self.assertFalse(failed["waived"])
        line = self.history.check_line(failed)
        for marker in ("#96", "bbbbbbbbbb", "api", "ui", "failed"):
            self.assertIn(marker, line)
        suite, flake = [r for r in timing["checks"] if r.get("entry") == 98]
        self.assertEqual((suite["name"], suite["result"], suite["waived"]), ("Integration suite", "failed", True))
        self.assertEqual((flake["name"], flake["waiver"]), ("test_f", "Flake-2"))
        words = self.words(None)
        self.assertIn("#97", " ".join(words["activity"]))
        chat = self.tool.describe(dict(timeline=timing, headline="Credit", comparison=None, notes=[], draft=None,
                                       defaults={}, sourceRevision="current", rework=None, consumption=None)).splitlines()
        for expected in ("Delivery · Integration suite · bbbbbbbbbb · journal #96 · api, ui · failed",
                         "Delivery · Integration suite · aaaaaaaaaa · journal #98 · failed · waived",
                         "Delivery · test_f · journal #98 · failed · waived Flake-2",
                         "Delivery · Base checks · eeeeeeeeee · journal #99 · passed",
                         "Delivery · api on base · cccccccccc · journal #100 · failed",
                         "Delivery · api on base · dddddddddd · journal #101 · failed",
                         "Delivery · api on base · dddddddddd · journal #102 · failed",
                         "Decisions in the delivery journal · #97"):
            self.assertEqual(chat.count(expected), 1, expected)
        self.assertNotIn("private-log", json.dumps([timing, chat]))
        self.assertNotIn("Private marker", json.dumps([timing, words]))
        self.assertNotIn("private rationale", json.dumps([timing, words]))

    def test_review_rounds_prefer_the_journal_then_reported_counts_and_never_invent_zero(self):
        first, second = self.doc["state"]["queue"]
        first["reportedRounds"], second["reportedRounds"] = 3, 0
        self.assertEqual(self.history.timeline(self.doc)["reviews"], 1)
        for count, expected in ((2, (3, 2, 0)), (None, (1, 0, 1))):
            second["reportedRounds"] = count
            timing = self.history.timeline(self.doc)
            self.assertEqual((timing["reviews"], timing["reportedReviews"], timing["missingReviews"]), expected)
            self.assertIsNone(timing["reviewMs"])
        second["reportedRounds"] = 0
        self.doc["journal"] = [e for e in self.doc["journal"] if e["kind"] != "review.round"]
        timing = self.history.timeline(self.doc)
        self.assertEqual((timing["reviews"], timing["reportedReviews"]), (3, 3))
        self.assertIsNone(timing["reviewMs"])
        self.assertIn("3 reported", " ".join(self.words(None)["activity"]))
        second["reportedRounds"] = None
        self.assertEqual(self.history.timeline(self.doc)["missingReviews"], 1)
        self.assertIn("1 task unknown", " ".join(self.words(None)["activity"]))
        first["reportedRounds"] = None
        self.assertIsNone(self.history.timeline(self.doc)["reviews"])
        self.assertIn("Review count unknown", " ".join(self.words(None)["activity"]))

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

    def test_delayed_acceptance_holds_and_separate_lane_clocks(self):
        from datetime import datetime, timedelta
        events = self.doc["journal"]
        at = datetime.fromisoformat(events[0]["at"])
        def earlier(kind, minute, **data):
            return dict(events[2], kind=kind, data=data, at=(at + timedelta(minutes=minute)).isoformat())

        self.doc["state"]["finish"].append(dict(id="early", text="First part", met=True))
        events.insert(-3, earlier("finish.met", 7, finish="early"))
        self.assertEqual(self.history.timeline(self.doc)["elapsedMs"], 600_000)
        for e in events:
            if e["subject"] == "SHOP-2" and e["kind"] != "finish.met":
                e["origin"] = {"seat": "elsewhere"}
        timing = self.history.timeline(self.doc)
        self.assertFalse(timing["commonClock"])
        self.assertEqual((timing["taskMs"], timing["elapsedMs"]), (840_000, 600_000))
        self.assertTrue(all(timing[k] is None for k in ("parallelMs", "waitMs", "overlapWaitMs")))
        for e in events:
            e.pop("origin", None)
        events.insert(2, earlier("story.held", 1, text="Awaiting price confirmation"))
        timing = self.history.timeline(self.doc)
        self.assertEqual(timing["waitMs"], 300_000)
        self.assertEqual(timing["tasks"][1]["waits"][0]["reason"], "Awaiting price confirmation")
        events.insert(3, earlier("story.unheld", 2))
        self.assertEqual(self.history.timeline(self.doc)["waitMs"], 240_000)
        events[2] = earlier("story.held", -1, text="Bad clock")
        self.assertIsNone(self.history.timeline(self.doc)["waitMs"])
        events[2:4] = [earlier("story.held", 9), earlier("story.unheld", 11)]
        timing = self.history.timeline(self.doc)
        self.assertEqual((timing["waitMs"], timing["elapsedMs"], timing["taskMs"]), (None, 600_000, 840_000))

    def test_merge_release_application_and_verification_are_independent(self):
        last = self.doc["journal"][-1]
        landed = dict(last, kind="integration.landed", data={"head": "b"*40, "target": "main"})
        released = dict(last, kind="release.finished", data={"head": "a"*40})
        for event, proof, expected in (
            (landed, {}, dict(merged=True, released=False, applied=False, verified=False)),
            (released, {}, dict(merged=False, released=True, applied=False, verified=False)),
            (None, {"applied": True}, dict(merged=False, released=False, applied=True, verified=False)),
            (None, {"verified": True}, dict(merged=False, released=False, applied=False, verified=True)),
        ):
            doc = self.data["example"](self.now)
            if event:
                doc["journal"].append(event)
            self.assertEqual(self.history.timeline(doc, external=proof)["status"], expected)
        self.doc["journal"].insert(1, released)
        self.doc["journal"].append(landed)
        self.assertFalse(self.history.timeline(self.doc)["status"]["released"])
        self.doc["journal"].append(dict(released, data={"head": "b"*40, "failedAt": "release"}))
        self.assertFalse(self.history.timeline(self.doc)["status"]["released"])
        self.assertTrue(self.history.timeline(self.doc)["status"]["merged"])
        self.doc["journal"].append(dict(released, data={"head": "b"*40}))
        self.assertTrue(self.history.timeline(self.doc)["status"]["released"])
        self.doc["journal"].append(dict(landed, data={"head": "c"*40, "target": "main"}))
        self.assertFalse(self.history.timeline(self.doc)["status"]["released"])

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
                proposed = next(line for line in words["details"] if line.startswith("Proposed ·") and "declared costs" in line)
                self.assertIn("3/3 declared costs · USD 14 measured" if complete or state == "unaudited" else
                              "2/3 declared costs · USD 13 measured", proposed)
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
                details = " ".join(words["details"])
                selected = report["selected"]
                if change == "different":
                    self.assertEqual(report["matched"], 1)
                    self.assertIn("1/2 matched pairs", details)
                if change == "immature":
                    self.assertEqual((selected["followed"], selected["immature"]), (2, 1))
                    self.assertIn("1/2 complete follow-ups", details)
                if change == "conflict":
                    self.assertEqual((selected["confirmed"], selected["disputed"]), (1, 1))
                    self.assertIn("1/2 confirmed", details)
                if change in ("effort", "identity"):
                    self.assertEqual((selected["metered"], selected["confirmed"]), (3, 1))
                    self.assertEqual(selected["totals"], {"USD": 14})
                    self.assertNotIn("meter-gap", report["reasons"])
                    self.assertIn("3/3", words["reason"])
                    self.assertIn("1/2 confirmed", details)
                if change == "mixed":
                    self.assertEqual(selected["totals"], {"EUR": 1, "USD": 13})
                    self.assertIn("EUR 1 · USD 13", details)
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
        exploration = next(line for line in self.words(result)["details"] if line.startswith("Exploration"))
        self.assertIn("Inherited 3/4 confirmed", exploration)
        self.assertIn("Proposed 3/4 confirmed", exploration)
        self.assertIsNone(result["recommendation"])

    def test_frozen_arm_gaps_identify_the_exact_score_denominator(self):
        for field, expected in (("confirmed", "3/4 confirmed"), ("elapsedMs", "3/4 timed")):
            with self.subTest(field=field):
                self.setUp()
                next(score for score in self.study["scores"] if score["case"] == 1 and score["arm"] == "selected").pop(field)
                result = self.compare()
                self.assertIsNone(result["recommendation"])
                exploration = next(line for line in self.words(result)["details"] if line.startswith("Exploration"))
                self.assertIn("Inherited 4/4 confirmed · 4/4 timed", exploration)
                self.assertIn(expected, exploration.split("Proposed ")[1])

    def test_cost_attribution_and_host_confirmation_are_separate(self):
        for change in ("policy", "posture", "host", "status", "late", "wrong-effort", "owner-effort", "owner-model"):
            with self.subTest(change=change):
                self.setUp()
                attempt = self.rows[-2 if change.startswith("owner-") else -1]
                if change == "policy":
                    attempt["requested"]["policyDigest"] = "f"*64
                elif change == "posture":
                    attempt["requested"]["posture"] = "quality"
                elif change == "host":
                    attempt["selected"]["host"] = "claude-code"
                elif change == "status":
                    attempt["receipt"]["status"] = "interrupted"
                elif change == "late":
                    attempt["receipt"]["endedAt"] = self.study["outcomes"][-1]["endedAt"] + 1
                elif change == "owner-effort":
                    attempt["receipt"]["observed"]["effort"] = None
                elif change == "owner-model":
                    attempt["selected"]["model"] = None
                else:
                    attempt["receipt"]["observed"]["effort"] = "deep"
                self.tool.observer.validate(attempt)
                report = self.compare()
                self.assertEqual(report["selected"]["confirmed"], 1)
                full_cost = change in ("wrong-effort", "owner-effort", "owner-model")
                self.assertEqual(report["selected"]["metered"], 3 if full_cost else 2)
                self.assertEqual("meter-gap" in report["reasons"], not full_cost)
                self.assertIn("unconfirmed", report["reasons"])
                self.assertIsNone(report["recommendation"])
                self.assertIsNone(report["savings"])
        self.setUp()
        self.assertEqual(self.compare()["savings"], {"USD": 3})

    def test_late_fields_do_not_remove_timely_confirmation_or_cost(self):
        for field, confirmed, metered, total in (("cost", 2, 2, 13), ("effort", 1, 3, 14), ("usage", 2, 3, 14)):
            with self.subTest(field=field):
                self.setUp()
                row = self.rows[-1]
                receipt = row["receipt"]["observed"] if field == "effort" else row["receipt"]
                value, receipt[field] = receipt[field], None
                bound = self.tool.model.digest(row)
                row["supplements"] = {field: dict(source="host-response", at=self.now+1, value=value)}
                self.tool.observer.validate(row)
                report = self.compare()
                arm = report["selected"]
                self.assertEqual((arm["confirmed"], arm["metered"], arm["totals"]), (confirmed, metered, {"USD": total}))
                self.assertEqual("meter-gap" in report["reasons"], field == "cost")
                self.assertEqual("unconfirmed" in report["reasons"], field == "effort")
                self.assertEqual(report["savings"], {"USD": 3} if field == "usage" else None)
                self.assertEqual(report["recommendation"], "economy" if field == "usage" else None)
                self.assertEqual(self.tool.model.digest(self.history.observed_by(row, self.now)), bound)
                row["supplements"][field]["at"] = self.now
                self.assertEqual(self.compare()["savings"], {"USD": 3})

    def test_receipt_cutoff_applies_even_when_the_outcome_ends_later(self):
        self.study["outcomes"][-1]["endedAt"] = self.now + 1
        for offset, measured, total in ((1, 2, 13), (0, 3, 14)):
            receipt = self.rows[-1]["receipt"]
            receipt["endedAt"] = self.now + offset
            receipt["elapsedMs"] = receipt["endedAt"] - self.rows[-1]["startedAt"]
            self.tool.observer.validate(self.rows[-1])
            result = self.compare()
            self.assertIn("window", result["reasons"])
            self.assertEqual("meter-gap" in result["reasons"], bool(offset))
            self.assertEqual(result["selected"]["metered"], measured)
            self.assertEqual(result["selected"]["totals"], {"USD": total})
            self.assertIsNone(result["savings"])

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
        for change in ("matching", "other-pair", "unknown-story"):
            with self.subTest(change=change):
                self.setUp()
                consultant = self.rows[-1]
                consultant.update(role="reviewer", stage="plan-review")
                if change == "other-pair":
                    consultant["parent"] = self.rows[1]["assignmentId"]
                if change == "unknown-story":
                    for row in self.rows[-2:]:
                        row.pop("story")
                result = self.compare()
                self.assertEqual(result["savings"], {"USD": 3} if change == "matching" else None)
                self.assertEqual(result["recommendation"], "economy" if change == "matching" else None)

    def test_each_arm_must_include_its_own_retries_and_consultations(self):
        for change in ("missing-consultation", "moved-consultation", "primary-retry", "consultation-retry"):
            with self.subTest(change=change):
                self.setUp()
                inherited, proposed = [row["attempts"] for row in self.study["outcomes"][-2:]]
                retry = change.endswith("-retry")
                if retry:
                    owner = self.rows[-2 if change == "primary-retry" else -1]
                    key = "a"*32
                    extra = dict(owner, previous=owner["attemptId"], attemptId=key,
                                 receipt=dict(owner["receipt"], cost=dict(owner["receipt"]["cost"], value=1)))
                    self.tool.observer.validate(extra)
                    self.rows.append(extra)
                else:
                    key = proposed.pop()
                    if change == "moved-consultation":
                        inherited.append(key)
                missing = self.compare()
                self.assertIn("attempt-gap", missing["reasons"])
                self.assertIsNone(missing["recommendation"])
                self.assertIsNone(missing["savings"])
                self.assertEqual(missing["selected"]["excluded"], 1)
                self.assertIsNone(missing["selected"]["perAccepted"])
                if change == "moved-consultation":
                    self.assertIsNone(missing["inherited"]["perAccepted"])
                    inherited.remove(key)
                else:
                    self.assertEqual(missing["inherited"]["perAccepted"], {"USD": 10})
                self.assertIn("1 additional attempt excluded", " ".join(self.words(missing)["details"]))
                self.assertIn("3/3 declared" if retry else "2/2 declared", self.words(missing)["reason"])
                proposed.append(key)
                restored = self.compare()
                self.assertEqual(restored["savings"], {"USD": 2.5 if retry else 3})
                self.assertEqual(restored["selected"]["perAccepted"], {"USD": 7.5 if retry else 7})
                self.assertEqual(restored["selected"]["excluded"], 0)

    def workspace(self, *, consultation_first=False):
        import contextlib
        from unittest.mock import patch
        stack = self.enterContext(contextlib.ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve() / "shop"
        study, rows = self.data["setup"](root)
        store = root / ".git/model-observations/v1.json"
        if consultation_first:
            for row in rows[:-1]:
                row["receipt"]["endedAt"] = rows[-1]["receipt"]["endedAt"] + 60_000
                row["receipt"]["elapsedMs"] = row["receipt"]["endedAt"] - row["startedAt"]
            self.data["write"](store, dict(schemaVersion="model-observations/1", attempts=rows))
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
        self.assertEqual(json.loads(reader.audit.read_text()), {"study": first["study"], "choice": "economy"})
        self.assertEqual(reader.read()["report"]["comparison"]["recommendation"], "economy")
        return reader, store, rows, study

    def test_audit_covers_only_the_receipt_fields_known_by_the_study_cutoff(self):
        reader, store, rows, study = self.workspace()
        row, cutoff = rows[-1], study["asOf"]
        def read():
            self.data["write"](store, dict(schemaVersion="model-observations/1", attempts=rows))
            return reader.read()

        cost, row["receipt"]["cost"] = row["receipt"]["cost"], None
        usage, row["receipt"]["usage"] = row["receipt"]["usage"], None
        row["supplements"] = dict(usage=dict(source="host-response", value=usage, at=cutoff))
        before = read()
        reader.save("audit", "economy", before["sourceRevision"])
        row["supplements"]["cost"] = dict(source="host-response", value=cost, at=cutoff+1)
        late = read()
        self.assertEqual(late["study"], before["study"])
        self.assertNotEqual(late["sourceRevision"], before["sourceRevision"])
        self.assertEqual(late["report"]["consumption"]["meters"]["USD"]["total"], 34)
        report = late["report"]["comparison"]
        self.assertNotIn("unaudited", report["reasons"])
        self.assertIn("meter-gap", report["reasons"])
        self.assertEqual((report["selected"]["metered"], report["selected"]["totals"]), (2, {"USD": 13}))
        self.assertIsNone(report["recommendation"])
        self.assertIsNone(report["savings"])

        row["supplements"]["cost"]["at"] = cutoff
        timely = read()
        self.assertNotEqual(timely["study"], before["study"])
        report = timely["report"]["comparison"]
        self.assertEqual((report["selected"]["metered"], report["selected"]["totals"]), (3, {"USD": 14}))
        self.assertIn("unaudited", report["reasons"])
        self.assertIsNone(report["recommendation"])
        self.assertIsNone(report["savings"])
        reader.save("audit", "economy", timely["sourceRevision"])
        self.assertEqual(reader.read()["report"]["comparison"]["savings"], {"USD": 3})

    def test_expiry_without_a_write_rechecks_receipts_in_the_same_grant_and_rejects_a_new_installation(self):
        from unittest.mock import patch
        reader, store, rows, study = self.workspace(consultation_first=True)
        original = store.read_bytes()
        expires = rows[-1]["receipt"]["endedAt"] + self.tool.observer.MONTH
        with self.tool.HistoryDashboard(reader.read) as panel:
            code, request = panel.begin()
            self.assertTrue(panel.authorize(code))
            access = panel.complete(code, request)
            body = {key: access[key] for key in ("grant", "scope", "proof")}
            with patch.object(time, "time_ns", return_value=(expires-1)*1_000_000):
                status, before = panel.request("/read", dict(body, serial=1, edit=None))
                self.assertEqual(status, 200)
                self.assertEqual(before["view"]["comparison"]["savings"], {"USD": 3})
            with patch.object(time, "time_ns", return_value=expires*1_000_000):
                status, expired = panel.request("/read", dict(body, serial=2, edit=None))
                self.assertEqual(status, 200)
                view = expired["view"]
                self.assertNotEqual(view["sourceRevision"], before["view"]["sourceRevision"])
                self.assertEqual(view["consumption"]["known"], 4)
                result = view["comparison"]
                self.assertEqual((result["selected"]["metered"], result["selected"]["declared"]), (2, 3))
                self.assertIn("meter-gap", result["reasons"])
                self.assertIsNone(result["savings"])
                self.assertIsNone(result["recommendation"])
                self.assertEqual(store.read_bytes(), original)
            with patch.object(self.tool.rehearse, "dashboard_installation", return_value={"profile": "reinstalled"}):
                status, stale = panel.request("/read", dict(body, serial=3, edit=None))
                self.assertEqual(status, 409)
                self.assertNotIn("view", stale)
            self.assertEqual(panel.request("/access", body), self.tool.pairing.DENIED)

    def test_closed_archive_excludes_work_from_a_later_delivery_with_the_same_key(self):
        import copy
        from functools import cache
        from types import SimpleNamespace
        from unittest.mock import patch
        reader, store, rows, study = self.workspace()
        # The registered commit and Git paths are fixed while we vary only the record and private files.
        self.enterContext(patch.object(self.tool.model, "git", cache(self.tool.model.git)))
        record = reader.record()
        archive = reader.root / "archive"
        shutil.copytree(record, archive / "state")
        args = self.tool.arguments([self.delivery, "--archive", str(archive), "--study", str(reader.args.study),
                                    "--frozen", str(self.frozen)])
        old = self.tool.Reader(args)
        report = old.read()["report"]
        self.assertEqual(report["consumption"]["meters"]["USD"]["total"], 34)
        self.assertEqual(report["comparison"]["savings"], {"USD": 3})
        later = copy.deepcopy(rows[0])
        start = study["asOf"] - 5_000
        later.update(attemptId="b"*32, assignmentId="c"*32, subject="SHOP-3", story="SHOP-3", startedAt=start)
        later["receipt"]["endedAt"] = start + 100
        later["receipt"]["cost"]["value"] = 72
        self.data["write"](store, dict(schemaVersion="model-observations/1", attempts=[*rows, later]))
        self.add_advice(reader, "later", later["attemptId"], start+100, story="SHOP-3")
        self.add_advice(reader, "pending", "d"*32, None, story="SHOP-3")
        self.assertEqual(old.read()["report"], report)
        archived = old.record()
        state = json.loads((archived / "state.json").read_text())
        journal = archived / "journal.jsonl"
        entries = [json.loads(line) for line in journal.read_text().splitlines()]
        close = entries[-1]
        def replay(events, source=old):
            directory = archived if source is old else record
            self.data["write"](directory / "state.json", state)
            lines = events if isinstance(events, str) else "".join(json.dumps(e)+"\n" for e in events)
            (directory / "journal.jsonl").write_text(lines)
            return source.read()["report"]

        def unavailable(missing, elapsed=600_000):
            self.assertIsNone(missing["consumption"])
            self.assertIsNone(missing["rework"])
            self.assertIsNone(missing["comparison"]["recommendation"])
            self.assertFalse(missing["canAudit"])
            self.assertEqual(missing["timeline"]["elapsedMs"], elapsed)
            self.assertEqual(missing["timeline"]["taskMs"], 840_000)
            chat = self.tool.describe(dict(missing, sourceRevision="missing"))
            self.assertIn("Delivery start or close unavailable", chat)
            self.assertNotIn("No local attempts recorded", chat)

        no_start = [dict(entries[0], kind="decision.recorded", data=dict(text="Opened", why="Planning")), *entries[1:]]
        journal.write_text("".join(json.dumps(e)+"\n" for e in no_start))
        unavailable(self.tool.Reader(args).read()["report"], elapsed=None)
        unavailable(replay(entries[:-1]))
        self.assertEqual(replay(entries), report)
        # The archive copies the lead's log before write_closed writes either confirmation.
        marks = state["meta"].pop("closing")
        resumed = [*entries, dict(entries[1], id=close["id"]+1, at=close["at"])]
        again = dict(close, id=close["id"]+2, at=marks["finished"]["at"])
        twice = [*resumed, again]
        torn = "\n".join(json.dumps(e) for e in entries)
        torn_again = "\n".join(json.dumps(e) for e in twice)
        lead = SimpleNamespace(flow_log=record.parent / "flow-log", delivery=self.delivery)
        lead.flow_log.mkdir()
        self.tool.flow.write_closed(lead, archive, dict(entry=close["id"], archive=str(archive)))
        self.assertEqual(replay(entries), report)
        self.assertEqual(replay(entries, reader), report)
        root_marker = archive / "closed.json"
        first = json.loads(root_marker.read_text())
        second = dict(first, entry=again["id"])
        legacy, stale = dict(archive=str(archive)), dict(entry=99)
        root_marker.write_text("{")
        unavailable(replay(entries))
        root_marker.unlink()
        marker = archive / "flow-log" / (self.delivery + ".closed.json")
        marker.mkdir(parents=True)
        unavailable(replay(entries))
        marker.rmdir()
        marker.write_text("{")
        unavailable(replay(entries))

        def place(path, value):
            if value is None:
                path.unlink(missing_ok=True)
            else:
                self.data["write"](path, value)

        # The journal reader ignores a final line without its newline. An earlier close can
        # still exist when work resumed, so neither "any close" nor "no current close" suffices.
        for name, source, events, root, log, expected in (
            ("active", reader, entries[:-1], None, None, "open"),
            ("pending", old, entries, None, None, "open"),
            ("missing close", old, entries[:-1], first, None, "unavailable"),
            ("unnumbered missing close", old, entries[:-1], None, legacy, "unavailable"),
            ("torn legacy close", old, torn, None, legacy, "unavailable"),
            ("torn archive close", old, torn, legacy, None, "unavailable"),
            ("torn live close", reader, torn, None, legacy, "unavailable"),
            ("torn numbered close", old, torn, None, first, "unavailable"),
            ("older archive", old, entries, None, legacy, "closed"),
            ("older live record", reader, entries, None, legacy, "closed"),
            ("empty marker", old, entries, None, {}, "unavailable"),
            ("floating point entry", old, entries, None, dict(entry=float(close["id"])), "unavailable"),
            ("wrong event kind", old, entries, None, dict(entry=1), "unavailable"),
            ("stale copy", old, entries, first, stale, "closed"),
            ("live ignores archive marker", reader, entries, first, None, "open"),
            ("reopened", old, resumed, None, first, "open"),
            ("legacy reopened", old, resumed, None, legacy, "open"),
            ("previous close only", old, twice, None, first, "open"),
            ("archive precedes unnumbered copy", old, twice, first, legacy, "open"),
            ("missing second close", old, resumed, None, second, "unavailable"),
            ("torn second close", old, torn_again, None, second, "unavailable"),
            ("second close", old, twice, None, second, "closed"),
            ("legacy second close", old, twice, None, legacy, "closed"),
        ):
            with self.subTest(case=name):
                place(root_marker if source is old else record.parent / "closed.json", root)
                place(marker if source is old else self.tool.flow.lead_file(lead, "closed.json"), log)
                actual = replay(events, source)
                if expected == "unavailable":
                    unavailable(actual)
                elif expected == "closed":
                    self.assertEqual(actual, report)
                else:
                    self.assertEqual(actual["consumption"]["known"], 6)
                    self.assertEqual(actual["consumption"]["meters"]["USD"]["total"], 106)
                    self.assertIn(dict(task="SHOP-3", outcome="advice"), actual["rework"]["consultations"])

        # Work after this close supersedes both kinds of marker. A new close restores the cutoff.
        place(root_marker, None)
        place(marker, first)
        state["meta"]["closing"] = marks
        reopened = replay(resumed)
        self.assertEqual(reopened["consumption"]["meters"]["USD"]["total"], 106)
        self.assertIn(dict(task="SHOP-3", outcome="advice"), reopened["rework"]["consultations"])
        state["meta"]["closing"] = dict(started=dict(entry=again["id"], at=again["at"]),
                                         finished=dict(entry=again["id"], at=again["at"]))
        unavailable(replay(resumed))
        self.assertEqual(replay(twice), report)
        state["meta"]["closing"] = marks
        marker.unlink()
        self.assertEqual(replay(entries), report)
        # A second record begins with the same delivery key. Only the later attempt belongs here.
        new = self.data["example"](start + 28 * self.data["DAY"])
        self.data["write"](record / "state.json", new["state"])
        (record / "journal.jsonl").write_text("".join(json.dumps(e)+"\n" for e in new["journal"]))
        current = self.tool.Reader(reader.args).read()["report"]
        self.assertEqual(current["consumption"]["known"], 1)
        self.assertEqual(current["consumption"]["meters"]["USD"]["total"], 72)
        self.assertEqual(current["rework"]["consultations"], [{"task": "SHOP-3", "outcome": "advice"}])
        self.assertIsNone(current["comparison"]["recommendation"])
        self.assertEqual(self.tool.Reader(args).read()["report"], report)
        with self.assertRaises(ValueError):
            self.tool.Reader(self.tool.arguments(["OTHER", "--archive", str(archive)]))

    def add_advice(self, reader, obligation, attempt, ended, *, delivery=None, story="SHOP-2"):
        identity = dict(delivery=delivery or self.delivery, story=story, obligation=obligation)
        target = reader.common / "model-selection" / ("consult-" + self.tool.model.digest(identity) + ".json")
        advice = dict(binding=identity, attempt=attempt, phase="pending",
                      repairs={"first": "a"*40, "second": "b"*40})
        if ended is not None:
            advice.update(phase="closed", endedAt=ended, outcome="advice")
        self.data["write"](target, advice)

    def test_consultations_exclude_replays_other_deliveries_and_expired_records(self):
        reader, store, rows, study = self.workspace()
        now = study["asOf"]
        expires = now - self.tool.observer.MONTH
        self.add_advice(reader, "replay", rows[-1]["attemptId"], rows[-1]["receipt"]["endedAt"])
        self.add_advice(reader, "foreign", "1"*32, now-10, delivery="OTHER", story="SHOP-4")
        self.add_advice(reader, "expired", "2"*32, expires, story="SHOP-5")
        advice = self.tool.consultations(reader.common, self.delivery, now, expires-1)
        self.assertEqual(advice, {"repairs": 2, "consultations": [{"task": "SHOP-2", "outcome": "advice"}]})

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

    def test_terminal_save_and_command_line_save_discard_recheck_the_operator_and_all_preferences(self):
        import contextlib
        import io
        from unittest.mock import patch

        reader, *_ = self.workspace()
        options = [self.delivery, "--study", str(reader.args.study), "--frozen", str(self.frozen)]
        defaults = dict(intelligence="balanced", autonomy="guided", assurance="thorough", concurrency=3)
        proposed = dict(defaults, intelligence="economy")
        revision = reader.read()["sourceRevision"]
        with patch.object(self.tool.pairing, "terminal", side_effect=[True, False]), self.assertRaises(ValueError):
            reader.save("save", "economy", revision)
        self.assertFalse(reader.draft.exists())
        with patch("builtins.input", side_effect=["save economy " + revision, "quit"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.tool.serve(reader), 0)
        reopened = self.tool.Reader(self.tool.arguments(options)).read()
        self.assertEqual(reopened["report"]["draft"]["preferences"], proposed)
        self.assertEqual(reopened["report"]["defaults"], defaults)
        with patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.tool.main(options + ["--discard-draft", "--revision", reopened["sourceRevision"]]), 0)
            self.assertFalse(reader.draft.exists())
            self.assertEqual(self.tool.main(options + ["--save-draft", "economy", "--revision", revision]), 0)
        saved = self.tool.Reader(self.tool.arguments(options)).read()["report"]
        self.assertEqual(saved["draft"]["preferences"], proposed)
        self.assertEqual(saved["defaults"], defaults)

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
        activity = self.history.presentation(first["report"])["activity"]
        self.assertIn("2 repair attempts · 1 consultation", activity)
        self.assertIn("SHOP-2 · consultation · advice", activity)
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
        self.assertIn("No local attempts recorded for this delivery.", self.history.presentation(replacement)["measured"])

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
