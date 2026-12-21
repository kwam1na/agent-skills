from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/execute-work/scripts/report_observation.py"
SPEC = importlib.util.spec_from_file_location("report_observation", SCRIPT)
reporter = importlib.util.module_from_spec(SPEC)
# The skill tree is content-hashed; loading its script must not add cache files.
previous_bytecode_setting = sys.dont_write_bytecode
try:
    sys.dont_write_bytecode = True
    SPEC.loader.exec_module(reporter)
finally:
    sys.dont_write_bytecode = previous_bytecode_setting


class WorkflowObservationTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "The delivery commands require POSIX")
    def test_linked_review_rejects_missing_crossed_duplicate_and_changed_file_references(self):
        from copy import deepcopy
        with patch.object(sys, "dont_write_bytecode", True), patch.dict(sys.modules), \
                patch.object(sys, "path", [str(ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import linked_review as reader

        events, rounds = [], []
        for number, outcome in enumerate(("unresolved", "blocked", "aligned"), 1):
            tree = str(number) * 40
            scope = dict(round=number, roundId=f"review-{number}", candidateTreeSha=tree)
            verdicts = {"first": "approve" if number == 3 else "changes", "other": "approve"}
            counts = dict(P0=0, P1=int(number != 3), P2=0, P3=0)
            files = {}
            rounds.append(dict(tree=tree, verdicts=verdicts, bound=2, outcome=outcome, findings=counts, files=files))
            events.append(dict(kind="review.round.opened", payload=dict(scope, lenses=list(verdicts),
                                                                         bound=2, grace=number == 3)))
            for lens in [*verdicts, None]:
                name = f"x{number}-{lens}"
                digest, length = files[lens] = reader.fingerprint(name.encode())
                identity = dict(scope, activityId="review", attemptId=name, artifactId=name)
                if lens:
                    identity["lensId"] = lens
                events.append(dict(kind="artifact.referenced", payload=dict(identity, mediaType="application/json",
                                                                           digest=digest, sizeBytes=length)))
                events.append(dict(kind="report.referenced", payload=dict(identity, reportId=name,
                    role="review" if lens else "reduction", availability="referenced")))
            events.append(dict(kind="review.round.closed", payload=dict(scope, outcome=outcome, findings=counts)))
        reader.check_reports(events, rounds)
        for index in range(len(events)):
            with self.subTest(missing=index), self.assertRaises(reader.Invalid):
                reader.check_reports(events[:index] + events[index+1:], rounds)
            with self.subTest(duplicate=index), self.assertRaises(reader.Invalid):
                reader.check_reports(events[:index+1] + events[index:], rounds)
        for index, key, value in [(1, "digest", "b"*64), (1, "sizeBytes", 100), (2, "availability", "unavailable"),
                                  (2, "round", 2), (2, "activityId", "other"), (2, "role", "reduction"),
                                  (2, "lensId", "other"), (2, "artifactId", "absent"), (2, "attemptId", "lost"),
                                  (7, "outcome", "aligned"), (9, "roundId", "review-1"), (15, "outcome", "unresolved"),
                                  (16, "candidateTreeSha", "f"*40), (16, "grace", False),
                                  (23, "findings", counts | {"P1": 2})]:
            with self.subTest(index=index, field=key), self.assertRaises(reader.Invalid):
                wrong = deepcopy(events)
                wrong[index]["payload"][key] = value
                reader.check_reports(wrong, rounds)

    def test_documented_multi_round_attempt_example_is_complete_and_immutable(self):
        contract = (ROOT / "skills/execute-work/references/run-observation-contract.md").read_text()
        blocks = re.findall(r"```json\n(.*?)\n```", contract, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        events = json.loads(blocks[0])
        self.assertEqual(
            [(event["kind"], event["eventId"]) for event in events],
            [
                ("review.round.opened", "round-1-opened"),
                ("activity.observed", "attempt-1-running"),
                ("activity.observed", "attempt-1-completed"),
                ("review.round.closed", "round-1-closed"),
                ("review.round.opened", "round-2-opened"),
                ("activity.observed", "attempt-2-running"),
                ("activity.observed", "attempt-2-completed"),
                ("review.round.closed", "round-2-closed"),
            ],
        )
        replacements = [
            event["payload"]
            for event in events
            if event["payload"].get("attemptId") == "attempt-2"
        ]
        self.assertEqual(
            {payload.get("supersedesAttemptId") for payload in replacements},
            {"attempt-1"},
        )
        for event in events:
            self.assertEqual(set(event), {"eventId", "kind", "payload"})
            if event["kind"] == "review.round.opened":
                self.assertIn("lenses", event["payload"])
                self.assertNotIn("reviewers", event["payload"])
            if event["kind"] == "review.round.closed":
                self.assertNotIn("lateFindings", event["payload"])
        self.assertIn(
            "the replacement predecessor remains on the activity lifecycle and is not an artifact request member",
            " ".join(contract.split()),
        )

    def test_unsupported_runtime_and_legacy_run_write_nothing(self):
        for responses in [
            [(2, {})],
            [(0, {"spec": "run-capabilities/1", "writerVersions": ["run-event/1"], "artifactCapture": False})],
            [(0, self.capabilities()), (0, {"spec": "delivery-run-export/1", "runId": "run-test"})],
        ]:
            with self.subTest(responses=responses), patch.object(reporter, "invoke", side_effect=responses) as invoke:
                result = reporter.report(self.request())
                self.assertEqual(result["status"], "unsupported")
                self.assertTrue(all(call.args[0][2] == "runs" for call in invoke.call_args_list))

    @staticmethod
    def capabilities():
        return {"spec": "run-capabilities/1", "writerVersions": ["run-event/1", "run-event/2"], "artifactCapture": True}

    @staticmethod
    def request():
        return {"runtime": ["python", "runtime.py"], "cwd": "/repo", "runId": "run-test", "operation": "emit",
                "eventId": "attempt-start", "kind": "activity.observed", "payload": {"activityId": "review", "attemptId": "attempt-1",
                "candidateTreeSha": "a" * 40, "roundId": "round-1", "round": 1, "lensId": "correctness", "state": "running", "owner": "reviewer", "phase": "review"}}

    def test_both_hosts_forward_identical_supplied_bindings_without_orchestration(self):
        calls = []
        for host in ("codex", "claude-code"):
            with self.subTest(host=host), patch.object(reporter, "invoke", side_effect=[
                (0, self.capabilities()), (0, {"spec": "delivery-run-export/2", "runId": "run-test"}), (0, {})
            ]) as invoke:
                request = self.request()
                self.assertEqual(reporter.report(request)["status"], "reported")
                calls.append(invoke.call_args_list[-1].args[0])
                self.assertEqual(json.loads(calls[-1][-1]), request["payload"])
        self.assertEqual(calls[0], calls[1])

    def test_emit_targets_the_supplied_run_event_and_kind(self):
        request = {**self.request(), "runId": "run-intended-72", "eventId": "event-specific-23"}
        with patch.object(reporter, "invoke", side_effect=[
            (0, self.capabilities()),
            (0, {"spec": "delivery-run-export/2", "runId": request["runId"]}),
            (0, {}),
        ]) as invoke:
            self.assertEqual(reporter.report(request)["status"], "reported")
            self.assertEqual(invoke.call_args_list[1].args[0],
                             [*request["runtime"], "runs", "show", request["runId"], "--json"])
            emitted = invoke.call_args_list[2].args[0]
            self.assertEqual(emitted[:-1], [*request["runtime"], "emit", request["kind"],
                             "--run", request["runId"], "--event-id", request["eventId"], "--json"])
            self.assertEqual(json.loads(emitted[-1]), request["payload"])
            self.assertEqual(invoke.call_args_list[2].args[1], request["cwd"])

    def test_real_process_capture_status_survives_json_and_text_responses(self):
        # Keep invoke and subprocess.run real. Only the external runtime is a
        # small executable fixture with explicit capability/read/capture paths.
        runtime_source = """import json
import pathlib
import sys
exit_code, response_format = int(sys.argv[1]), sys.argv[2]
args = sys.argv[3:]
with pathlib.Path("calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["runs", "capabilities", "--json"]:
    print(json.dumps({"spec": "run-capabilities/1", "writerVersions": ["run-event/2"], "artifactCapture": True}))
elif args == ["runs", "show", "run-selected", "--json"]:
    print(json.dumps({"spec": "delivery-run-export/2", "runId": "run-selected"}))
elif args[:4] == ["runs", "capture", "run-selected", "--json"] and len(args) == 5:
    if response_format == "json":
        print(json.dumps({"ok": exit_code == 0}))
    else:
        print("capture accepted" if exit_code == 0 else "capture refused")
    sys.exit(exit_code)
else:
    sys.exit(22)
"""
        for exit_code in (0, 9):
            for response_format in ("json", "text"):
                with self.subTest(exit_code=exit_code, format=response_format), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    runtime_file = root / "runtime.py"
                    runtime_file.write_text(runtime_source)
                    request = {**self.request(), "runtime": [sys.executable, "-B", str(runtime_file), str(exit_code), response_format],
                               "cwd": str(root), "runId": "run-selected", "operation": "capture", "request": {
                                   "sourceRoot": str(root), "sourcePath": "dissent.json", "eventId": "capture-selected",
                                   "artifact": {"artifactId": "selected-artifact"}, "report": {"reportId": "selected-report", "role": "review"}}}
                    result = reporter.report(request)
                    self.assertEqual(result["status"], "reported" if exit_code == 0 else "unavailable")
                    calls = [json.loads(line) for line in (root / "calls.jsonl").read_text().splitlines()]
                    self.assertEqual(len(calls), 3)
                    self.assertEqual(calls[-1][:-1], ["runs", "capture", "run-selected", "--json"])
                    self.assertEqual(json.loads(calls[-1][-1]), request["request"])

    def test_capture_uses_selected_request_and_failure_is_explicit(self):
        request = self.request()
        request.update(operation="capture", request={"sourceRoot": "/scratch", "sourcePath": "dissent.json", "eventId": "report-1",
                        "artifact": {"artifactId": "artifact-1"}, "report": {"reportId": "report-1", "role": "review"}})
        with patch.object(reporter, "invoke", side_effect=[(0, self.capabilities()),
                (0, {"spec": "delivery-run-export/2", "runId": "run-test"}), (1, {})]) as invoke:
            self.assertEqual(reporter.report(request)["status"], "unavailable")
            self.assertEqual(invoke.call_args_list[-1].args[0][2:5], ["runs", "capture", "run-test"])
            self.assertEqual(json.loads(invoke.call_args_list[-1].args[0][-1]), request["request"])

    def test_lost_runtime_is_not_an_authority_failure(self):
        with patch.object(reporter, "invoke", side_effect=OSError("unavailable")):
            self.assertEqual(reporter.report(self.request())["status"], "unavailable")

    def test_scenarios_preserve_rounds_partial_results_and_tracking_next_step(self):
        binding = {key: value for key, value in self.request()["payload"].items() if key not in ("owner", "state", "phase")}
        observations = [
            ("review.round.opened", {"round": 4, "roundId": "round-4", "bound": 4, "grace": True, "reopensRoundId": "round-3", "candidateTreeSha": "a" * 40, "lenses": ["correctness"]}),
            *[("activity.observed", {**binding, "state": state, "owner": "reviewer", "phase": "review"}) for state in ("queued", "running", "waiting", "completed", "failed", "interrupted")],
            ("wait.started", {**{key: binding[key] for key in ("activityId", "attemptId", "candidateTreeSha")}, "waitId": "wait-1", "owner": "operator", "waitingOn": "human", "reason": "native signal", "nextAction": "answer native prompt", "scope": "this attempt only"}),
            ("review.round.closed", {"round": 4, "roundId": "round-4", "candidateTreeSha": "a" * 40, "outcome": "unresolved", "findings": {"P0": 0, "P1": 1, "P2": 0, "P3": 0}, "cost": {"unit": "tokens", "total": 123, "coverage": "partial", "reportedBy": "host"}}),
            ("report.referenced", {**binding, "reportId": "partial-1", "role": "partial-output", "availability": "unavailable", "reason": "host returned no selected bytes"}),
            ("activity.observed", {"activityId": "tracking", "attemptId": "tracking-1", "candidateTreeSha": "a" * 40, "state": "running", "owner": "executor", "phase": "tracking", "nextStep": "Verify the filed deferral references; reviewers have completed."}),
        ]
        for host in ("codex", "claude-code"):
            for index, (kind, payload) in enumerate(observations):
                with self.subTest(host=host, kind=kind, index=index), patch.object(reporter, "invoke", side_effect=[
                    (0, self.capabilities()), (0, {"spec": "delivery-run-export/2", "runId": "run-test"}), (0, {})
                ]) as invoke:
                    request = {**self.request(), "eventId": f"event-{index}", "kind": kind, "payload": payload}
                    self.assertEqual(reporter.report(request)["status"], "reported")
                    self.assertEqual(json.loads(invoke.call_args_list[-1].args[0][-1]), payload)

    def test_capture_all_selected_output_roles_without_deleting_source(self):
        with tempfile.TemporaryDirectory() as scratch:
            selected = Path(scratch) / "result.json"
            selected.write_text('{"verdict":"changes-requested","actual":true}')
            for role in ("review", "reduction", "clarification", "partial-output"):
                request = {**self.request(), "operation": "capture", "request": {
                    "sourceRoot": scratch, "sourcePath": "result.json", "eventId": role,
                    "artifact": {"artifactId": role, "producer": "host"},
                    "report": {"reportId": role, "role": role}}}
                with patch.object(reporter, "invoke", side_effect=[(0, self.capabilities()),
                        (0, {"spec": "delivery-run-export/2", "runId": "run-test"}), (0, {})]) as invoke:
                    self.assertEqual(reporter.report(request)["status"], "reported")
                    self.assertEqual(json.loads(invoke.call_args_list[-1].args[0][-1]), request["request"])
                    self.assertTrue(selected.exists())

    def test_shipped_workflows_share_contract_and_do_not_require_python(self):
        contract = (ROOT / "skills/execute-work/references/run-observation-contract.md").read_text()
        for phrase in ("runs capabilities --json", "delivery-run-export/2", "Python is\nnot a prerequisite", "before cleanup", "Late-finding counts", "never reusable grants"):
            self.assertIn(phrase, contract)
        for skill in ("execute-work", "obtain-review", "review-work"):
            self.assertIn("run-observation-contract.md", (ROOT / f"skills/{skill}/SKILL.md").read_text())


class ModelObservationTests(unittest.TestCase):
    def setUp(self):
        from tests.quiet_git import quieten

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        quieten(self.root)
        self.path = self.root / ".git/model-observations/v1.json"
        self.start = dict(subject="plan-a", stage="plan-review", role="reviewer",
                          reviewSlug="plan-a", round=2, lens="lens.correctness",
                          selected=dict(host="codex", surface="subagent"))

    def invoke(self, command, data=None, *, cwd=None, fails=False):
        result = subprocess.run(
            [sys.executable, "-B", ROOT / "skills/compound-delivery-kernel/scripts/model_observation.py",
             *command.split()], input=json.dumps(data), text=True, capture_output=True, cwd=cwd or self.root)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("SECRET", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_inspection_matches_the_tracker_parent_before_the_shared_delivery_key(self):
        # Two otherwise identical attempts, including the same run. Only the record selects which one to show.
        for key in ("SHOP-1", "TEAM-2"):
            self.invoke("start", dict(self.start, delivery=key, run="shared-run"))
        rows = self.invoke("inspect plan-a")["attempts"]
        self.assertEqual({row["delivery"] for row in rows}, {"SHOP-1", "TEAM-2"})
        inspect = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import render_state
for meta in ({"trackerParent": "SHOP-1", "collab": {"key": "TEAM-2"}}, {"collab": {"key": "TEAM-2"}}):
    record = {"state": {"meta": meta, "planned": [{"runId": "shared-run"}]}}
    page = '<script type="application/json" id="delivery-state">' + json.dumps(record) + '</script>'
    print(json.dumps(render_state._local_models(Path(".git"), page)))
"""
        outputs = subprocess.check_output([sys.executable, "-B", "-c", inspect, ROOT / "skills/orchestrate-work/scripts"],
                                          cwd=self.root, text=True).splitlines()
        self.assertEqual(len(outputs), 2)
        for key, value in zip(("SHOP-1", "TEAM-2"), outputs):
            local = json.loads(value)
            self.assertEqual(local["delivery"], key)
            self.assertEqual(local["attempts"], [row for row in rows if row["delivery"] == key])

    def test_receipt_supplements_are_bound_to_one_attempt_and_source(self):
        from tests.delivery_views_page.model_attempts import exercise_receipts
        exercise_receipts(self, self.invoke, lambda: self.invoke("inspect SHOP-2"), self.root / ".git")

    def test_partial_host_confirmation_and_agent_claims_do_not_fill_each_other(self):
        for model, effort in (("model-a", None), (None, "low"), ("model-a", "high")):
            ids = self.invoke("start", dict(self.start, prompt="SECRET-PROMPT",
                                            selected=dict(self.start["selected"], env="SECRET-ENV")))
            observed = dict(source="host-response", model=model, effort=effort)
            reported = dict(model="model-b", effort="medium")
            self.invoke("receipt", dict(ids, status="completed", raw="SECRET-RAW",
                                        observed=dict(observed, text="SECRET-TEXT"),
                                        reported=dict(reported, reasoning="SECRET-REASON")))
            stored = json.loads(self.path.read_text())
            export = self.invoke("export plan-a")
            for view in (stored, export):
                self.assertNotIn("SECRET", json.dumps(view))
                row = next(r for r in view["attempts"] if r["attemptId"] == ids["attemptId"])
                self.assertEqual(set(row), set(ids) | set(self.start) |
                                 {"startedAt", "requested", "receipt", "conflict"})
                self.assertIsNone(row["requested"])
                self.assertEqual(row["selected"], dict(self.start["selected"], model=None, effort=None,
                                                       bindingDigest=None, disposition="inherited"))
                receipt = row["receipt"]
                self.assertEqual(set(receipt), {"observed", "reported", "status", "endedAt",
                                                "elapsedMs", "usage", "cost"})
                self.assertEqual(receipt["observed"], observed)
                self.assertEqual(receipt["reported"], reported)

    def test_concurrent_worktrees_and_retry_of_pending_explorer(self):
        from concurrent.futures import ThreadPoolExecutor

        other = self.root / "other"
        for args in (["-c", "user.name=A", "-c", "user.email=a@example.org",
                      "commit", "--allow-empty", "-qm", "initial"],
                     ["worktree", "add", "-q", "--detach", str(other)]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        launch = dict(subject="lane-a", lane="lane-1", stage="execute", role="explorer",
                      selected=self.start["selected"])
        def start(index):
            return self.invoke("start", dict(launch, story=f"TEST-{index}"),
                               cwd=other if index else self.root)
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(start, range(2))
        before = self.path.read_bytes()
        retry_data = dict(launch, story="TEST-0", previous=first["attemptId"])
        for change in (dict(subject="other"), dict(story="TEST-1")):
            self.invoke("start", retry_data | change, fails=True)
        self.invoke("receipt", dict(first, assignmentId=second["assignmentId"], status="completed"), fails=True)
        self.assertEqual(before, self.path.read_bytes())
        retry = self.invoke("start", dict(retry_data, selected=dict(
            launch["selected"], disposition="substituted", model="model-b")))
        self.assertEqual(first["assignmentId"], retry["assignmentId"])
        self.assertNotEqual(first["assignmentId"], second["assignmentId"])
        self.invoke("receipt", dict(retry, status="interrupted"))
        view = self.invoke("inspect lane-a", cwd=other)
        self.assertEqual(view["pending"], 2)
        self.assertEqual({r["story"] for r in view["attempts"]}, {"TEST-0", "TEST-1"})
        self.assertEqual(view["attempts"][-1]["previous"], first["attemptId"])
        self.assertEqual(len({r["attemptId"] for r in view["attempts"]}), 3)
        self.assertIsNone(view["expected"])
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_duplicate_conflict_expiry_and_purge(self):
        ids = self.invoke("start", self.start)
        data = dict(ids, status="completed", cost=dict(value=0.5, unit="USD", coverage="full"))
        self.invoke("receipt", data)
        before = self.path.read_bytes()
        self.invoke("receipt", data)
        self.assertEqual(before, self.path.read_bytes())
        self.invoke("receipt", dict(data, status="refused"))
        view = self.invoke("export plan-a")
        self.assertEqual(view["conflicts"], 1)
        self.assertEqual(view["attempts"], [])
        stored = json.loads(self.path.read_text())
        stored["attempts"][0]["receipt"]["endedAt"] = 1
        self.path.write_text(json.dumps(stored))
        self.invoke("start", dict(self.start, subject="plan-b"))
        self.assertEqual(self.invoke("inspect plan-a")["coverage"], "no-evidence")
        self.assertNotIn(ids["attemptId"], self.path.read_text())
        self.invoke("purge plan-b")
        self.assertEqual(self.invoke("list")["attempts"], [])

    def test_reject_unsafe_paths_and_invalid_input(self):
        self.invoke("start", dict(self.start, subject="../SECRET"), fails=True)
        self.invoke("start", dict(self.start, round=True), fails=True)
        self.invoke("start", self.start)
        self.invoke("receipt", dict(attemptId="b"*32, status="completed"), fails=True)
        target = self.root / "data"
        self.path.rename(target)
        self.path.symlink_to(target)
        before = target.read_bytes()
        self.invoke("start", self.start, fails=True)
        self.assertEqual(target.read_bytes(), before)
        self.path.unlink()
        self.path.parent.rmdir()
        self.path.parent.symlink_to(self.root)
        self.invoke("start", self.start, fails=True)
        self.assertFalse((self.root / self.path.name).exists())

    def observer(self):
        script = ROOT / "skills/compound-delivery-kernel/scripts/model_observation.py"
        spec = importlib.util.spec_from_file_location("model_observation", script)
        observer = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(observer)
        return observer

    def test_atomic_failure_leaves_pending_and_preserves_selection_discrepancies(self):
        observer = self.observer()
        request = dict(policyVersion="v1", policyDigest="a"*64, posture="balanced",
                       floor="standard", preference="advanced", effort="high",
                       capabilities=["tools"], reasons=["role"])
        selected = dict(self.start["selected"], model="model-a", effort="low",
                        bindingDigest="b"*64, disposition="substituted")
        self.invoke("start", dict(self.start, requested=dict(request, reasons=["SECRET"])), fails=True)
        self.assertFalse(self.path.exists())
        ids = self.invoke("start", dict(self.start, selected=selected, requested=dict(request, env="SECRET")))
        data = dict(ids, status="completed", observed=dict(source="host-metadata", model="model-b"))
        with patch.object(observer.subprocess, "check_output", return_value=str(self.root / ".git")), \
                patch.object(observer.os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                observer.record("receipt", data)
        self.assertEqual(self.invoke("inspect plan-a")["pending"], 1)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.invoke("receipt", data)
        row, = self.invoke("inspect plan-a")["attempts"]
        self.assertEqual(row["requested"], request)
        self.assertEqual(row["selected"], selected)
        self.assertEqual(row["receipt"]["observed"]["model"], "model-b")

    def test_scope_status_and_meter_allowlists(self):
        other = self.invoke("start", dict(self.start, subject="plan-b"))
        expected = {}
        usage = dict(unit="tokens", value=83, coverage="partial")
        cost = dict(unit="USD", value=0.12, coverage="full")
        for status in ("interrupted", "completed", "refused"):
            ids = self.invoke("start", self.start)
            expected[ids["attemptId"]] = status
            self.invoke("receipt", dict(ids, status=status, usage=dict(usage, raw="SECRET-USAGE"),
                                        cost=dict(cost, raw="SECRET-COST")))
        for command in ("list", "inspect", "export"):
            rows = self.invoke(command + " plan-a")["attempts"]
            self.assertEqual({r["attemptId"] for r in rows}, set(expected))
        for view in (json.loads(self.path.read_text()), self.invoke("export plan-a")):
            self.assertNotIn("SECRET", json.dumps(view))
            actual = {}
            for row in view["attempts"]:
                if row["attemptId"] == other["attemptId"]:
                    continue
                actual[row["attemptId"]] = row["receipt"]["status"]
                self.assertEqual(row["receipt"]["usage"], usage)
                self.assertEqual(row["receipt"]["cost"], cost)
            self.assertEqual(actual, expected)
        self.assertEqual(self.invoke("purge plan-a"), {"purged": 3})
        remaining, = self.invoke("list")["attempts"]
        self.assertEqual(remaining["attemptId"], other["attemptId"])

    def test_export_rejects_extra_stored_fields_and_unsafe_modes(self):
        ids = self.invoke("start", self.start)
        control = self.invoke("export plan-a")
        self.assertEqual(control["attempts"][0]["attemptId"], ids["attemptId"])
        original = self.path.read_bytes()
        bad = json.loads(original)
        bad["attempts"][0]["selected"]["raw"] = "SECRET"
        self.path.write_text(json.dumps(bad))
        before = self.path.read_bytes()
        self.invoke("export plan-a", fails=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_bytes(original)
        for path, mode in ((self.path, 0o600), (self.path.parent, 0o700)):
            path.chmod(mode | 0o040)
            self.invoke("export plan-a", fails=True)
            self.assertEqual(self.path.read_bytes(), original)
            path.chmod(mode)
            self.assertEqual(self.invoke("export plan-a"), control)

    def test_abrupt_exit_cleanup_on_expiry_and_purge(self):
        observer = self.observer()
        script = """
import os, runpy, sys
record = runpy.run_path(sys.argv[1])["record"]
os.replace = lambda *args, **kwargs: os._exit(73)
record("receipt", dict(attemptId=sys.argv[2], status="completed"))
"""
        def crash(attempt):
            result = subprocess.run([sys.executable, "-B", "-c", script, observer.__file__, attempt],
                                    cwd=self.root)
            self.assertEqual(result.returncode, 73)
            leftover, = (p for p in self.path.parent.glob("*.tmp") if p != keep)
            self.assertIn(attempt, leftover.read_text())
            return leftover

        with patch.object(observer.subprocess, "check_output", return_value=str(self.root / ".git")), \
                patch.object(observer.time, "time_ns") as clock:
            clock.return_value = 0
            old, recent, pending = [observer.record("start", self.start) for _ in range(3)]
            observer.record("receipt", dict(old, status="completed"))
            clock.return_value = 1_000_000
            observer.record("receipt", dict(recent, status="completed"))
        keep = self.path.parent / ("0" * 32 + ".tmp")
        keep.write_text("untouched")
        leftover = crash(pending["attemptId"])
        with patch.object(observer.subprocess, "check_output", return_value=str(self.root / ".git")), \
                patch.object(observer.time, "time_ns", return_value=30 * 86400 * 10**9):
            observer.record("start", dict(self.start, subject="other"))
        self.assertFalse(leftover.exists())
        self.assertEqual(keep.read_text(), "untouched")
        rows = self.invoke("inspect plan-a")["attempts"]
        self.assertEqual([r["attemptId"] for r in rows], [recent["attemptId"], pending["attemptId"]])
        self.assertIsNone(rows[-1]["receipt"])
        leftover = crash(pending["attemptId"])
        self.invoke("purge plan-a")
        self.assertFalse(leftover.exists())
        self.assertEqual(keep.read_text(), "untouched")
        self.assertNotIn(pending["attemptId"], self.path.read_text())


@unittest.skipIf(sys.platform == "win32", "Requires a controlling terminal.")
class ApprovedPolicyTests(unittest.TestCase):
    run_quietly = True

    def test_installed_delivery_pins_share_one_registration_only_and_refuse_a_crossed_or_revoked_launch(self):
        from tests.test_run_delivery import StrategyDelivery, SelectedRound, setup_delivery, sh, commit

        def parallel(fx):
            path = setup_delivery(fx)
            for prefix in ("FY", "FZ"):
                spec = json.loads(path.read_text().replace("FX-2", prefix + "-2").replace("FX-3", prefix + "-3"))
                del spec["stateDirectory"]
                spec.update(delivery=prefix + "-1", plan=f"docs/{prefix}.md", laneBrief=f"docs/{prefix}.brief.md")
                (fx.main / spec["plan"]).write_text((fx.main / "docs/plan.md").read_text().replace("FX-", prefix + "-"))
                path.with_name(prefix + "-1.json").write_text(json.dumps(spec, indent=2) + "\n")
            return path

        economy = StrategyDelivery(self, setup=parallel, intelligence="economy", autonomy="guided")
        quality = economy.member("FY-1", "quality")
        fx = economy.fx
        store = economy.registration.parent
        registration = economy.registration.read_bytes()
        policy = fx.release / "skills/compound-delivery-kernel/scripts/model_policy.py"
        legacy_live = economy.snapshot["subjects"]["FX-2"]["live"][0]
        baseline = json.loads(sh(sys.executable, "-B", policy, "pin", "existing", cwd=fx.main).stdout)

        def execute(work, digest, check=True):
            return sh(sys.executable, "-B", policy, "assignment", work, digest, "--lane-launch", cwd=fx.main,
                      input=json.dumps(dict(tasks=[], waiting=True, live=legacy_live)), check=check)

        original = execute("existing", baseline["policyDigest"]).stdout
        for member in (economy, quality):
            member.accept()
            member.go("lead-init")
        code, out = fx.flow("lead-init", "--delivery", "FZ-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertNotIn("private delivery dispatcher", out)
        self.assertIn("model_policy.py assignment WORK DIGEST", out)
        self.assertEqual(len(list((economy.files / "approved").glob("*.json"))), 2)
        fresh = json.loads(sh(sys.executable, "-B", policy, "pin", "third", cwd=fx.main).stdout)
        self.assertEqual(fresh, baseline)
        self.assertEqual(execute("existing", baseline["policyDigest"]).stdout, original)
        self.assertEqual(json.loads(execute("third", fresh["policyDigest"]).stdout)["arguments"],
                         dict(model="sample-small", effort="normal"))
        quality.dispatch("FY-2")
        economy.dispatch("FX-2")
        self.assertNotEqual(economy.received()[0]["work"], quality.received()[0]["work"])
        for member, key, executor, reviewer in (
                (economy, "FX-2", "sample-small", "sample-careful"),
                (quality, "FY-2", "sample-strong", "sample-strong")):
            operation = member.received()[0]
            self.assertEqual(operation["arguments"]["model"], executor)
            pinned = store / (operation["work"] + ".json")
            frozen = pinned.read_bytes()
            spec = importlib.util.spec_from_file_location("pinned_policy", policy)
            helper = importlib.util.module_from_spec(spec)
            with patch.object(sys, "dont_write_bytecode", True):
                spec.loader.exec_module(helper)
            self.assertNotEqual(execute(operation["work"], helper.digest(json.loads(frozen)), check=False).returncode, 0)
            wt = fx.lane(key)
            (wt / "src/one.txt").write_text("one\n")
            commit(wt, f"{key}: candidate")
            folder = wt / ".orchestration/review" / key
            folder.mkdir(parents=True)
            (folder / "context.md").write_text("- fixture evidence\n")
            rc, out = fx.flow("review-prepare", key, "--delivery", member.delivery, "--round", "1", cwd=wt)
            self.assertEqual(rc, 0, out)
            review = SelectedRound(fx, folder)
            live = member.snapshot["subjects"][key]["live"][1].copy()
            live.pop("role")
            dispatch = dict(meta=str(review.meta), preparation=review.marker["preparation"],
                            lens=review.data["lenses"][0], live=live)
            grant = member.snapshot["subjects"][key]["grant"]
            grant["fresh"] = False
            member.save()
            member.driver("dispatch_review", dispatch, ok=False)
            self.assertEqual(len(member.received()), 1)
            grant["fresh"] = True
            member.save()
            member.driver("dispatch_review", dispatch)
            self.assertEqual(member.received()[-1]["arguments"]["model"], reviewer)
            self.assertEqual(pinned.read_bytes(), frozen)
        self.assertEqual(economy.registration.read_bytes(), registration)


class ModelPolicyTests(unittest.TestCase):
    script = ROOT / "skills/compound-delivery-kernel/scripts/model_policy.py"

    def setUp(self):
        spec = importlib.util.spec_from_file_location("model_policy", self.script)
        self.helper = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(self.helper)

        def binding(model, effort, portable, tier="advanced"):
            return {"model": model, **({"effort": effort} if effort else {}),
                    "portable": portable, "class": tier,
                    "capabilities": ["read", "tools"], "surfaces": ["subagent"]}

        self.rows = [binding("default", None, "unknown"), binding("one", "a", "medium"),
                     binding("two", "b", "high"), binding("three", "c", "high", "frontier"),
                     binding("four", "d", "low", "fast")]
        self.policy = dict(version=1, mode="select", roles={}, hosts={"codex": self.rows})
        self.live = dict(role="reviewer", host="codex", surface="subagent", fresh=True,
                         modelControl=True, effortControl=True, capabilities=["read", "tools"],
                         available=[{k: r[k] for k in ("model", "effort") if k in r} for r in self.rows])

    def resolve(self, **changes):
        return self.helper.resolve(self.policy, dict(self.live, **changes))

    def test_targets_and_ordered_portable_effort(self):
        self.assertEqual(self.resolve()["arguments"], {"model": "two", "effort": "b"})
        self.assertEqual(self.resolve(effort="low")["arguments"]["model"], "one")
        self.assertEqual(self.resolve(role="adversarial")["arguments"]["model"], "three")
        self.assertEqual(self.resolve(role="explorer")["arguments"]["model"], "four")
        self.assertEqual(self.resolve(role="explorer", floor="standard")["arguments"]["model"], "one")
        self.policy["posture"] = "quality"
        self.assertEqual(self.resolve()["arguments"]["model"], "three")
        self.assertEqual(self.resolve(ceiling="advanced")["requested"]["preference"], "advanced")
        self.policy["posture"] = "economy"
        self.assertEqual(self.resolve(role="adversarial")["arguments"]["model"], "two")
        self.policy["roles"]["reviewer"] = dict(minimum="frontier")
        self.assertEqual(self.resolve()["arguments"]["model"], "three")

    def test_observation_captures_the_selected_class_and_previous_minimum_at_decision_time(self):
        import runpy
        from types import SimpleNamespace

        helper = self.helper
        self.assertNotIn("roleFloor", self.resolve()["requested"])
        args = SimpleNamespace(work="shop", digest=helper.digest(self.policy), owner_replan=None, lane_launch=True)
        live = dict(self.live, role="executor")
        task = dict(subject="SHOP-1", risks=["financial"], required=[])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "shop.json"
            path.write_text(json.dumps(self.policy))
            helper.init_requirements(path.with_suffix(".sqlite"), self.policy)
            with patch.object(helper, "snapshot_path", return_value=path):
                decision = helper.assignment(args, dict(tasks=[task], live=live))
                replay = helper.assignment(args, dict(tasks=[dict(task, risks=[])], live=live))
                denied = helper.assignment(args, dict(tasks=[task], live=dict(live, available=[])))
                explicit = dict(task, subject="SHOP-2", raiseTo="frontier", reason="Private reason")
                raised = helper.assignment(args, dict(tasks=[explicit], live=live))
                again = helper.assignment(args, dict(tasks=[dict(task, subject="SHOP-2", risks=[])], live=live))
                floor = helper.assignment(args, dict(tasks=[dict(task, subject="SHOP-3", risks=[])],
                                                     live=dict(live, floor="frontier")))
                lower = dict(explicit, subject="SHOP-4", risks=[], raiseTo="advanced")
                overshadowed = helper.assignment(args, dict(tasks=[lower], live=dict(live, floor="frontier")))
                handoff = helper.assignment(args, dict(tasks=[explicit], live=dict(live, modelControl=False)))
                alone = helper.assignment(args, dict(tasks=[dict(explicit, subject="SHOP-5", risks=[])], live=live))
        self.assertEqual(raised, again)
        self.assertEqual(raised["arguments"], floor["arguments"])
        for choice in (raised, again, handoff["recommendation"]):
            request = choice["requested"]
            self.assertEqual((request["roleFloor"], request["floor"]), ("standard", "frontier"))
            self.assertEqual(request["risks"], ["financial"])
            self.assertIn("risk", request["reasons"])
            self.assertIn("task-minimum", request["reasons"])
            self.assertNotIn("Private reason", json.dumps(choice))
        self.assertIn("task-minimum", alone["requested"]["reasons"])
        self.assertNotIn("risk", alone["requested"]["reasons"])
        self.assertNotIn("task-minimum", floor["requested"]["reasons"])
        self.assertNotIn("task-minimum", overshadowed["requested"]["reasons"])
        self.assertEqual(handoff["recommendation"]["requested"], raised["requested"])
        self.assertNotIn("task-minimum", decision["requested"]["reasons"])
        observer = runpy.run_path(str(self.script.with_name("model_observation.py")))
        attempt = dict(subject="SHOP-2", stage="execute", role="executor",
                       requested=raised["requested"], selected=raised["selected"])
        self.assertEqual(observer["assignment"](attempt)["requested"], raised["requested"])
        self.assertEqual(denied["recommendation"]["requested"], decision["requested"])
        self.assertEqual(replay, decision)
        self.assertEqual(decision["requested"]["roleFloor"], "standard")
        self.assertEqual(decision["requested"]["floor"], "advanced")
        self.assertEqual(decision["requested"]["risks"], ["financial"])
        self.assertEqual(decision["selected"]["class"], decision["assessment"])
        self.assertEqual(decision["arguments"], {"model": "one", "effort": "a"})
        self.assertEqual(denied["status"], "handoff")
        self.assertNotIn("class", denied["selected"])
        self.assertEqual(denied["arguments"], {})

    def test_live_constraints_and_permissions_never_relax_the_floor(self):
        for change in (dict(fresh=False), dict(available=[]), dict(surface="session"),
                       dict(host="claude-code"), dict(modelControl=False), dict(pin="four"),
                       dict(required=["vision"]), dict(capabilities=[]), dict(ceiling="standard"),
                       dict(role="adversarial", ceiling="advanced"),
                       dict(effortControl=False, exact=True)):
            with self.subTest(change=change):
                self.assertEqual(self.resolve(**change)["status"], "handoff")
        self.assertEqual(self.resolve(optional=True, available=[])["status"], "handoff")
        self.assertEqual(self.resolve(fresh=False)["rejected"], ["surface-or-isolation"] * len(self.rows))
        self.assertEqual(self.resolve(role="explorer", optional=True, available=[])["status"], "skip")
        self.policy["allowLower"] = True
        self.assertEqual(self.resolve(role="adversarial", ceiling="advanced")["arguments"]["model"], "two")
        self.rows[-2]["capabilities"].append("vision")
        self.assertEqual(self.resolve(capabilities=["read", "tools", "vision"],
                                      required=["vision"])["arguments"]["model"], "three")

    def test_default_effort_inherited_and_resumed_pairs(self):
        self.assertEqual(self.resolve(effortControl=False)["arguments"], {"model": "default"})
        self.rows[0]["portable"] = "high"
        with self.assertRaisesRegex(ValueError, r"hosts.codex\[0\].defaultEffort"):
            self.resolve(exact=True, effortControl=False)
        self.rows[0]["defaultEffort"] = "auto"
        self.policy["requireConfirmed"] = True
        default = self.resolve(exact=True, effortControl=False)
        self.assertEqual(default["arguments"], {"model": "default"})
        self.assertEqual(default["expected"], dict(model="default", effort="auto"))
        self.assertIs(default["requireConfirmed"], True)
        inherited = dict(model="two", effort="b")
        chosen = self.resolve(modelControl=False, inherited=inherited)
        self.assertEqual(chosen["arguments"], {})
        self.assertEqual(chosen["selected"]["disposition"], "inherited")
        resume = dict(resume=chosen["selected"]["bindingDigest"], inherited=inherited)
        self.assertEqual(self.resolve(**resume)["arguments"], {})
        for change in (dict(available=[]), dict(inherited=dict(model="two", effort="a")),
                       dict(floor="frontier"), dict(pin="one"), dict(fresh=False)):
            self.assertEqual(self.resolve(**(resume | change))["status"], "handoff")

    def test_role_requirements_and_confirmation_survive_launch_preferences(self):
        self.assertIs(self.resolve()["requireConfirmed"], False)
        self.policy["requireConfirmed"] = True
        self.policy["roles"]["reviewer"] = dict(required=["vision"], effort="medium", exact=True)
        self.assertEqual(self.resolve()["status"], "handoff")
        self.live["capabilities"].append("vision")
        self.assertEqual(self.resolve()["status"], "handoff")
        for row in self.rows:
            row["capabilities"].append("vision")
        result = self.resolve(effort="high")
        self.assertEqual(result["arguments"], dict(model="one", effort="a"))
        self.assertIs(result["requireConfirmed"], True)
        self.assertEqual(self.resolve(effort="high", exact=True)["status"], "handoff")
        self.assertEqual(self.resolve(pin="two")["status"], "handoff")
        self.assertEqual(self.resolve(required=["write"])["status"], "handoff")

    def test_live_pair_exclusion_and_resume_identity(self):
        decision = self.resolve()
        binding = decision["selected"]["bindingDigest"]
        other = self.resolve(available=[entry for entry in self.live["available"] if entry["model"] != "two"])
        self.assertEqual(other["arguments"], dict(model="one", effort="a"))
        self.assertNotEqual(binding, other["selected"]["bindingDigest"])
        self.assertEqual(self.resolve(resume=binding, inherited=other["expected"])["status"], "handoff")
        self.assertEqual(self.resolve(exclude=binding)["arguments"], dict(model="one", effort="a"))
        self.assertEqual(self.resolve(exclude=binding, pin="two")["status"], "handoff")
        for pair in (dict(model="two", effort="a"), dict(model="one", effort="b"), dict(model="two")):
            with self.subTest(pair=pair):
                self.assertEqual(self.resolve(available=[pair])["status"], "handoff")
        continuation = dict(resume=binding, inherited=decision["expected"], floor=decision["assessment"])
        self.assertEqual(self.resolve(**continuation)["status"], "selected")
        self.assertEqual(self.resolve(**dict(continuation, resume="0"*64))["status"], "handoff")
        self.assertEqual(self.resolve(**continuation, available=[dict(model="one", effort="a")])["status"],
                         "handoff")

    def test_distance_binding_order_and_lower_choice(self):
        self.policy["allowLower"] = True
        self.assertEqual(self.resolve(role="adversarial", ceiling="advanced")["assessment"], "advanced")
        only_fast = [self.live["available"][-1]]
        self.assertEqual(self.resolve(available=only_fast)["status"], "handoff")
        self.assertEqual(self.resolve(available=only_fast + [self.live["available"][2]])["assessment"], "advanced")
        self.assertEqual(self.resolve(role="adversarial", pin="four")["status"], "handoff")
        self.assertEqual(self.resolve(pin="one")["arguments"], dict(model="one", effort="a"))
        self.rows[1]["portable"] = "high"
        self.assertEqual(self.resolve()["arguments"]["model"], "one")
        self.rows.reverse()
        self.assertEqual(self.resolve()["arguments"]["model"], "two")
        self.assertEqual(self.resolve(role="explorer", floor="standard", effort="high")["arguments"]["model"],
                         "two")
        self.rows[2]["surfaces"] = ["session"]
        self.policy["hosts"]["claude-code"] = [self.rows[2]]
        self.assertEqual(self.resolve(host="claude-code", surface="session")["arguments"]["model"], "two")
        self.assertEqual(self.resolve(host="claude-code")["status"], "handoff")
        self.assertEqual(self.resolve(surface="session")["arguments"]["model"], "two")
        self.assertEqual(self.resolve(role="explorer", floor="standard")["assessment"], "advanced")
        self.assertEqual(self.resolve(role="explorer", ceiling="fast")["assessment"], "fast")

    def test_exact_effort_excludes_a_known_mismatch_from_either_source(self):
        for source in ("role", "launch"):
            with self.subTest(source=source):
                self.policy["roles"]["reviewer"] = dict(exact=source == "role", effort="high")
                launch = dict(exact=source == "launch")
                self.assertEqual(self.resolve(pin="one", **launch)["status"], "handoff")
                self.assertEqual(self.resolve(pin="two", **launch)["status"], "selected")

    def test_mapped_defaults_cannot_reclassify_existing_pairs(self):
        self.rows[0].update(model="two", defaultEffort="b")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.resolve()
        with self.assertRaisesRegex(ValueError, r"hosts.codex\[0\].*duplicate"):
            self.helper.decode('{"hosts":{"codex":[{"model":"a","model":"b"}]}}')

    def test_invalid_policy_errors_identify_field(self):
        for key, value in (("roles", {"alien": {}}), ("version", True), ("version", 2),
                           ("mode", "automatic"), ("allowLower", 1), ("hosts", {"codex": self.rows * 2}),
                           ("roles", {"reviewer": {"minimum": "fast"}})):
            with self.assertRaisesRegex(ValueError, key):
                self.helper.validate(dict(self.policy, **{key: value}))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.helper.decode('{"mode":"off","mode":"select"}')
        for mode in ("off", "observe"):
            self.policy["mode"] = mode
            self.assertEqual(self.resolve()["status"], "inherited")

    def test_trust_candidate_changes_absence_and_resume(self):
        from tests.quiet_git import quieten
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

        def commit():
            git("add", "-A")
            git("-c", "user.name=Test", "-c", "user.email=test@example.com",
                "commit", "--allow-empty", "-qm", "fixture")
            return git("rev-parse", "HEAD")

        def run(*args, error=None):
            p = subprocess.run([sys.executable, "-B", self.script, *args], cwd=root,
                               input=json.dumps(self.live), capture_output=True, text=True)
            if error:
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(error, p.stderr)
                self.assertNotIn("SECRET", p.stderr)
                return
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        git("init", "-q")
        quieten(root)
        absent = commit()
        candidate = root / ".agents/model-policy.json"
        candidate.parent.mkdir()
        candidate.write_text(json.dumps(self.policy))
        trusted = commit()
        self.assertEqual(run("explain")["status"], "inherited")
        store = root / ".git/model-selection"
        self.assertFalse(store.exists())
        store.mkdir()
        source = store / "source.json"
        for content in ('{"version":1,"mode":"off"}', None):
            candidate.write_text(content) if content else candidate.unlink()
            commit()
            for revision, status in ((trusted, "selected"), (absent, "inherited"), ("0"*40, None)):
                source.write_text(json.dumps(dict(commit=revision)))
                if status:
                    self.assertEqual(run("explain")["status"], status)
                else:
                    run("doctor", error="commit")
        source.write_text(json.dumps(dict(commit=trusted)))
        (candidate.parent / "other").write_text("present")
        source.write_text(json.dumps(dict(commit=commit())))
        self.assertEqual(run("explain")["status"], "inherited")
        source.write_text(json.dumps(dict(commit=trusted)))
        original = run("doctor")["policyDigest"]
        git("replace", trusted, absent)
        self.assertEqual(run("doctor")["policyDigest"], original)
        self.assertEqual(run("explain")["status"], "selected")
        git("replace", "-d", trusted)
        digest = run("pin", "work")["policyDigest"]
        alternate = dict(self.policy, requireConfirmed=True)
        candidate.write_text(json.dumps(alternate))
        source.write_text(json.dumps(dict(commit=commit())))
        self.assertNotEqual(run("doctor")["policyDigest"], digest)
        run("pin", "work", error="snapshot exists")
        self.assertIs(run("explain")["requireConfirmed"], True)
        resumed = run("resume", "work", digest)
        self.assertIs(resumed["requireConfirmed"], False)
        self.assertEqual(resumed["requested"]["policyDigest"], original)
        self.assertEqual(resumed["arguments"], dict(model="two", effort="b"))
        path = store / "work.json"
        path.write_text(json.dumps(dict(self.policy, requireConfirmed=True)))
        run("resume", "work", digest, error="snapshot")
        path.write_text(json.dumps(dict(self.policy, mode="observe")))
        run("resume", "work", digest, error="snapshot")
        path.write_text('{"version":1,"mode":"off"}')
        run("resume", "work", digest, error="snapshot")
        path.unlink()
        run("resume", "work", digest, error="snapshot")
        copy = store / "copy.json"
        copy.write_text(json.dumps(self.policy))
        path.symlink_to(copy)
        run("resume", "work", digest, error="regular private file")
        candidate.write_text('{"version":1,"mode":"select","roles":{"reviewer":{"SECRET":1}}}')
        source.write_text(json.dumps(dict(commit=commit())))
        run("doctor", error="roles.reviewer")
        source.write_text("bad")
        run("doctor", error="source")
        source.unlink()
        candidate.write_text(json.dumps(dict(commit=trusted)))
        source.symlink_to(candidate)
        run("doctor", error="regular private file")
        source.unlink()
        candidate.unlink()
        candidate.symlink_to("absent")
        source.write_text(json.dumps(dict(commit=commit())))
        run("doctor", error="regular file")


class StrategyFixture:
    script = ROOT / "skills/compound-delivery-kernel/scripts/delivery_strategy.py"
    vectors = ROOT / "tests/fixtures/model-selection/strategy.json"

    def setUp(self):
        spec = importlib.util.spec_from_file_location("delivery_strategy", self.script)
        self.strategy = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(self.strategy)
        self.example = json.loads(self.vectors.read_bytes())
        self.model = self.example["model"]
        self.config = self.example["strategy"]
        self.request = self.example["filter"]["request"]
        self.facts = self.example["filter"]["facts"]

    def proposal(self, **choices):
        request = self.request | {"preferences": choices}
        return self.strategy.resolve(request, self.facts, self.model, self.config, "a" * 40)

    @staticmethod
    def write_facts(root, facts):
        folder = root / ".git/delivery-strategy"
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / (facts["scope"]["delivery"] + ".json")
        path.write_text(json.dumps(facts))
        path.chmod(0o600)
        return path


class StrategyTests(StrategyFixture, unittest.TestCase):
    def test_a_returned_proposal_neither_changes_nor_tracks_its_inputs(self):
        result = self.proposal()
        original = json.dumps(result)
        self.facts["scope"]["revision"] += 1
        self.facts["grant"]["permissions"].clear()
        self.config["limits"]["checks"].clear()
        self.assertEqual(json.dumps(result), original)
        result["scope"]["revision"] = 10
        result["authority"]["grant"].append("assign")
        self.assertEqual(self.facts["scope"]["revision"], 2)
        self.assertEqual(self.facts["grant"]["permissions"], [])

    def test_frozen_role_targets_and_financial_floor(self):
        original = json.dumps(self.example)
        for row in self.example["expected"]:
            trial = self.example[row["subject"]]
            facts = trial["facts"]
            live = facts["live"][0] | {"role": row["role"]}
            request = trial["request"] | {"preferences": {"intelligence": row["intelligence"]}}
            with self.subTest(case=row):
                result = self.strategy.resolve(request, facts | {"live": [live]}, self.model, self.config, "a" * 40)
                self.assertTrue(result["advisory"])
                self.assertEqual(result["status"], "eligible")
                role = result["roles"][0]
                for key in ("role", "floor", "model", "effort", "class", "reason"):
                    self.assertEqual(role[key], row[key])
                self.assertEqual(role["risks"], ["financial"] if row["subject"] == "credit" else [])
                self.assertEqual(role["required"], ["read", "write"])
                self.assertEqual(role["host"], "codex")
                self.assertEqual(role["surface"], "subagent")
                self.assertEqual(result["mode"], "select")
                self.assertEqual(result["unknown"], ["cost", "notification"])
        self.assertEqual(json.dumps(self.example), original)

    def test_floor_and_capability_and_effort_are_constraints_on_every_choice(self):
        live = self.facts["live"][0]
        with patch.dict(live, required=["tools"]):
            self.assertEqual(self.proposal()["roles"][0]["required"], ["read", "tools", "write"])
            with patch.dict(live, capabilities=["read", "write"]):
                missing = self.proposal()
                self.assertEqual(missing["status"], "held")
                self.assertIn("capabilities", missing["roles"][0]["rejected"])
                self.assertFalse(missing["decisions"]["assignment"]["eligible"])
            self.assertEqual(self.proposal()["status"], "eligible")
        for source, limits in (("repository", self.config["limits"]), ("host", self.facts["limits"])):
            with patch.dict(limits, floor="frontier"):
                constrained = self.proposal(intelligence="economy")
                self.assertEqual(constrained["status"], "eligible")
                role = constrained["roles"][0]
                self.assertEqual(role["floors"][source + "-limit"], "frontier")
                self.assertEqual((role["floor"], role["class"], role["model"]), ("frontier", "frontier", "sample-strong"))
        self.model["roles"] = {"executor": {"minimum": "advanced", "effort": "high", "exact": True,
                                             "required": ["tools"]}}
        self.facts["live"].append(live | {"role": "planner", "surface": "session"})
        result = self.proposal(intelligence="economy")
        self.assertEqual([r["class"] for r in result["roles"]], ["advanced", "advanced"])
        self.assertEqual(result["roles"][0]["required"], ["read", "tools", "write"])
        self.facts["live"].pop()
        for change, reason in (({"capabilities": ["read", "write"]}, "capabilities"),
                               ({"available": []}, "unavailable-or-refused"),
                               ({"ceiling": "standard"}, "class-limit"),
                               ({"modelControl": False}, "unconfirmed-inheritance"),
                               ({"effortControl": False}, "effort-control"),
                               ({"effort": "low", "exact": True}, "exact-effort"),
                               ({"fresh": False}, "surface-or-isolation")):
            with self.subTest(change=change):
                self.facts["live"][0] = live | change
                refused = self.proposal(intelligence="quality")
                self.assertEqual(refused["status"], "held")
                self.assertIn(reason, refused["roles"][0]["rejected"])
                self.assertNotIn("model", refused["roles"][0])
                self.assertFalse(refused["decisions"]["assignment"]["eligible"])
        self.facts["live"][0] = live
        self.facts["confirmation"] = {}
        uncertain = self.proposal(intelligence="economy")
        self.assertEqual(uncertain["status"], "held")
        self.assertEqual(set(uncertain["unknown"]), {"cost", "model", "effort", "notification"})
        self.assertEqual(uncertain["roles"][0]["floor"], "advanced")
        self.model["requireConfirmed"] = False
        self.assertEqual(self.proposal()["status"], "eligible")

    def test_the_current_approval_and_review_are_bound_to_the_frozen_role_and_scope(self):
        before = self.proposal(intelligence="economy")
        other = self.proposal(intelligence="quality")
        self.assertNotEqual(before["revision"], other["revision"])
        self.assertEqual(before["source"], other["source"])
        self.assertEqual(before["checks"], other["checks"])
        self.assertEqual(before["permissions"], other["permissions"])
        self.assertEqual(before["revision"], self.proposal(intelligence="economy")["revision"])
        self.facts["scope"]["revision"] += 1
        stale = self.proposal(intelligence="economy")
        self.assertNotEqual(stale["revision"], before["revision"])
        self.assertEqual(stale["permissions"], [])
        self.assertFalse(stale["decisions"]["assignment"]["eligible"])

    def test_a_conflicting_pair_holds_and_quality_uses_the_strongest_approved_alternative(self):
        live = self.facts["live"][0]
        live["available"].pop()
        chosen = self.proposal(intelligence="quality")
        self.assertEqual(chosen["roles"][0]["model"], "sample-careful")
        self.assertEqual(chosen["roles"][0]["class"], "advanced")
        self.assertEqual(chosen["roles"][0]["effort"], "deep")
        live["pin"] = "sample-small"
        pinned = self.proposal(intelligence="quality")["roles"][0]
        self.assertEqual(pinned["model"], "sample-small")
        self.assertEqual(pinned["class"], "standard")
        live["modelControl"] = False
        live["inherited"] = {"model": "sample-small", "effort": "normal"}
        live["resume"] = pinned["bindingDigest"]
        self.assertEqual(self.proposal()["roles"][0]["disposition"], "inherited")
        for change in (dict(resume="0" * 64), dict(exclude=pinned["bindingDigest"]), dict(floor="advanced")):
            with patch.dict(live, change):
                self.assertEqual(self.proposal()["status"], "held")
        self.facts["task"].update(raiseTo="advanced", reason="New shared behavior")
        self.assertEqual(self.proposal()["status"], "held")

    def test_inherited_execution_still_blocks_impossible_assignments(self):
        from itertools import product

        case = self.example["credit"]
        request = case["request"] | {"preferences": {"autonomy": "autonomous"}}
        for commit, policy in ((None, self.strategy.model.OFF), ("a" * 40, {"version": 1, "mode": "off"})):
            def trial(**overrides):
                live = case["facts"]["live"][0] | overrides
                facts = case["facts"] | {"live": [live]}
                return self.strategy.resolve(request, facts, policy, {"version": 1}, commit)

            def allowed(**overrides):
                ready = trial(**overrides)
                self.assertEqual(ready["status"], "eligible")
                self.assertEqual(ready["execution"], "inherited")
                self.assertTrue(ready["decisions"]["assignment"]["eligible"])
                self.assertEqual(ready["roles"][0]["status"], "inherited")
                self.assertNotIn("model", ready["roles"][0])
                self.assertNotIn("arguments", ready["roles"][0])

            def denied(reason, **conflict):
                with self.subTest(commit=commit, conflict=conflict):
                    held = trial(**conflict)
                    self.assertEqual(held["status"], "held")
                    self.assertEqual(held["execution"], "inherited")
                    self.assertEqual(held["roles"][0]["status"], "handoff")
                    self.assertIn(reason, held["roles"][0]["rejected"])
                    self.assertIn(reason, str(held["issues"]))
                    self.assertNotIn("model", held["roles"][0])
                    self.assertFalse(held["decisions"]["assignment"]["eligible"])

            allowed()
            denied("surface-or-isolation", fresh=False)
            denied("unavailable-or-refused", available=[])
            denied("class-limit", ceiling="standard")
            allowed(floor="advanced", ceiling="advanced")
            denied("class-limit", floor="frontier", ceiling="advanced")
            denied("capabilities", capabilities=["read"])
            denied("capabilities", required=["vision"], capabilities=["read", "write"])
            allowed(required=["vision"], capabilities=["read", "write", "vision"])
            denied("operator-pin", pin="other")

            pairs = case["facts"]["live"][0]["available"]
            for model_control, effort_control, resumed in product((False, True), repeat=3):
                controls = {"modelControl": model_control, "effortControl": effort_control}
                if resumed:
                    controls["resume"] = "b" * 64
                allowed(**controls)
                if model_control and not resumed:
                    allowed(**controls, pin=pairs[1]["model"])
                else:
                    denied("unconfirmed-inheritance", **controls, pin=pairs[1]["model"])
                confirmed = controls | {"inherited": pairs[1]}
                allowed(**confirmed, pin=pairs[1]["model"])
                denied("operator-pin", **confirmed, pin=pairs[2]["model"])
                for conflict in (pairs[2], pairs[1] | {"model": "other"}, pairs[1] | {"effort": "other"}):
                    denied("unavailable-or-refused", **confirmed, available=[conflict])

            optional = trial(role="explorer", available=[], optional=True)
            self.assertEqual(optional["roles"][0]["status"], "skip")
            self.assertEqual(optional["status"], "eligible")
            self.assertTrue(optional["decisions"]["assignment"]["eligible"])
            denied("unavailable-or-refused", role="explorer", available=[], optional=False)
            denied("unavailable-or-refused", role="executor", available=[], optional=True)

    def test_a_lead_raise_is_separate_from_the_risk_floor_and_the_intelligence_reason(self):
        for name, risk in (("filter", "fast"), ("credit", "advanced")):
            case = self.example[name]
            request = case["request"] | {"preferences": {"intelligence": "economy"}}
            case["facts"]["task"].update(raiseTo="frontier", reason="Shared behavior changed")
            proposal = self.strategy.resolve(request, case["facts"], self.model, self.config, "a" * 40)
            role = proposal["roles"][0]
            self.assertEqual(role["floors"]["risk"], risk)
            self.assertEqual(role["floors"]["raise"], "frontier")
            self.assertEqual(role["raiseReason"], "Shared behavior changed")
            self.assertEqual((role["floor"], role["class"], role["model"]), ("frontier", "frontier", "sample-strong"))
            self.assertEqual(role["reason"], "required-minimum")
        explanation = "Lead judgement. " * 15
        self.assertEqual(len(explanation), 240)
        self.config["limits"]["floor"] = "frontier"
        self.facts["task"].update(raiseTo="advanced", reason=explanation)
        chosen = self.proposal(intelligence="economy")
        self.assertEqual(chosen["status"], "eligible")
        role = chosen["roles"][0]
        self.assertEqual(role["raiseReason"], explanation)
        self.assertEqual(role["floors"]["raise"], "advanced")
        self.assertEqual(role["floors"]["repository-limit"], "frontier")
        self.assertEqual((role["floor"], role["class"], role["model"]), ("frontier", "frontier", "sample-strong"))
        self.assertEqual(role["required"], ["read", "write"])
        with patch.dict(self.facts["live"][0], capabilities=["read"]):
            held = self.proposal(intelligence="economy")
            self.assertEqual(held["status"], "held")
            self.assertIn("capabilities", held["roles"][0]["rejected"])
            self.assertFalse(held["decisions"]["assignment"]["eligible"])
        for reason in ("", "line one\nline two", "first\rsecond", "x" * 241):
            self.facts["task"]["reason"] = reason
            self.assertEqual(self.proposal()["status"], "held")

    def test_a_preference_or_hint_cannot_activate_selection_or_supply_an_unknown_effort(self):
        for mode in ("off", "observe"):
            with patch.dict(self.model, mode=mode):
                result = self.proposal(intelligence="quality")
                self.assertEqual(result["execution"], "inherited")
                self.assertEqual(result["mode"], mode)
                self.assertNotIn("arguments", result["roles"][0])
                if mode == "off":
                    self.assertEqual(result["roles"][0]["status"], "inherited")
                    self.assertNotIn("model", result["roles"][0])
                else:
                    self.assertEqual(result["roles"][0]["status"], "recommended")
                    self.assertEqual(result["roles"][0]["model"], "sample-strong")
        for field in ("model", "effort"):
            with patch.dict(self.facts["confirmation"], {field: False}):
                result = self.proposal()
                self.assertEqual(result["status"], "held")
                self.assertEqual(result["unknown"], sorted(["cost", "notification", field]))
        row = self.model["hosts"]["codex"][0]
        del row["effort"]
        row["portable"] = "unknown"
        self.facts["live"][0]["available"] = [{"model": "sample-small"}]
        uncertain = self.proposal()
        self.assertEqual(uncertain["status"], "held")
        self.assertIsNone(uncertain["roles"][0]["effort"])
        self.assertIn("effort", uncertain["unknown"])

    def test_verified_notification_and_an_optional_explorer_are_distinct_from_missing_support(self):
        self.assertEqual(self.proposal()["unknown"], ["cost", "notification"])
        self.facts["confirmation"]["notification"] = True
        self.assertEqual(self.proposal()["unknown"], ["cost"])
        explorer = self.facts["live"][0] | {"role": "explorer", "optional": True, "available": []}
        self.facts["live"].append(explorer)
        optional = self.proposal()
        self.assertEqual(optional["roles"][1]["status"], "skip")
        self.assertEqual(optional["status"], "eligible")
        explorer["optional"] = False
        mandatory = self.proposal()
        self.assertEqual(mandatory["roles"][1]["status"], "handoff")
        self.assertEqual(mandatory["status"], "held")
        self.assertFalse(mandatory["decisions"]["assignment"]["eligible"])

    def test_unavailable_facts_keep_the_repository_obligations_visible_and_hold_every_decision(self):
        result = self.strategy.resolve(self.request, None, self.model, self.config, "a" * 40)
        self.assertEqual(result["status"], "held")
        self.assertEqual(result["roles"], [])
        self.assertEqual([c["name"] for c in result["checks"]], ["tests"])
        self.assertEqual(result["concurrency"]["value"], 4)
        self.assertEqual(result["permissions"], [])
        self.assertFalse(any(r["eligible"] for r in result["decisions"].values()))
        self.assertTrue(any("facts" in reason for reason in result["issues"]))

    def test_verified_install_rehearses_the_same_proposal_without_changing_a_trace(self):
        import contextlib
        import os
        from agent_skills.release import build_release, verify_release
        from tests.lifecycle_support import initialize_repository, run_git
        from tests.quiet_git import quieten

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, metadata, source = base / "product.zip", base / "release.json", base / "unpacked"
            build_release(ROOT, archive, metadata, release_id="strategy-example", profile_id="core")
            verify_release(archive, metadata, extract_to=source)
            root = initialize_repository(base)
            quieten(root)
            subprocess.run([sys.executable, "-B", "-m", "agent_skills.cli", "--root", root,
                            "install", "--archive", archive, "--metadata", metadata, "--maintenance"],
                           cwd=source, check=True, stdout=subprocess.PIPE)
            script = Path("skills/compound-delivery-kernel/scripts/delivery_strategy.py")
            common = root / ".git"
            registration = common / "model-selection/source.json"
            model_file = root / ".agents/model-policy.json"
            config = root / ".agents/delivery-strategy.json"
            public = root / ".orchestration/state"
            public.mkdir(parents=True)
            (public / "journal.jsonl").write_text('{"example":"private"}\n')
            (public / "state.json").write_text('{"assignment":"previous"}\n')
            (common / "model-observations").mkdir()
            (common / "model-observations/v1.json").write_text('{"attempts":[]}\n')
            marker = base / "host-calls"
            marker.write_text("existing trace\n")
            for name in ("codex", "claude", "gh"):
                fake = base / name
                fake.write_text('#!/bin/sh\necho launched >> "' + str(marker) + '"\nexit 1\n')
                fake.chmod(0o700)

            def trace():
                return {p.relative_to(base): p.read_bytes() for p in root.rglob("*") if p.is_file()} | {
                    "calls": marker.read_bytes()}

            def rehearse(request, host=".agents", *, invalid=False, expected=None):
                before = trace()
                with contextlib.chdir(root):
                    lead = self.strategy.propose(request)
                projected = root / host / script
                self.assertEqual(projected.resolve(), (root / ".agent-skills/current" / script).resolve())
                self.assertEqual(projected.read_bytes(), self.script.read_bytes())
                done = subprocess.run([sys.executable, "-B", projected], input=json.dumps(request),
                                      cwd=root, text=True, capture_output=True, timeout=30)
                self.assertEqual(done.returncode, int(invalid), done)
                self.assertEqual(done.stderr, "")
                cli = json.loads(done.stdout)
                self.assertEqual(cli, lead)
                if expected:
                    for actual in (lead, cli):
                        self.assertEqual(actual["choices"], expected["choices"])
                        checks = {item["name"]: item["role"] for item in actual["checks"]}
                        self.assertEqual(checks, expected["checks"])
                        for field in ("approvals", "eligible"):
                            self.assertEqual({k: v[field] for k, v in actual["decisions"].items()}, expected[field])
                self.assertEqual(trace(), before)
                self.assertTrue(lead["advisory"])
                return lead

            def register(mode):
                model_file.write_text(json.dumps(self.model | {"mode": mode}))
                config.write_text(json.dumps(self.config))
                run_git(root, "add", "-f", str(model_file), str(config))
                run_git(root, "commit", "-qm", "Operator policy")
                registration.write_text(json.dumps({"commit": run_git(root, "rev-parse", "HEAD")}))

            with patch.dict(os.environ, PATH=str(base) + os.pathsep + os.environ["PATH"]):
                inherited = rehearse(self.request)
                self.assertEqual((inherited["mode"], inherited["status"]), ("off", "inherited"))
                self.assertFalse(registration.parent.exists())
                self.assertFalse((common / "delivery-strategy").exists())
                registration.parent.mkdir(mode=0o700)
                (registration.parent / "prior.json").write_text('{"version":1,"mode":"off"}')
                (registration.parent / "prior.sqlite").write_bytes(b"existing private history")
                for mode in ("off", "observe", "select"):
                    register(mode)
                    for host, native in ((".agents", "codex"), (".claude", "claude-code")):
                        for name in ("filter", "credit"):
                            case = self.example[name]
                            case["facts"]["live"][0]["host"] = native
                            self.write_facts(root, case["facts"])
                            expected = self.example["installed"][name]
                            request = case["request"] | {"preferences": expected["preferences"]}
                            result = rehearse(request, host, expected=expected)
                            self.assertEqual(result["mode"], mode)
                            self.assertEqual(result["execution"], "unchanged" if mode == "select" else "inherited")
                            role = result["roles"][0]
                            self.assertEqual(role["host"], native)
                            self.assertEqual(role["floor"], "standard" if name == "filter" else "advanced")
                            self.assertNotIn("arguments", result)
                            self.assertNotIn("arguments", role)
                            if mode == "off":
                                self.assertNotIn("model", role)
                            else:
                                expected = next(r for r in self.example["expected"] if r["subject"] == name
                                                and r["role"] == "executor" and r["intelligence"] == (
                                                    "economy" if name == "credit" else "balanced"))
                                for key in ("role", "model", "effort", "class", "reason"):
                                    self.assertEqual(role[key], expected[key])
                self.assertEqual(rehearse(self.request | {"facts": self.facts}, invalid=True)["status"], "held")
                registration.write_text('{"commit":"bad"}')
                self.assertEqual(rehearse(self.request, invalid=True)["status"], "held")


class ModelComparisonTests(unittest.TestCase):
    pilot = ROOT / "docs/plans/model-selection/pilot"
    script = ROOT / "skills/compound-delivery-kernel/scripts/model_comparison.py"

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("comparison", cls.script)
        cls.helper = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(cls.helper)
        cls.cases = cls.helper.frozen(cls.pilot)

    def setUp(self):
        self.day = 86_400_000
        self.scores = [dict(case=n, arm=arm, correct=2, missed=0, unsupported=0, invalid=0,
                            critical=0, confirmed=True, elapsedMs=100)
                       for n in range(1, 13) for arm in ("inherited", "selected")]
        self.group = dict(role="plan-review", host="codex", risk="high", policy="balanced", windowStart=0)
        self.work = []
        self.study = dict(scores=self.scores, cohort=self.group, asOf=28*self.day, minimumPairs=2,
                          expected=["one", "two"], outcomes=self.work)
        for n, pair in enumerate(self.study["expected"]):
            for arm in ("inherited", "selected"):
                aid = f"{arm}-{n}"
                self.work.append(dict(pair=pair, arm=arm, **self.group, status="accepted", confirmed=True,
                                      startedAt=100, endedAt=200, defects=[], defectsThrough=28*self.day,
                                      late=0, repairs=0, rounds=1, attempts=[aid],
                                      receipts=[self.cost(aid, 10 if arm == "inherited" else 7)]))

    @staticmethod
    def cost(aid, value):
        return dict(attemptId=aid, cost=dict(value=value, unit="USD", coverage="full"))

    def result(self):
        return self.helper.compare(self.cases, self.study)

    def test_full_matched_study_and_independent_vetoes(self):
        good = self.result()
        self.assertEqual(good["verdict"], "recommend")
        self.assertEqual(good["selected"]["perAccepted"], {"USD": 7})
        self.assertEqual(good["selected"]["medianElapsedMs"], 100)
        self.assertFalse(good["changeDefaults"])
        for issue in ("critical", "missed", "unsupported", "invalid", "correct", "missing", "slower",
                      "unconfirmed", "immature", "defects", "quality-gap", "sparse"):
            with self.subTest(issue=issue):
                self.setUp()
                if issue == "critical":
                    self.scores[8]["critical"] = self.scores[9]["critical"] = 1
                elif issue in ("missed", "unsupported", "invalid"):
                    self.scores[9][issue] = 1
                    self.scores[11][issue] = 0
                    self.scores[10][issue] = 1  # A gain on a different case cannot hide a regression.
                elif issue == "correct":
                    self.scores[9][issue] -= 1
                elif issue == "missing":
                    self.scores.pop()
                elif issue == "slower":
                    self.work[1]["endedAt"] += 50
                elif issue == "unconfirmed":
                    self.scores[9]["confirmed"] = False
                elif issue == "immature":
                    self.study["asOf"] -= 1
                elif issue == "defects":
                    self.work[1]["defects"] = [201]
                elif issue == "quality-gap":
                    del self.scores[9]["invalid"]
                else:
                    self.study["minimumPairs"] = 3
                report = self.result()
                self.assertEqual(report["verdict"], "inconclusive")
                self.assertIn(issue, report["reasons"])

    def test_cost_receipt_identity_missing_and_partial_coverage(self):
        self.study["expected"].pop()
        del self.work[2:]
        item = self.work[1]
        item["attempts"] = ["execution", "retry", "consultation"]
        retry = self.cost("retry", 2)
        item["receipts"] = [self.cost("execution", 4), retry, dict(retry), self.cost("consultation", 1)]
        report = self.result()
        self.assertEqual(report["inherited"]["totals"], {"USD": 10})
        self.assertEqual(report["selected"]["totals"], {"USD": 7})
        self.assertEqual((report["selected"]["metered"], report["selected"]["attempts"]), (3, 3))
        self.assertEqual(report["savings"], {"USD": 3})
        self.assertEqual(report["selected"]["medianElapsedMs"], 100)
        last = item["receipts"].pop()
        for extra in ([], [dict(last, cost=dict(last["cost"], coverage="partial"))]):
            item["receipts"] = item["receipts"][:3] + extra
            partial = self.result()
            self.assertEqual((partial["selected"]["metered"], partial["selected"]["attempts"]), (2, 3))
            self.assertEqual(partial["selected"]["totals"], {"USD": 6})
            self.assertIsNone(partial["savings"])
            self.assertEqual(partial["verdict"], "inconclusive")
        item["receipts"] = item["receipts"][:3] + [last, self.cost("retry", 1)]
        self.assertIn("conflict", self.result()["reasons"])

    def test_arm_specific_meter_gaps_and_window_boundaries(self):
        for i, arm, other, value in ((0, "inherited", "selected", 7), (1, "selected", "inherited", 10)):
            with self.subTest(arm=arm):
                self.setUp()
                self.work[i]["attempts"] = []
                report = self.result()
                self.assertEqual(report[arm]["gaps"]["attempts"], 1)
                self.assertIsNone(report[arm]["perAccepted"])
                self.assertEqual(report[other]["perAccepted"], {"USD": value})
                self.assertIsNone(report["savings"])
                self.assertEqual(report["verdict"], "inconclusive")
                self.setUp()
                self.work[i]["receipts"].append(self.cost(self.work[i]["attempts"][0], 17))
                report = self.result()
                self.assertIn("conflict", report[arm]["reasons"])
                self.assertIsNone(report[arm]["perAccepted"])
                self.assertEqual(report[other]["perAccepted"], {"USD": value})
                self.assertIsNone(report["savings"])
                self.assertEqual(report["verdict"], "inconclusive")
                self.setUp()
                self.work[i]["receipts"][0]["cost"]["coverage"] = "partial"
                report = self.result()
                self.assertIn("meter-gap", report["reasons"])
                self.assertIsNone(report["savings"])
                self.assertEqual(report["verdict"], "inconclusive")
                self.setUp()
                self.work[i]["receipts"].clear()
                report = self.result()
                self.assertIn("meter-gap", report[arm]["reasons"])
                self.assertIsNone(report["savings"])
                self.assertEqual(report["verdict"], "inconclusive")
                for field in ("startedAt", "endedAt"):
                    self.setUp()
                    self.work[i][field] = self.day * 14
                    report = self.result()
                    self.assertIn("window", report["reasons"])
                    self.assertEqual((report["matched"], report["unmatched"]), (1, 1))
                    self.assertIsNone(report["savings"])
                    self.assertEqual(report["verdict"], "inconclusive")
                for end in (None, 99, self.study["asOf"] + 1):
                    self.work[i]["endedAt"] = end
                    self.assertEqual(self.result()["matched"], 1)
        self.setUp()
        for row in self.work:
            row.update(startedAt=0, endedAt=self.day * 14 - 1)
        self.assertEqual(self.result()["verdict"], "recommend")

    def test_shared_attempt_is_excluded_from_both_arms(self):
        for index in (0, 1):
            self.work[index].update(attempts=["shared"], receipts=[self.cost("shared", 20)])
        report = self.result()
        for arm, amount in (("inherited", 10), ("selected", 7)):
            self.assertEqual(report[arm]["gaps"], {"conflictingAttempts": 1})
            self.assertIn("conflict", report[arm]["reasons"])
            self.assertEqual((report[arm]["metered"], report[arm]["attempts"]), (1, 1))
            self.assertEqual(report[arm]["totals"], {"USD": amount})
            self.assertIsNone(report[arm]["perAccepted"])
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(report["savings"])

    def test_unknown_dimensions_reduce_matches(self):
        for field in ("host", "policy", "risk"):
            for unknown in (None, "unknown", ""):
                with self.subTest(field=field, unknown=unknown):
                    self.setUp()
                    for item in [self.group, *self.work]:
                        item[field] = unknown
                    report = self.result()
                    self.assertEqual((report["matched"], report["unmatched"]), (0, 2))
                    self.assertIn("unmatched", report["reasons"])
                    self.assertEqual(report["verdict"], "inconclusive")
                    self.assertIsNone(report["savings"])

    def test_report_time_and_observation_window_are_independent(self):
        self.study["asOf"] = 200
        self.work[3]["endedAt"] = 180
        for row in self.work:
            row["defectsThrough"] = 200
        report = self.result()
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["selected"]["medianElapsedMs"], 90)
        self.assertEqual(report["selected"]["gaps"], {})
        self.work[1]["endedAt"] = 201
        report = self.result()
        self.assertEqual((report["matched"], report["unmatched"]), (1, 1))
        self.assertIn("window", report["selected"]["reasons"])
        self.assertEqual(report["selected"]["gaps"], {"elapsed": 1})
        self.assertEqual(report["selected"]["medianElapsedMs"], 80)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(report["savings"])

    def test_earliest_start_and_unfinished_window_endpoint(self):
        self.work[3]["endedAt"] = 180
        for row in [self.group, *self.work]:
            row["windowStart"] = 100
        self.study["asOf"] += 100
        report = self.result()
        self.assertEqual(report["verdict"], "recommend")
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["selected"]["medianElapsedMs"], 90)
        self.work[1]["startedAt"] = 99
        report = self.result()
        self.assertEqual((report["matched"], report["unmatched"]), (1, 1))
        self.assertIn("window", report["selected"]["reasons"])
        self.assertEqual(report["selected"]["gaps"], {"elapsed": 1})
        self.assertEqual(report["selected"]["medianElapsedMs"], 80)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(report["savings"])
        end = 100 + 14 * self.day
        self.work[1].update(status="unresolved", startedAt=end - 1)
        self.work[1].pop("endedAt")
        report = self.result()
        self.assertEqual(report["matched"], 2)
        self.assertNotIn("window", report["reasons"])
        self.work[1]["startedAt"] = end
        report = self.result()
        self.assertEqual((report["matched"], report["unmatched"]), (1, 1))
        self.assertIn("window", report["selected"]["reasons"])
        self.assertEqual(report["selected"]["gaps"], {"elapsed": 1})
        self.assertEqual(report["selected"]["medianElapsedMs"], 80)

    def test_one_sided_and_cross_role_critical_misses(self):
        for index in (8, 9, 16, 17):
            self.setUp()
            self.scores[index]["critical"] = 1
            report = self.result()
            self.assertIn("critical", report["reasons"])
            self.assertIsNone(report["savings"])
            self.assertEqual(report["verdict"], "inconclusive")
        self.setUp()
        del self.scores[17]["elapsedMs"]
        self.assertIn("timing-gap", self.result()["reasons"])
        self.assertEqual(self.result()["verdict"], "inconclusive")
        self.assertIsNone(self.result()["savings"])

    def test_live_work_regressions_and_skewed_medians(self):
        for field in ("late", "repairs"):
            self.setUp()
            self.work[1][field] = 1
            self.assertIn(field, self.result()["reasons"])
            self.assertEqual(self.result()["verdict"], "inconclusive")
            self.assertIsNone(self.result()["savings"])
        self.setUp()
        self.work[1]["defectsThrough"] += 1
        self.assertIn("future-evidence", self.result()["reasons"])
        self.assertEqual(self.result()["verdict"], "inconclusive")
        self.setUp()
        for row in self.work:
            row["receipts"][0]["cost"]["value"] = 7
        self.study["expected"].append("three")
        for row in self.work[:2]:
            key = row["arm"] + "-3"
            self.work.append(dict(row, pair="three", rounds=20, endedAt=600 if row["arm"] == "selected" else 200,
                                  attempts=[key], receipts=[self.cost(key, 7)]))
        self.work[1].update(endedAt=180, rounds=2)
        self.work[3].update(endedAt=190, rounds=3)
        report = self.result()
        self.assertEqual(report["selected"]["medianElapsedMs"], 90)
        self.assertEqual(report["selected"]["medianRounds"], 3)
        self.assertEqual(report["verdict"], "recommend")
        self.work[1]["defects"] = [180, 180 + self.day * 14, 181 + self.day * 14]
        self.assertEqual(self.result()["selected"]["defects"], 1)
        self.assertIn("defects", self.result()["reasons"])
        self.assertEqual(self.result()["verdict"], "inconclusive")

    def test_fractional_meter_totals_and_immature_follow_up(self):
        for row, value in zip(self.work, (0.1, 0.3, 0.2, 0)):
            row["receipts"][0]["cost"]["value"] = value
        report = self.result()
        self.assertEqual(report["inherited"]["totals"], {"USD": 0.3})
        self.assertIn("no-gain", report["reasons"])
        self.assertIsNone(report["savings"])
        self.work[1].update(endedAt=150, defectsThrough=150 + self.day * 14)
        self.assertEqual(self.result()["verdict"], "recommend")
        self.work[1]["defectsThrough"] -= 1
        self.assertEqual(self.result()["selected"]["immature"], 1)
        self.assertIn("immature", self.result()["reasons"])

    def test_matching_dimensions_currency_and_unfinished_work(self):
        for field in self.group:
            with self.subTest(field=field):
                self.setUp()
                self.work[1][field] = 1 if field == "windowStart" else "different"
                report = self.result()
                self.assertEqual((report["matched"], report["unmatched"]), (1, 1))
                self.assertIsNone(report["savings"])
                self.assertEqual(report["verdict"], "inconclusive")
        self.setUp()
        self.work[1]["receipts"][0]["cost"]["unit"] = "EUR"
        report = self.result()
        self.assertEqual(report["selected"]["totals"], {"USD": 7, "EUR": 7})
        self.assertIsNone(report["savings"])
        self.assertEqual(report["verdict"], "inconclusive")
        self.setUp()
        self.work[1].update(status="abandoned", repairs=2)
        self.work[3].update(status="unresolved", late=1)
        self.work.pop(0)
        report = self.result()
        self.assertEqual(report["inherited"]["missing"], 1)
        self.assertEqual([report["selected"][key] for key in ("abandoned", "unresolved", "late", "repairs")],
                         [1, 1, 1, 2])
        self.assertIsNone(report["selected"]["medianElapsedMs"])
        self.assertIsNone(report["savings"])
        self.assertEqual(report["verdict"], "inconclusive")

    def test_wall_time_loss_duplicate_or_incomplete_evidence_and_follow_up(self):
        self.work[1]["defects"] = [199, 200 + self.day*14 + 1]
        self.assertEqual(self.result()["selected"]["defects"], 0)
        for field in ("late", "repairs", "rounds", "defectsThrough", "defects", "confirmed", "endedAt", "attempts"):
            with self.subTest(field=field):
                self.setUp()
                del self.work[1][field]
                self.assertEqual(self.result()["verdict"], "inconclusive")
        self.setUp()
        self.work[3].update(attempts=self.work[1]["attempts"], receipts=self.work[1]["receipts"])
        self.assertIn("conflict", self.result()["reasons"])
        self.assertEqual(self.result()["selected"]["metered"], 0)
        self.setUp()
        self.work[1]["endedAt"] = 150
        self.work[1]["receipts"][0]["cost"]["value"] = 14
        self.assertIn("cost-regression", self.result()["reasons"])
        self.assertEqual(self.result()["verdict"], "inconclusive")
        self.assertIsNone(self.result()["savings"])
        self.setUp()
        self.work[1]["receipts"][0]["cost"]["value"] = 10
        self.work[3]["receipts"][0]["cost"]["value"] = 10
        self.assertEqual(self.result()["verdict"], "inconclusive")
        self.work[1]["endedAt"] = 150
        self.assertEqual(self.result()["verdict"], "recommend")

    def test_frozen_inputs_and_anonymous_copy(self):
        import shutil
        original = (ROOT / "tests/fixtures/model-selection/answers.json").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def invoke(command, *args, data=original, valid=True):
                p = subprocess.run([sys.executable, "-B", self.script, command, self.pilot, *args],
                                   cwd=tmp, input=data, text=True, capture_output=True)
                if valid:
                    self.assertEqual(p.returncode, 0, p.stderr)
                    return json.loads(p.stdout)
                self.assertNotEqual(p.returncode, 0)
                self.assertEqual(p.stdout, "")
            mapping = folder / "private.json"
            scoring = invoke("blind", mapping)
            self.assertIn("The fallback permits read only.", json.dumps(scoring))
            self.assertIn("Only read. Cite fallback", json.dumps(scoring))
            for marker in ("REPORT-MARKER", "LAUNCH-MARKER", "ARM-MARKER", "inherited", "selected"):
                self.assertIn(marker, original)
                self.assertNotIn(marker, json.dumps(scoring))
            links = json.loads(mapping.read_text())
            self.assertEqual(len(links), 2)
            self.assertCountEqual([item["code"] for item in scoring], links.keys())
            self.assertCountEqual([item["answer"] for item in scoring],
                                  [item["answer"] for item in json.loads(original)])
            for item in scoring:
                self.assertEqual(set(item), {"code", "role", "task", "input", "instruction", "expected", "answer"})
                self.assertEqual(item["expected"], self.cases[1]["expected"])
                source = next(row for row in json.loads(original) if row["answer"] == item["answer"])
                self.assertEqual(links[item["code"]], {"case": 1, "arm": source["arm"]})
            self.assertEqual(mapping.stat().st_mode & 0o077, 0)
            invoke("blind", mapping, valid=False)
            invoke("blind", folder / "bad", data=original.replace("The fallback", "REPORT-MARKER-A"), valid=False)
            invoke("blind", folder / "bad", data=original.replace("The fallback", "REPORT-MARKER-B"), valid=False)
            for case in range(1, 13):
                arms = [invoke("dispatch", str(case), arm) for arm in ("selected", "inherited")]
                self.assertEqual(*arms)
                self.assertEqual(set(arms[0]), {"role", "task", "input", "instruction"})
                self.assertNotIn(self.cases[case]["expected"], json.dumps(arms))
            self.scores[1].update(elapsedMs=999, confirmed=False)
            self.scores[3].update(elapsedMs=200, missed=1)
            self.scores[9].update(unsupported=2, correct=3)
            self.scores[17].update(invalid=1, critical=1)
            for i in range(8, 24, 2):
                self.scores[i]["elapsedMs"] = 40 if i < 16 else 60
                self.scores[i + 1]["elapsedMs"] = 200 if i < 16 else 300
            report = invoke("pilot", data=json.dumps(self.scores))
            self.assertEqual(report["verdict"], "inconclusive")
            self.assertFalse(report["changeDefaults"])
            self.assertIsNone(report["savings"])
            roles = report["roles"]
            for role, inherited, selected, extras in (
                ("exploration", 100, 150, dict(confirmed=3, missed=1)),
                ("plan-review", 40, 200, dict(correct=9, unsupported=2)),
                ("implementation-review", 60, 300, dict(invalid=1, critical=1)),
            ):
                counts = dict(confirmed=4, observed=4, timed=4, correct=8, missed=0, unsupported=0,
                              invalid=0, critical=0)
                self.assertEqual(roles[role]["complete"], 4)
                self.assertEqual(roles[role]["inherited"], dict(counts, medianElapsedMs=inherited))
                self.assertEqual(roles[role]["selected"], dict(counts, medianElapsedMs=selected, **extras))
            copied = folder / "pilot"
            shutil.copytree(self.pilot, copied)
            (copied / "cases.json").write_text("[]")
            with self.assertRaises(ValueError):
                self.helper.frozen(copied)
            import hashlib
            manifest = copied / "SHA256SUMS"
            manifest.write_text("".join(hashlib.sha256((copied / name).read_bytes()).hexdigest()
                                        + "  " + name + "\n" for name in ("protocol.md", "cases.json", "scoring.json")))
            with self.assertRaises(ValueError):
                self.helper.frozen(copied)

    def test_installed_offline_comparison_and_disabling_new_work_preserves_old_pins(self):
        from agent_skills.release import build_release, verify_release
        from tests.lifecycle_support import initialize_repository, run_git
        from tests.quiet_git import quieten
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, metadata, source = base / "product.zip", base / "release.json", base / "extracted"
            build_release(ROOT, archive, metadata, release_id="comparison-fixture", profile_id="core")
            verify_release(archive, metadata, extract_to=source)
            root = initialize_repository(base)
            quieten(root)
            subprocess.run([sys.executable, "-B", "-m", "agent_skills.cli", "--root", root,
                            "install", "--archive", archive, "--metadata", metadata, "--maintenance"],
                           cwd=source, check=True, stdout=subprocess.PIPE)
            scripts = root / ".agent-skills/current/skills/compound-delivery-kernel/scripts"

            def invoke(name, *arguments, data=None):
                return json.loads(subprocess.check_output([sys.executable, "-B", scripts / name, *arguments],
                                                          cwd=root, input=json.dumps(data), text=True))

            compare = self.script.name
            for host in (".agents", ".claude"):
                projected = root / host / "skills/compound-delivery-kernel/scripts" / compare
                self.assertEqual(projected.read_bytes(), self.script.read_bytes())
            self.assertEqual(invoke(compare, "compare", self.pilot, data=self.study), self.result())
            self.assertEqual(invoke(compare, "pilot", self.pilot, data=self.scores)["verdict"], "inconclusive")
            policy = "model_policy.py"
            observer = "model_observation.py"
            policy_file = root / ".agents/model-policy.json"
            registration = root / ".git/model-selection/source.json"
            registration.parent.mkdir(mode=0o700)
            launch = dict(role="explorer", host="codex", surface="subagent", fresh=True,
                          modelControl=True, effortControl=True, capabilities=["read"],
                          available=[dict(model="demo", effort="low")])

            def register(config):
                policy_file.write_text(json.dumps(config))
                run_git(root, "add", "-f", ".agents/model-policy.json")
                run_git(root, "commit", "-qm", "Trusted configuration")
                registration.write_text(json.dumps(dict(commit=run_git(root, "rev-parse", "HEAD"))))

            self.assertEqual(invoke(policy, "explain", data=launch)["status"], "inherited")
            pair = {"class": "fast", "model": "demo", "effort": "low", "portable": "low",
                    "capabilities": ["read"], "surfaces": ["subagent"]}
            register(dict(version=1, mode="select", hosts={"codex": [pair]}))
            old = invoke(policy, "pin", "prior")["policyDigest"]
            frozen = invoke(policy, "resume", "prior", old, data=launch)
            self.assertEqual(frozen["arguments"], {"model": "demo", "effort": "low"})
            action = dict(subject="example", stage="explore", role="explorer", selected=frozen["selected"])
            done = invoke(observer, "start", data=action)
            invoke(observer, "receipt", data=dict(done, status="completed"))
            pending = invoke(observer, "start", data=action)
            register(dict(version=1, mode="off"))
            new = invoke(policy, "pin", "after")["policyDigest"]
            self.assertEqual(invoke(policy, "resume", "after", new, data=launch)["status"], "inherited")
            self.assertEqual(invoke(policy, "resume", "prior", old, data=launch), frozen)
            self.assertEqual(len(invoke(observer, "list")["attempts"]), 2)
            store = root / ".git/model-observations/v1.json"
            record = json.loads(store.read_text())
            record["attempts"][0]["receipt"]["endedAt"] = 1
            store.write_text(json.dumps(record))
            invoke(observer, "purge", "unrelated")
            self.assertEqual([row["attemptId"] for row in invoke(observer, "list")["attempts"]], [pending["attemptId"]])
            self.assertEqual(invoke(policy, "resume", "prior", old, data=launch), frozen)


class RetrospectiveProtocolTests(unittest.TestCase):
    """Pin the existing comparator independently of the private history reader."""

    @classmethod
    def setUpClass(cls):
        import runpy
        cls.data = runpy.run_path(str(ROOT / "tests/fixtures/model-selection/retrospective.py"))
        cls.protocol = runpy.run_path(str(ModelComparisonTests.script))
        cls.cases = cls.protocol["frozen"](ModelComparisonTests.pilot)

    def test_published_pilot_has_twelve_pairs_but_no_live_evidence(self):
        report = self.protocol["pilot"](self.cases, self.data["pilot"]())
        self.assertEqual(sum(group["complete"] for group in report["roles"].values()), 12)
        self.assertEqual(report["roles"]["exploration"]["selected"]["confirmed"], 3)
        self.assertEqual(report["roles"]["plan-review"]["selected"]["missed"], 1)
        self.assertEqual(report["roles"]["implementation-review"]["selected"]["unsupported"], 7)
        self.assertEqual(report["reasons"], ["pilot-only", "no-live-cohort"])
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertIsNone(report["savings"])
        self.assertFalse(report["changeDefaults"])

    def test_remove_and_restore_the_one_consultation_meter(self):
        study, rows = self.data["cohort"](1_800_000_000_000, {})
        costs = {r["attemptId"]: r["receipt"]["cost"] for r in rows}
        for row in study["outcomes"]:
            row["receipts"] = [dict(attemptId=k, cost=costs[k]) for k in row["attempts"]]
        selected = study["outcomes"][-1]
        both = selected["receipts"]
        for complete in (True, False, True):
            selected["receipts"] = both if complete else both[:-1]
            report = self.protocol["compare"](self.cases, study)
            self.assertEqual(report["selected"]["attempts"], 3)
            self.assertEqual(report["selected"]["metered"], 3 if complete else 2)
            self.assertEqual(report["verdict"], "recommend" if complete else "inconclusive")
            self.assertEqual(report["savings"], {"USD": 3} if complete else None)
            self.assertEqual(report["reasons"], [] if complete else ["meter-gap"])
            self.assertFalse(report["changeDefaults"])
