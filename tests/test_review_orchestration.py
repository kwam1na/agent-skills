"""Test-first review acquisition and independent repair-round conformance."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_skills.review_orchestration import (
    ReviewAcquisitionError, obtain_review, prepare_review,
)
from agent_skills.workflows import ReviewRequest, review_work

spec = importlib.util.spec_from_file_location("review_consumer", ROOT / "tests/consumers/workflow_consumer.py")
consumer_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(consumer_module)
FakeConsumer = consumer_module.FakeConsumer
FIXTURE = json.loads((ROOT / "tests/scenarios/core/obtain-review.json").read_text())
BINDINGS = ("release", "graphSha256", "subjectRef", "candidateRef", "round")


def context(candidate="candidate-A", round_number=1):
    return {
        "release": {"releaseId": "release-one", "profile": "core", "archiveSha256": "a" * 64,
                    "metadataSha256": "b" * 64},
        "graphSha256": hashlib.sha256((ROOT / "workflows/delivery-v1.json").read_bytes()).hexdigest(),
        "subjectRef": {"schemaVersion": "workflow-subject-ref/1", "opaque": "subject-one"},
        "candidateRef": {"schemaVersion": "workflow-candidate-ref/1", "opaque": candidate},
        "round": round_number,
    }


def entry(lens, ctx, state="obtained", disposition="aligned"):
    value = {"lens": lens, "state": state, **copy.deepcopy(ctx)}
    if state == "obtained":
        value["result"] = {"outcome": disposition, "findings": [], "evidence": ["retained-evidence"]}
        if disposition == "changes-requested":
            value["result"]["findings"] = ["Correct the boundary check."]
    return value


def envelope(lenses, ctx, dispositions=None):
    dispositions = dispositions or ["aligned"] * len(lenses)
    return {"schemaVersion": "review-acquisition-envelope/1", **copy.deepcopy(ctx),
            "requestedLenses": list(lenses),
            "entries": [entry(lens, ctx, disposition=outcome) for lens, outcome in zip(lenses, dispositions)]}


def attested(value, index=0, realization="separate-host-realization"):
    item = value["entries"][index]
    attestation = {"schemaVersion": "review-realization-attestation/1",
                   **{key: copy.deepcopy(item[key]) for key in BINDINGS},
                   "lens": item["lens"], "realizationRef": realization,
                   "attestationRef": f"attestation-{item['lens']}", "distinctRealization": True,
                   "resultSha256": hashlib.sha256(json.dumps(item["result"], sort_keys=True,
                       separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()}
    item["independence"] = {"status": "attested", "realizationRef": realization,
                            "attestationRef": attestation["attestationRef"]}
    return attestation


class StrategyDecisionTests(unittest.TestCase):
    def setUp(self):
        # Release qualification imports the review sensors in isolation from repository-only fixtures.
        from tests.test_workflow_observation import StrategyFixture
        self.trial = StrategyFixture()
        self.trial.setUp()
        self.proposal = self.trial.proposal

    def approve(self, proposal, *names):
        for name in names:
            decision = dict(scope=copy.deepcopy(self.trial.facts["scope"]), actor="maintainer", fresh=True,
                            revision=proposal["revision"], result="approved")
            if name == "human":
                decision["evidenceDigest"] = proposal["evidenceDigest"]
            self.trial.facts.setdefault("decisions", {})[name] = decision

    def record_checks(self, result):
        for check in result["checks"]:
            role = {"independent": "reviewer", "adversarial": "adversarial"}.get(check["name"], "command")
            self.assertEqual(check["role"], role)
            proof = dict(scope=copy.deepcopy(self.trial.facts["scope"]), fresh=True, role=role, check=check["name"],
                         record=check["name"] + "-record", result="passed")
            if role != "command":
                proof.update(independent=True, actor=role + "-person", attestation="proof-" + role)
            self.trial.facts.setdefault("evidence", {})[check["name"]] = proof

    def test_each_autonomy_preserves_the_operators_decisions_and_every_checkpoint(self):
        for autonomy in ("supervised", "guided", "autonomous"):
            with self.subTest(autonomy=autonomy):
                self.trial.facts = json.loads(self.trial.vectors.read_bytes())["filter"]["facts"]
                grant = self.trial.facts["grant"]
                grant["permissions"].remove("delegate")
                pending = self.proposal(autonomy=autonomy)
                self.assertFalse(pending["decisions"]["acceptance"]["eligible"])
                expected = "delegate" if autonomy == "autonomous" else "strategy"
                self.assertIn(expected, pending["decisions"]["acceptance"]["missing"])
                grant["permissions"].append("delegate")
                if autonomy == "guided":
                    assignment = self.proposal(autonomy=autonomy)["decisions"]["assignment"]
                    self.assertFalse(assignment["eligible"])
                    self.assertEqual(assignment["missing"], ["strategy"])
                self.record_checks(pending)
                if autonomy != "autonomous":
                    self.approve(self.proposal(autonomy=autonomy), "strategy")
                ready = self.proposal(autonomy=autonomy)
                self.assertTrue(ready["decisions"]["acceptance"]["eligible"])
                self.assertEqual(ready["decisions"]["assignment"]["eligible"], autonomy != "supervised")
                self.assertEqual(ready["decisions"]["integration"]["eligible"], autonomy == "autonomous")
                self.approve(ready, "assignment", "integration")
                approved = self.proposal(autonomy=autonomy)["decisions"]
                self.assertTrue(approved["assignment"]["eligible"])
                self.assertTrue(approved["integration"]["eligible"])
                self.trial.facts["limits"]["checkpoints"] = ["owner"]
                changed = self.proposal(autonomy=autonomy)
                self.approve(changed, "strategy", "assignment", "integration")
                held = self.proposal(autonomy=autonomy)["decisions"]
                for action in ("assignment", "integration"):
                    self.assertFalse(held[action]["eligible"])
                    self.assertIn("checkpoint:owner", held[action]["missing"])
                self.approve(changed, "checkpoint:owner")
                self.assertTrue(self.proposal(autonomy=autonomy)["decisions"]["integration"]["eligible"])

    def test_grants_and_approval_scope_are_required_even_with_current_checks_and_revision(self):
        self.record_checks(self.proposal())
        grant = self.trial.facts["grant"]
        for action, permission, unaffected in (("assignment", "assign", "integration"),
                                               ("integration", "integrate", "assignment")):
            with patch.dict(grant, permissions=[p for p in grant["permissions"] if p != permission]):
                delegated = self.proposal(autonomy="autonomous")["decisions"]
                held = delegated[action]
                self.assertFalse(held["eligible"])
                self.assertEqual(held["missing"], ["grant:" + permission])
                self.assertTrue(delegated[unaffected]["eligible"])
            self.assertTrue(self.proposal(autonomy="autonomous")["decisions"][action]["eligible"])
            self.approve(self.proposal(autonomy="supervised"), "strategy", "assignment", "integration")
            decision = self.trial.facts["decisions"][action]
            for key, value in (("subject", "other"), ("candidate", "next"), ("target", "other"), ("revision", 2)):
                with self.subTest(action=action, field=key), patch.dict(decision["scope"], {key: value}):
                    held = self.proposal(autonomy="supervised")["decisions"][action]
                    self.assertFalse(held["eligible"])
                    self.assertEqual(held["missing"], [action])
            self.assertTrue(self.proposal(autonomy="supervised")["decisions"][action]["eligible"])
        subset = {"autonomy": "guided", "permissions": ["assign"]}
        self.approve(self.proposal(**subset), "strategy", "integration")
        chosen = self.proposal(**subset)
        self.assertEqual(chosen["permissions"], ["assign"])
        self.assertTrue(chosen["decisions"]["assignment"]["eligible"])
        self.assertFalse(chosen["decisions"]["integration"]["eligible"])
        self.assertEqual(chosen["decisions"]["integration"]["missing"], ["grant:integrate"])

    def test_every_checkpoint_source_applies_to_fully_delegated_work(self):
        self.trial.config["limits"]["checkpoints"] = ["privacy"]
        self.trial.facts["program"] = {"limits": {"checkpoints": ["finance"]}}
        self.trial.facts["limits"]["checkpoints"] = ["owner"]
        result = self.proposal(autonomy="autonomous")
        self.record_checks(result)
        self.trial.facts["retry"] = {"accepted": True, "revision": result["revision"],
                                     "failure": "temporary", "attempts": 0}
        names = ("checkpoint:privacy", "checkpoint:finance", "checkpoint:owner")
        self.approve(result, *names)
        for name in names:
            with patch.dict(self.trial.facts["decisions"][name], fresh=False):
                decisions = self.proposal(autonomy="autonomous")["decisions"]
                for action, decision in decisions.items():
                    self.assertFalse(decision["eligible"], action)
                    self.assertEqual(decision["missing"], [name], action)
        self.assertTrue(all(item["eligible"] for item in self.proposal(autonomy="autonomous")["decisions"].values()))

    def test_retry_must_be_one_granted_exception_on_an_accepted_revision(self):
        accepted = self.proposal(autonomy="guided")
        self.trial.facts["retry"] = {"accepted": True, "revision": accepted["revision"],
                                     "failure": "temporary", "attempts": 0}
        self.approve(accepted, "strategy")
        guided = self.proposal(autonomy="guided")
        self.assertEqual(guided["decisions"]["retry"]["missing"], ["retry"])
        self.approve(guided, "retry")
        self.assertTrue(self.proposal(autonomy="guided")["decisions"]["retry"]["eligible"])
        changed = self.proposal(autonomy="autonomous")
        self.assertFalse(changed["decisions"]["retry"]["eligible"])
        self.trial.facts["retry"]["revision"] = changed["revision"]
        self.assertTrue(self.proposal(autonomy="autonomous")["decisions"]["retry"]["eligible"])
        for field, value in (("target", "target-b"), ("candidate", "candidate-b"), ("revision", 2)):
            with patch.dict(self.trial.facts["scope"], {field: value}), \
                    patch.dict(self.trial.facts["grant"]["scope"], {field: value}):
                stale = self.proposal(autonomy="autonomous")
                self.assertTrue(stale["decisions"]["assignment"]["eligible"])
                self.assertFalse(stale["decisions"]["retry"]["eligible"])
        for change in (dict(attempts=1), dict(failure="uncertain"), dict(failure="permanent"), dict(accepted=False)):
            with patch.dict(self.trial.facts["retry"], change):
                self.assertFalse(self.proposal(autonomy="autonomous")["decisions"]["retry"]["eligible"])
        grant = self.trial.facts["grant"]
        for denied in ("assign", "retry"):
            with patch.dict(grant, permissions=[p for p in grant["permissions"] if p != denied]):
                current = self.proposal(autonomy="autonomous")
                self.trial.facts["retry"]["revision"] = current["revision"]
                held = self.proposal(autonomy="autonomous")["decisions"]["retry"]
                self.assertFalse(held["eligible"])
                self.assertEqual(held["missing"], ["grant:" + denied])
        supervised = self.proposal(autonomy="supervised")
        self.trial.facts["retry"]["revision"] = supervised["revision"]
        self.approve(supervised, "strategy", "retry")
        held = self.proposal(autonomy="supervised")["decisions"]["retry"]
        self.assertFalse(held["eligible"])
        self.assertEqual(held["missing"], ["assignment"])
        self.approve(supervised, "assignment")
        self.assertTrue(self.proposal(autonomy="supervised")["decisions"]["retry"]["eligible"])
        self.trial.facts["limits"]["checkpoints"] = ["owner"]
        for mode in ("guided", "autonomous"):
            updated = self.proposal(autonomy=mode)
            self.trial.facts["retry"]["revision"] = updated["revision"]
            self.approve(updated, "strategy", "retry")
            held = self.proposal(autonomy=mode)["decisions"]["retry"]
            self.assertFalse(held["eligible"])
            self.assertEqual(held["missing"], ["checkpoint:owner"])

    def test_assurance_accumulates_obligations_without_treating_advice_as_approval(self):
        for assurance, additions in (("standard", []), ("thorough", ["independent"]),
                                     ("critical", ["independent", "adversarial"])):
            result = self.proposal(assurance=assurance)
            self.assertEqual([row["name"] for row in result["checks"]], ["tests", "smoke", *additions])
            self.assertEqual("human" in result["decisions"]["integration"]["missing"], assurance == "critical")
        request = {"autonomy": "guided", "assurance": "critical"}
        self.record_checks(self.proposal(**request))
        self.approve(self.proposal(**request), "strategy", "integration", "human")

        def integration():
            return self.proposal(**request)["decisions"]["integration"]

        def blocked(name):
            decision = integration()
            self.assertFalse(decision["eligible"])
            self.assertIn(name, decision["missing"])

        self.assertEqual(integration()["missing"], [])
        self.assertTrue(integration()["eligible"])
        for name, proof in list(self.trial.facts["evidence"].items()):
            self.trial.facts["evidence"].pop(name)
            blocked(name)
            self.trial.facts["evidence"][name] = proof
            for field in (("record",) if name in ("tests", "smoke") else ("record", "actor", "attestation")):
                current = proof.pop(field)
                blocked(name)
                proof[field] = current
            for change in (dict(record=""), dict(fresh=False), dict(result="advice"), dict(result="failed"),
                           dict(check="another"),
                           dict(scope=proof["scope"] | {"candidate": "candidate-b"}),
                           dict(scope=proof["scope"] | {"target": "target-b"})):
                with patch.dict(proof, change):
                    blocked(name)
        for name in ("independent", "adversarial"):
            proof = self.trial.facts["evidence"][name]
            for change in (dict(independent=False), dict(actor="implementer"), dict(actor="implementer "),
                           dict(actor=" implementer"),
                           dict(actor="implementer\t"), dict(actor="implementer\u00a0"), dict(actor="reviewer\u200b"),
                           dict(actor=""), dict(attestation=""), dict(role="command")):
                with patch.dict(proof, change):
                    blocked(name)
        for key, value in (("candidate", "candidate-b"), ("target", "target-b"), ("revision", 2)):
            with patch.dict(self.trial.facts["scope"], {key: value}):
                for missing in ("tests", "independent", "adversarial", "human"):
                    blocked(missing)
        for role in ("human", "reviewer", "adversarial"):
            with patch.dict(self.trial.facts, capacity=[c for c in self.trial.facts["capacity"] if c != role]):
                held = self.proposal(**request)
                self.assertEqual(held["status"], "held")
                blocked("capacity:" + role)
        human = self.trial.facts["decisions"].pop("human")
        blocked("human")
        self.assertEqual(integration()["missing"], ["human"])
        self.trial.facts["decisions"]["human"] = human
        for change in (dict(fresh=False), dict(actor="implementer"), dict(result="refused"),
                       dict(evidenceDigest="a" * 64), dict(revision="a" * 64)):
            with patch.dict(human, change):
                blocked("human")
        with patch.dict(self.trial.facts["evidence"]["tests"], record="new-proof"):
            blocked("human")
        self.assertTrue(integration()["eligible"])

    def test_decisions_expire_when_policy_assignment_or_operator_changes(self):
        result = self.proposal(autonomy="supervised")
        self.approve(result, "strategy", "assignment")
        self.assertTrue(self.proposal(autonomy="supervised")["decisions"]["assignment"]["eligible"])
        for target, change in ((self.trial.facts["scope"], {"revision": 2}), (self.trial.facts["grant"], {"operator": "other"}),
                               (self.trial.facts["grant"], {"fresh": False}), (self.trial.model, {"allowLower": True}),
                               (self.trial.facts["live"][0], {"pin": "sample-strong"})):
            with patch.dict(target, change):
                chosen = self.proposal(autonomy="supervised")
                self.assertFalse(chosen["decisions"]["assignment"]["eligible"])
                self.assertIn("assignment", chosen["decisions"]["assignment"]["missing"])
        self.assertFalse(self.proposal(autonomy="supervised", concurrency=1)["decisions"]["assignment"]["eligible"])

    def test_critical_requires_two_separate_attested_assessments(self):
        result = self.proposal(assurance="critical", autonomy="autonomous")
        self.record_checks(result)
        independent = self.trial.facts["evidence"]["independent"]
        adversarial = self.trial.facts["evidence"]["adversarial"]
        for key in ("actor", "attestation", "record"):
            for duplicate in (independent[key], " " + independent[key], independent[key] + " ",
                              "\t" + independent[key], independent[key] + "\u00a0"):
                with self.subTest(key=key, duplicate=duplicate), patch.dict(adversarial, {key: duplicate}):
                    trial = self.proposal(assurance="critical", autonomy="autonomous")
                    self.approve(trial, "human")
                    decision = self.proposal(assurance="critical", autonomy="autonomous")["decisions"]["integration"]
                    self.assertFalse(decision["eligible"])
                    self.assertEqual(decision["missing"], ["adversarial"])
        self.trial.facts["decisions"].pop("human")
        changed = self.proposal(assurance="critical", autonomy="autonomous")
        self.assertFalse(changed["decisions"]["integration"]["eligible"])
        self.assertEqual(changed["decisions"]["integration"]["missing"], ["human"])

    def test_a_repository_check_can_cover_the_same_independent_obligation_only_once(self):
        self.trial.config["limits"]["checks"].append("independent")
        result = self.proposal(assurance="thorough", autonomy="autonomous")
        self.assertEqual([row["name"] for row in result["checks"]].count("independent"), 1)
        self.record_checks(result)
        self.assertTrue(self.proposal(assurance="thorough", autonomy="autonomous")["decisions"]["integration"]["eligible"])
        evidence = self.trial.facts["evidence"]
        proof = evidence.pop("independent")
        for replacement in (None, proof | {"independent": False}, proof | {"result": "advice"}):
            if replacement is not None:
                evidence["independent"] = replacement
            decision = self.proposal(assurance="thorough", autonomy="autonomous")["decisions"]["integration"]
            self.assertFalse(decision["eligible"])
            self.assertEqual(decision["missing"], ["independent"])
        evidence["independent"] = proof
        self.assertTrue(self.proposal(assurance="thorough", autonomy="autonomous")["decisions"]["integration"]["eligible"])


@unittest.skipIf(os.name == "nt", "Requires an interactive terminal.")
class ApprovedReviewTests(unittest.TestCase):
    run_quietly = True

    def test_approved_advice_requires_the_current_owner_and_is_independent_of_review(self):
        from tests.test_run_delivery import StrategyDelivery, commit

        example = StrategyDelivery(self, intelligence="economy")
        facts = example.snapshot["subjects"]["FX-2"]
        facts["task"]["required"] = ["read"]
        facts["live"].append(dict(facts["live"][0], role="specialist", capabilities=["read"]))
        example.save()
        example.view = example.preview()
        example.accept()
        example.go("lead-init")
        example.consent("FX-2")
        example.go("lead-assign", "FX-2", "--lane", "lane-1", "--title", "Lane 1")
        lane = example.fx.lane("FX-2")
        (lane / "src/one.txt").write_text("one\n")
        commit(lane, "FX-2: one")
        live = facts["live"][-1].copy()
        live.pop("role")
        owner = dict(facts["live"][0], modelControl=False, inherited=dict(model="sample-small", effort="normal"))
        owner.pop("role")
        request = dict(delivery="FX-1", story="FX-2", obligation="consistency",
                       data=dict(caller="owner", event="design", question="Which invariant?", owner=owner, live=live))

        def send(value, *, ok=True, cwd=lane):
            return example.driver("dispatch_advice", value, ok=ok, cwd=cwd)

        send(request, ok=False)
        example.dispatch("FX-2")
        self.assertIn("Requested", example.terminal("controls.py", "advice", "--delivery", example.delivery,
                                                   "--subject", "FX-2"))
        send(request, cwd=example.root, ok=False)
        send(dict(request, data=dict(request["data"], caller="reviewer")), ok=False)
        other = dict(owner, inherited=dict(model="sample-strong", effort="maximum"))
        self.assertIn("owner", send(dict(request, data=dict(request["data"], owner=other)), ok=False))
        absent = dict(live, capabilities=[])
        self.assertIn("unavailable", send(dict(request, data=dict(request["data"], live=absent)), ok=False))
        plan = example.root / "docs/plan.md"
        original = plan.read_bytes()
        try:
            example.driver("dispatch_advice", request, cwd=lane, change=(plan, "different plan"), ok=False)
            self.assertEqual(plan.read_text(), "different plan")
        finally:
            plan.write_bytes(original)
        self.assertFalse(list(example.registration.parent.glob("consult-*.json")))
        self.assertEqual(len(example.received()), 1)
        example.consent("FX-3", waiting=True)
        waiting = example.dispatch("FX-3", waiting=True)
        self.assertIn("specialist needs a separate slot", send(request, ok=False))
        self.assertEqual(len(example.received()), 2)
        example.driver("release_idle", dict(delivery=example.delivery, operation=waiting["operation"]))
        reply = send(request)
        self.assertEqual(reply["status"], "received")
        self.assertEqual(send(request)["status"], "pending")
        _, _, call = example.received()
        self.assertTrue(call["readOnly"])
        self.assertEqual(call["arguments"], dict(model="sample-careful", effort="deep"))
        self.assertNotIn("lens", call)
        advice = dict(decision="Compare", evidence=["Trace"], checks=["Run"])
        outcome = send(dict(request, data=dict(caller="owner", event="return", attempt=reply["attempt"],
                                              response=dict(status="completed", **call["arguments"]), advice=advice)))
        self.assertEqual((outcome["status"], outcome["authority"]), ("advice", "owner"))
        self.assertIn("Advice received", example.terminal("controls.py", "show", "--delivery", example.delivery,
                                                         "--subject", "FX-2"))
        self.assertFalse(any(event.get("kind", "").startswith("review.") for event in map(
            json.loads, (example.record / "journal.jsonl").read_text().splitlines())))

    def test_current_review_uses_the_delivery_choice_and_resumes_only_its_confirmed_session(self):
        from tests.test_run_delivery import CONTEXT_TODO, SelectedRound, StrategyDelivery, commit, sh

        for host, intelligence, model, effort in (("codex", "quality", "sample-strong", "maximum"),
                                                  ("claude-code", "economy", "sample-careful", "deep")):
            with self.subTest(host=host):
                example = StrategyDelivery(self, host, intelligence=intelligence, autonomy="guided")
                example.accept()
                example.go("lead-init")
                fx = example.fx
                example.dispatch("FX-2")
                self.assertEqual(example.received()[0]["arguments"]["model"],
                                 "sample-small" if intelligence == "economy" else "sample-strong")
                if host == "codex":
                    other = fx.lane("FX-3")
                    (other / "src/one.txt").write_text("one\n")
                    commit(other, "FX-2: wrong checkout")
                    crossed = other / ".orchestration/review/FX-2"
                    crossed.mkdir(parents=True)
                    (crossed / "context.md").write_text("- correct file, wrong owner\n")
                    code, out = fx.flow("review-prepare", "FX-2", "--round", "1", cwd=other)
                    self.assertEqual(code, 2, out)
                    self.assertIn("owning story checkout", out)
                    self.assertFalse((crossed / "round-1.meta.json").exists())
                wt = fx.lane("FX-2")
                folder = wt / ".orchestration/review/FX-2"
                (wt / "src/one.txt").write_text("one\n")
                commit(wt, "FX-2: one")
                prepare = ["review-prepare", "FX-2", "--round", "1"]
                fx.flow(*prepare, cwd=wt)
                context = folder / "context.md"
                context.write_text(context.read_text().replace(next(line for line in context.read_text().splitlines()
                                                                    if line.startswith(CONTEXT_TODO)), "- evidence"))
                rc, out = fx.flow(*prepare, cwd=wt)
                self.assertEqual(rc, 0, out)
                self.assertIn("dispatch_review", out)
                review = SelectedRound(fx, folder)
                self.assertNotIn(model, json.dumps(review.data))
                lens = review.data["lenses"][0]
                live = example.snapshot["subjects"]["FX-2"]["live"][1].copy()
                live.pop("role")
                params = dict(meta=str(review.meta), preparation=review.marker["preparation"], lens=lens, live=live)
                review.run("dispatch", lens, data=live, error="trusted host driver")
                example.driver("dispatch_review", dict(params, live=dict(live, available=[])), ok=False)
                source = wt / "src/one.txt"
                brief = folder / "brief-r1-outcome-correctness.md"
                for path in (source, brief):
                    original = path.read_bytes()
                    path.write_bytes(original + b"changed\n")
                    example.driver("dispatch_review", params, ok=False)
                    path.write_bytes(original)
                self.assertEqual(len(example.received()), 1)
                if host == "codex":
                    state, = example.registration.parent.glob("review-*.json")
                    ledger, = (example.files / "approved").glob("*.json")
                    before = (state.read_bytes(), ledger.read_bytes())
                    with example.substitute_clone("FX-2"):
                        self.assertIn("repository", example.driver("dispatch_review", params, ok=False))
                    plan = example.root / "docs/plan.md"
                    snapshot = state.parent / (json.loads(before[0])["work"] + ".json")
                    for path, contents in ((plan, "different plan"), (snapshot, "{}")):
                        saved = path.read_bytes()
                        try:
                            example.driver("dispatch_review", params, change=(path, contents), ok=False)
                            self.assertEqual(path.read_text(), contents)
                        finally:
                            path.write_bytes(saved)
                    self.assertEqual(len(example.received()), 1)
                    self.assertEqual((state.read_bytes(), ledger.read_bytes()), before)
                    for change in ("tracked", "branch", "rendered", "symlink", "occupied"):
                        with self.subTest(after_selection=change):
                            example.driver("dispatch_review", params, reply=change, ok=False)
                            self.assertEqual(len(example.received()), 1)
                            self.assertEqual((state.read_bytes(), ledger.read_bytes()), before)
                            if change == "tracked":
                                sh("git", "restore", "src/one.txt", cwd=wt)
                            elif change == "branch":
                                sh("git", "switch", "-q", "feature/FX-2", cwd=wt)
                            elif change == "occupied":
                                evidence, = folder.glob("result-*.json")
                                self.assertEqual(evidence.read_bytes(), b"preserve this evidence")
                    # An interrupted write leaves one non-dispatchable attempt, with no host reservation.
                    example.driver("dispatch_review", params, reply="no-reservation", ok=False)
                    staged = json.loads(state.read_bytes())["active"][lens]
                    self.assertEqual(staged["status"], "pending")
                    self.assertEqual(ledger.read_bytes(), before[1])
                    absent = ledger.rename(ledger.with_suffix(".absent"))
                    try:
                        self.assertIn("writer is unavailable", example.driver("dispatch_review", params, ok=False))
                        self.assertFalse(ledger.exists())
                    finally:
                        absent.rename(ledger)
                    occupied = folder / f"result-{staged['attempt']}.json"
                    occupied.write_bytes(b"existing evidence")
                    example.driver("dispatch_review", params, ok=False)
                    self.assertEqual(occupied.read_bytes(), b"existing evidence")
                    self.assertEqual(json.loads(state.read_bytes())["active"][lens], staged)
                    self.assertEqual(ledger.read_bytes(), before[1])
                    self.assertEqual(len(example.received()), 1)
                    occupied.unlink()
                    for denied, mode in ((params, "no-reservation"), (dict(params, live=dict(live, available=[])), "")):
                        example.driver("dispatch_review", denied, reply=mode, ok=False)
                        self.assertEqual(json.loads(state.read_bytes())["active"][lens], staged)
                        self.assertEqual(ledger.read_bytes(), before[1])
                    self.assertEqual(len(example.received()), 1)
                first = example.driver("dispatch_review", params, reply="transport")
                if host == "codex":
                    self.assertEqual(first["attempt"], staged["attempt"])
                received = example.received()[-1]
                self.assertEqual((received["action"], received["host"], received["arguments"]),
                                 ("start", host, dict(model=model, effort=effort)))
                self.assertIn(received["result"], received["prompt"])
                self.assertEqual(first["status"], "received")
                Path(received["result"]).write_text(review.result(lens))
                self.assertEqual(review.finish(lens, received, model=model, effort=effort), "qualified")
                rc, out = fx.flow(*prepare, "--restart", cwd=wt)
                self.assertEqual(rc, 0, out)
                restarted = SelectedRound(fx, folder)
                example.driver("dispatch_review", params, ok=False)
                params.update(preparation=restarted.marker["preparation"])
                example.driver("dispatch_review", params, ok=False)
                params.update(resume=True)
                sh("git", "commit", "--allow-empty", "-m", "FX-2: moved", cwd=wt)
                example.driver("dispatch_review", params, ok=False)
                self.assertEqual(len(example.received()), 2)
                rc, out = fx.flow(*prepare, "--restart", cwd=wt)
                self.assertEqual(rc, 0, out)
                restarted = SelectedRound(fx, folder)
                params.update(preparation=restarted.marker["preparation"])
                # Transport alone cannot authorize continuation, even with a qualified review result.
                example.driver("dispatch_review", params, ok=False)
                self.assertEqual(len(example.received()), 2)
                params["live"] = dict(live, inherited=received["arguments"])
                example.driver("dispatch_review", params)
                second = example.received()[-1]
                self.assertEqual((second["action"], second["arguments"], second["session"], second["work"]),
                                 ("message", {}, first["session"], received["work"]))
                self.assertNotEqual(second["attempt"], received["attempt"])
                restarted.finish(lens, received, model=model, effort=effort, error="stale")
                if host == "codex":
                    uncertain = dict(params, lens=restarted.data["lenses"][1], live=live, resume=False)
                    self.assertIn("unconfirmed", example.driver("dispatch_review", uncertain, lose=True, ok=False))
                    calls = example.received()
                    self.assertEqual(len(calls), 4)
                    self.assertIn("unconfirmed", example.driver("dispatch_review", uncertain, ok=False))
                    self.assertEqual(example.received(), calls)
                    operation = calls[-1]["operation"]
                    self.assertEqual(json.loads(ledger.read_bytes())["operations"][operation]["status"], "pending")

    def test_two_available_reviewer_slots_stay_together_and_an_invalid_first_result_can_be_replaced(self):
        from tests.test_run_delivery import SelectedRound, StrategyDelivery, commit

        example = StrategyDelivery(self, autonomy="guided")
        self.assertEqual(example.view["concurrencyLimit"], 4)
        example.accept()
        example.go("lead-init")
        fx = example.fx
        prepared = []
        for key, name in (("FX-2", "one"), ("FX-3", "two")):
            example.dispatch(key)
            wt = fx.lane(key)
            (wt / f"src/{name}.txt").write_text("review\n")
            commit(wt, f"{key}: candidate")
            folder = wt / ".orchestration/review" / key
            folder.mkdir(parents=True)
            (folder / "context.md").write_text("- exercise both reviewers\n")
            code, out = fx.flow("review-prepare", key, "--round", "1", cwd=wt)
            self.assertEqual(code, 0, out)
            review = SelectedRound(fx, folder)
            live = example.snapshot["subjects"][key]["live"][1].copy()
            live.pop("role")
            prepared.append((review, dict(meta=str(review.meta), preparation=review.marker["preparation"],
                                          lens=review.data["lenses"][0], live=live)))
        (first, request), (_, competing) = prepared
        first_lens, second_lens = first.data["lenses"]
        attempt = example.driver("dispatch_review", request)
        self.assertIn("slots", example.driver("dispatch_review", competing, ok=False))
        other = example.driver("dispatch_review", dict(request, lens=second_lens))
        self.assertEqual([row.get("lens") for row in example.received()], [None, None, first_lens, second_lens])
        retry = dict(request, replace=attempt["attempt"], resume=True)
        example.driver("dispatch_review", retry, ok=False)
        self.assertEqual(len(example.received()), 4)
        completed = dict(status="completed", **example.received()[2]["arguments"])
        result = first.run("qualify", first_lens, "--attempt", attempt["attempt"], "--invalid-result", data=completed)
        self.assertEqual(result["status"], "invalid")
        example.driver("dispatch_review", retry, reply="no-reservation", ok=False)
        self.assertEqual(len(example.received()), 4)
        replacement = example.driver("dispatch_review", retry)
        self.assertNotEqual(attempt["attempt"], replacement["attempt"])
        self.assertNotEqual(attempt["result"], replacement["result"])
        call = example.received()[-1]
        self.assertEqual((call["action"], call["session"], call["arguments"]), ("message", attempt["session"], {}))
        Path(attempt["result"]).write_text(first.result(first_lens))
        first.finish(first_lens, attempt, error="stale", **example.received()[2]["arguments"])
        Path(replacement["result"]).write_text(first.result(first_lens))
        self.assertEqual(first.finish(first_lens, replacement, **example.received()[2]["arguments"]), "qualified")

        other_pair = example.received()[3]["arguments"]
        Path(other["result"]).write_text("incomplete")
        result = first.run("qualify", second_lens, "--attempt", other["attempt"], "--invalid-result",
                           data=dict(status="completed", **other_pair))
        self.assertEqual(result["status"], "invalid")
        lane = example.root / "lanes/FX-2"
        code, out = fx.flow("review-prepare", "FX-2", "--round", "1", "--restart", cwd=lane)
        self.assertEqual(code, 0, out)
        restarted = SelectedRound(fx, first.meta.parent)
        request.update(preparation=restarted.marker["preparation"], resume=True)
        corrected = example.driver("dispatch_review", dict(request, lens=second_lens))
        self.assertNotEqual(corrected["result"], other["result"])
        self.assertEqual(example.received()[-1]["session"], other["session"])
        self.assertEqual(example.received()[-1]["action"], "message")
        restarted.finish(second_lens, other, error="stale", **other_pair)
        Path(corrected["result"]).write_text(restarted.result(second_lens))
        self.assertEqual(restarted.finish(second_lens, corrected, **other_pair), "qualified")
        for lens, previous, pair, field in ((first_lens, None, example.received()[2]["arguments"], "model"),
                                           (second_lens, corrected["attempt"], other_pair, "effort")):
            with self.subTest(conflicting=field):
                pending = example.driver("dispatch_review", dict(request, lens=lens, replace=previous))
                conflict = dict(status="completed", **pair)
                conflict[field] = "different"
                result = restarted.run("qualify", lens, "--attempt", pending["attempt"], "--invalid-result",
                                       data=conflict)
                self.assertEqual(result["status"], "conflict")
                calls = example.received()
                refused = example.driver("dispatch_review", dict(request, lens=lens, replace=pending["attempt"]), ok=False)
                self.assertIn("reconcile the final model and effort", refused)
                self.assertNotIn("writer is unavailable", refused)
                self.assertEqual(example.received(), calls)
        code, out = fx.flow("review-prepare", "FX-2", "--round", "1", "--restart", cwd=lane)
        self.assertEqual(code, 2, out)
        self.assertIn("reconcile", out)


class ReviewAcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.ctx = context()
        self.lenses = tuple(FIXTURE["requestedLenses"])
        self.value = envelope(self.lenses, self.ctx)

    def reject(self, value, code, *, ctx=None, lenses=None, attestations=()):
        with self.assertRaises(ReviewAcquisitionError) as raised:
            obtain_review(value, self.lenses if lenses is None else lenses,
                          self.ctx if ctx is None else ctx, attestations=attestations)
        self.assertEqual(raised.exception.code, code)

    def test_manual_review_and_explorer_final_response_transcript(self):
        import subprocess
        import tempfile
        from tests.quiet_git import quieten

        kernel = ROOT / "skills/compound-delivery-kernel"
        script = kernel / "scripts/model_policy.py"
        for name in ("execute-work", "diagnose-work", "orchestrate-work", "plan-work",
                     "compound-learning", "obtain-review"):
            text = " ".join((ROOT / f"skills/{name}/SKILL.md").read_text().split())
            self.assertIn("pinned explorer decision and qualify the final host response", text)
        manual = " ".join((ROOT / "skills/obtain-review/SKILL.md").read_text().split())
        self.assertIn("The actual dispatcher retains the original assessment floor, binds the final host response "
                      "to the exact attempt and result digest, and admits only qualified bytes. "
                      "A save or direct write alone never suffices.", manual)
        guide = " ".join((kernel / "references/model-policy.md").read_text().split())
        self.assertIn("Only `qualified` admits this attempt to acquisition.", guide)
        self.assertIn("A conflict or required but missing confirmation holds the output.", guide)
        self.assertIn("original helper-free path", manual)
        policy = dict(version=1, mode="select", requireConfirmed=True, hosts={"codex": [
            dict(model="one", effort="native", portable="high", capabilities=["read"],
                 surfaces=["subagent"], **{"class": "frontier"})]})
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

        def invoke(*args, data=None):
            return json.loads(subprocess.check_output([sys.executable, "-B", script, *args], cwd=root,
                                                      input=json.dumps(data), text=True))

        git("init", "-q")
        quieten(root)
        (root / ".agents").mkdir()
        (root / ".agents/model-policy.json").write_text(json.dumps(policy))
        git("add", ".agents/model-policy.json")
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "policy")
        store = root / ".git/model-selection"
        store.mkdir()
        (store / "source.json").write_text(json.dumps(dict(commit=git("rev-parse", "HEAD"))))
        pinned = invoke("pin", "assessment")
        live = dict(host="codex", surface="subagent", fresh=True, capabilities=["read"], modelControl=True,
                    effortControl=True, available=[dict(model="one", effort="native")])
        for role in ("reviewer", "adversarial", "explorer"):
            decision = invoke("resume", "assessment", pinned["policyDigest"], data=dict(live, role=role))
            self.assertEqual(decision["arguments"], live["available"][0])
            accepted = []
            for status, facts, expected in (("interrupted", {}, "interrupted"), ("refused", {}, "refused"),
                                            ("completed", {}, "unconfirmed"),
                                            ("completed", {"model": "wrong"}, "conflict"),
                                            ("completed", {"effort": "wrong"}, "conflict"),
                                            ("completed", live["available"][0], "qualified")):
                staged = copy.deepcopy(self.value)
                staged["entries"][0]["result"]["evidence"] = ["attempt-" + expected]
                result = invoke("qualify", data=dict(decision=decision, response=dict(status=status, **facts)))
                self.assertEqual(result["status"], expected)
                if result["status"] == "qualified":
                    accepted.append(staged)
            self.assertEqual(len(accepted), 1)
            if role != "explorer":
                acquired = obtain_review(accepted[0], self.lenses, self.ctx)
                self.assertEqual(acquired.results[0].evidence, ("attempt-qualified",))
                self.assertEqual(tuple(item.lens for item in acquired.results), self.lenses)
                self.assertTrue(all(item["independence"] == {"status": "unverified"}
                                    for item in acquired.envelope["entries"]))

    def test_lenses_reject_before_realization_inputs_exist(self):
        for lenses in ([], (), "correctness", None, [""], [" "], [1], [None], [{}],
                       ["a", " a "], ["has space"], ["a\nb"], ["a/../../b"]):
            with self.subTest(lenses=lenses), self.assertRaises(ReviewAcquisitionError) as raised:
                prepare_review(lenses, self.ctx, {})
            self.assertEqual(raised.exception.code, "invalid-lenses")

    def test_prepared_inputs_are_bounded_ordered_and_copied(self):
        lens_contexts = {"security": ["security-scope"], "testing": ["test-scope"]}
        before = copy.deepcopy((self.ctx, lens_contexts))
        prepared = prepare_review([" security ", "testing"], self.ctx, lens_contexts)
        self.assertEqual([item["lens"] for item in prepared], ["security", "testing"])
        self.assertEqual(prepared[0]["contextRefs"], ["security-scope"])
        self.assertEqual(prepared[0]["expectedResultShape"], "review-lens-result/1")
        self.assertEqual(set(prepared[0]), set(BINDINGS) | {"lens", "contextRefs", "expectedResultShape"})
        prepared[0]["candidateRef"]["opaque"] = "cannot-mutate-input"
        self.assertEqual((self.ctx, lens_contexts), before)
        for contexts in ({}, {"testing": []}, {"testing": [" "], "security": []},
                         {"testing": [], "security": [], "extra": []},
                         {"testing": {"instructions": "write"}, "security": []}):
            with self.assertRaises(ReviewAcquisitionError) as raised:
                prepare_review(["testing", "security"], self.ctx, contexts)
            self.assertEqual(raised.exception.code, "invalid-lens-context")
        with self.assertRaises(ReviewAcquisitionError):
            prepare_review(["testing"], self.ctx, {"testing": []}, expected_result_shape="arbitrary-payload")

    def test_all_projection_states_and_complete_retained_evidence(self):
        cases = FIXTURE["projection"]
        lenses = tuple(f"lens-{number}" for number in range(len(cases)))
        value = envelope(lenses, self.ctx)
        value["entries"] = [entry(lens, self.ctx, case["state"], case.get("outcome", "aligned"))
                            for lens, case in zip(lenses, cases)]
        acquired = obtain_review(value, lenses, self.ctx)
        self.assertEqual([item["state"] for item in acquired.envelope["entries"]],
                         [case["state"] for case in cases])
        self.assertEqual([item.lens for item in acquired.results], list(lenses[:-1]))
        self.assertEqual([item.outcome for item in acquired.results],
                         ["aligned", "changes-requested", "failed", "failed"])
        self.assertEqual([item.failure for item in acquired.results[-2:]],
                         ["review-acquisition-failed", "review-acquisition-indeterminate"])
        reduced = review_work(ReviewRequest(lenses, (acquired.results,), 2))
        self.assertIn("required review lens missing: lens-4 in round 1", reduced.blockers)
        self.assertEqual(reduced.status, "blocked")

    def test_normalization_default_independence_and_no_aliasing(self):
        self.value["entries"][0]["result"]["evidence"] = [" proof ", "proof"]
        before = copy.deepcopy((self.value, self.ctx))
        acquired = obtain_review(self.value, self.lenses, self.ctx)
        self.assertEqual(acquired.results[0].evidence, ("proof",))
        self.assertTrue(all(item["independence"] == {"status": "unverified"}
                            for item in acquired.envelope["entries"]))
        acquired.envelope["candidateRef"]["opaque"] = "changed-copy"
        self.assertEqual((self.value, self.ctx), before)
        self.assertEqual(acquired.results[0].outcome, "aligned")
        self.assertFalse(hasattr(acquired, "status"))

    def test_envelope_entries_preserve_exact_caller_order(self):
        for key in ("requestedLenses", "entries"):
            value = copy.deepcopy(self.value)
            value[key].reverse()
            self.reject(value, "invalid-envelope")
        value = copy.deepcopy(self.value)
        value["entries"][1] = copy.deepcopy(value["entries"][0])
        self.reject(value, "invalid-envelope")

    def test_all_binding_components_reject_at_envelope_and_lens_boundary(self):
        replacements = {"release": {**self.ctx["release"], "releaseId": "other-release"},
                        "graphSha256": "c" * 64,
                        "subjectRef": {**self.ctx["subjectRef"], "opaque": "other-subject"},
                        "candidateRef": {**self.ctx["candidateRef"], "opaque": "candidate-B"}, "round": 2}
        for key, replacement in replacements.items():
            for nested in (False, True):
                with self.subTest(key=key, nested=nested):
                    value = copy.deepcopy(self.value)
                    (value["entries"][0] if nested else value)[key] = replacement
                    self.reject(value, "binding-mismatch")
        for key in self.ctx["release"]:
            value = copy.deepcopy(self.value)
            value["release"][key] = "c" * 64 if key.endswith("Sha256") else "other"
            self.reject(value, "binding-mismatch")

    def test_context_is_separate_and_malformed_context_fails_closed(self):
        for key, replacement in (("round", True), ("round", 0), ("round", "1"),
                                 ("candidateRef", None), ("graphSha256", "c" * 64),
                                 ("subjectRef", {"schemaVersion": "workflow-subject-ref/2", "opaque": "x"})):
            ctx = {**self.ctx, key: replacement}
            self.reject(self.value, "invalid-context", ctx=ctx)
        for ctx in (None, [], {}, "claimed-context"):
            with self.assertRaises(ReviewAcquisitionError):
                obtain_review(self.value, self.lenses, ctx)
        self.reject({**self.value, "trustedContext": self.ctx}, "invalid-envelope")

    def test_closed_malformed_result_states_and_authority_claims_reject(self):
        for field in ("status", "aligned", "converged", "mutation", "remediation", "permission",
                      "checkpoint", "hostTranscript", "attestations"):
            self.reject({**self.value, field: True}, "invalid-envelope")
        for bad in (None, [], "result", {}):
            self.reject(bad, "invalid-envelope")
        for state in ("aligned", "converged", "succeeded", [], None):
            value = copy.deepcopy(self.value)
            value["entries"][0]["state"] = state
            self.reject(value, "invalid-entry")
        for result in ({"outcome": "aligned", "findings": [], "evidence": []},
                       {"outcome": "aligned", "findings": ["dissent"], "evidence": ["proof"]},
                       {"outcome": "changes-requested", "findings": [], "evidence": ["proof"]},
                       {"outcome": "aligned", "findings": [], "evidence": ["proof"], "arbitrary": {}},
                       {"outcome": [], "findings": [], "evidence": ["proof"]},
                       {"outcome": "failed", "findings": [], "evidence": ["proof"]}):
            value = copy.deepcopy(self.value)
            value["entries"][0]["result"] = result
            self.reject(value, "invalid-result")
        value = copy.deepcopy(self.value)
        value["entries"][0]["state"] = "missing"
        self.reject(value, "invalid-entry")

    def test_attestation_binds_exact_result_and_distinct_realization(self):
        proof = attested(self.value)
        acquired = obtain_review(self.value, self.lenses, self.ctx, attestations=(proof,))
        self.assertEqual(acquired.envelope["entries"][0]["independence"]["status"], "attested")
        self.reject(self.value, "invalid-independence")
        for key, value in (("resultSha256", "c" * 64), ("lens", "testing"), ("round", 2),
                           ("distinctRealization", False), ("realizationRef", "wrong"),
                           ("attestationRef", "wrong"), ("candidateRef", context("B")["candidateRef"])):
            with self.subTest(key=key):
                bad = {**proof, key: value}
                self.reject(self.value, "invalid-attestation", attestations=(bad,))
        changed = copy.deepcopy(self.value)
        changed["entries"][0]["result"]["evidence"] = ["substituted-evidence"]
        self.reject(changed, "invalid-attestation", attestations=(proof,))
        second = attested(self.value, 1)
        self.reject(self.value, "invalid-attestation", attestations=(proof, second))
        second = attested(self.value, 1, "another-distinct-realization")
        obtain_review(self.value, self.lenses, self.ctx, attestations=(proof, second))

    def test_unsupported_self_claims_and_nonobtained_attestation_reject(self):
        for independence in ("independent", {"status": "independent"}, {"status": "attested"},
                             {"status": "unverified", "persona": "security expert"}):
            value = copy.deepcopy(self.value)
            value["entries"][0]["independence"] = independence
            self.reject(value, "invalid-independence")
        proof = attested(self.value)
        self.value["entries"][0]["state"] = "failed"
        del self.value["entries"][0]["result"]
        self.reject(self.value, "invalid-independence", attestations=(proof,))

    def test_attestation_checks_every_binding_and_normalized_result_field(self):
        self.value["entries"][0]["result"] = {
            "outcome": "changes-requested", "findings": ["repair"], "evidence": ["proof"]}
        proof = attested(self.value)
        self.value["entries"][0]["result"]["findings"] = [" repair ", "repair"]
        self.value["entries"][0]["result"]["evidence"] = [" proof ", "proof"]
        acquired = obtain_review(self.value, self.lenses, self.ctx, attestations=(proof,))
        self.assertEqual(acquired.results[0].findings, ("repair",))
        for key in ("release", "graphSha256", "subjectRef", "candidateRef", "round"):
            bad = copy.deepcopy(proof)
            if key == "release":
                bad[key]["archiveSha256"] = "c" * 64
            elif key.endswith("Ref"):
                bad[key]["opaque"] = "different"
            elif key == "round":
                bad[key] = 2
            else:
                bad[key] = "c" * 64
            self.reject(self.value, "invalid-attestation", attestations=(bad,))
        for replacement in ({"outcome": "aligned", "findings": [], "evidence": ["proof"]},
                            {"outcome": "changes-requested", "findings": ["different"], "evidence": ["proof"]}):
            value = copy.deepcopy(self.value)
            value["entries"][0]["result"] = replacement
            self.reject(value, "invalid-attestation", attestations=(proof,))

    def test_lone_surrogate_review_text_rejects_with_and_without_attestation(self):
        for field in ("findings", "evidence"):
            for encoded in ('"\\ud800"', '"\\udfff"'):
                for with_attestation in (False, True):
                    with self.subTest(field=field, encoded=encoded, attested=with_attestation):
                        value = copy.deepcopy(self.value)
                        value["entries"][0]["result"] = {
                            "outcome": "changes-requested", "findings": ["repair"], "evidence": ["proof"]}
                        proofs = (attested(value),) if with_attestation else ()
                        value["entries"][0]["result"][field] = [json.loads(encoded)]
                        before = copy.deepcopy(value)
                        self.reject(value, "invalid-result", attestations=proofs)
                        self.assertEqual(value, before)

    def test_utf8_review_text_retains_exact_valid_attestation(self):
        text = json.loads('"caf\\u00e9 \\ud83d\\udd0d"')
        self.value["entries"][0]["result"] = {
            "outcome": "changes-requested", "findings": [text], "evidence": [text]}
        proof = attested(self.value)
        acquired = obtain_review(self.value, self.lenses, self.ctx, attestations=(proof,))
        self.assertEqual(acquired.results[0].findings, (text,))
        self.assertEqual(acquired.results[0].evidence, (text,))
        self.assertEqual(acquired.envelope["entries"][0]["independence"]["status"], "attested")

    def test_nested_malformed_values_have_stable_rejection_without_payload_echo(self):
        for path in (("round",), ("entries", 0, "round")):
            value = copy.deepcopy(self.value)
            target = value
            for component in path[:-1]:
                target = target[component]
            target[path[-1]] = True  # Python equality must not treat this as round 1.
            self.reject(value, "binding-mismatch")
        for field in ("permission", "status", "arbitraryPayload"):
            value = copy.deepcopy(self.value)
            value["entries"][0][field] = {"secret": "must-not-echo"}
            with self.assertRaises(ReviewAcquisitionError) as raised:
                obtain_review(value, self.lenses, self.ctx)
            self.assertEqual(str(raised.exception), "invalid-entry")
        proof = attested(self.value)
        for field in ("schemaVersion", "resultSha256", "lens", "realizationRef", "attestationRef"):
            self.reject(self.value, "invalid-attestation", attestations=({**proof, field: []},))

    def test_sequential_realization_and_acquisition_never_call_reducer(self):
        prepared = prepare_review(self.lenses, self.ctx, {lens: [f"scope-{lens}"] for lens in self.lenses})
        value = envelope(self.lenses, self.ctx)
        value["entries"] = []
        for request in prepared:
            value["entries"].append(entry(request["lens"], {key: request[key] for key in BINDINGS}))
        before = copy.deepcopy(value)
        with patch("agent_skills.workflows.review_work", side_effect=AssertionError("acquisition reduced")):
            acquired = obtain_review(value, self.lenses, self.ctx)
        self.assertEqual(value, before)
        self.assertEqual([result.lens for result in acquired.results], list(self.lenses))

    def test_independent_consumer_rejects_stale_a_and_accepts_complete_fresh_b(self):
        ctx = {**self.ctx, "completedStages": {
            "implement": {"status": "succeeded", "outputKind": "delivery-candidate", "evidenceRef": "A"}}}
        fake = FakeConsumer(ROOT, ctx)
        fake.set_review_context(self.lenses, self.ctx["round"])
        candidate_a = envelope(self.lenses, self.ctx, FIXTURE["candidateA"]["dispositions"])
        obtained_a = obtain_review(candidate_a, self.lenses, self.ctx)
        self.assertEqual(fake.review_round(candidate_a), FIXTURE["candidateA"]["expectedReduction"])
        self.assertEqual(review_work(ReviewRequest(self.lenses, (obtained_a.results,), 3)).status, "unresolved")
        next_context = context("candidate-B", 2)
        fake.set_context({**ctx, **next_context})
        fake.set_review_context(self.lenses, 2)
        for stale in (candidate_a, {**candidate_a, **next_context}):
            self.reject(stale, "binding-mismatch", ctx=next_context)
            with self.assertRaises(ValueError):
                fake.review_round(stale)
        candidate_b = envelope(self.lenses, next_context, FIXTURE["candidateB"]["dispositions"])
        acquired_b = obtain_review(candidate_b, self.lenses, next_context)
        with patch("agent_skills.workflows.review_work", side_effect=AssertionError("consumer used reducer")), \
             patch("agent_skills.review_orchestration.obtain_review", side_effect=AssertionError("consumer used validator")):
            self.assertEqual(fake.review_round(candidate_b), FIXTURE["candidateB"]["expectedReduction"])
        self.assertEqual(review_work(ReviewRequest(self.lenses, (obtained_a.results, acquired_b.results), 3)).status, "aligned")
        self.assertEqual(fake.checkpoint, "checkpoint-one")
        self.assertEqual(fake.context["candidateRef"], next_context["candidateRef"])
        self.assertEqual(fake.review_history[0]["candidateRef"], self.ctx["candidateRef"])

    def test_late_finding_marks_are_carried_and_malformed_marks_reject(self):
        ctx = context("candidate-B", 2)
        value = envelope(self.lenses, ctx, ["changes-requested", "aligned", "aligned"])
        value["entries"][0]["result"]["findings"] = ["Correct the boundary check.",
                                                     "Restore the dropped assertion."]
        value["entries"][0]["result"]["lateFindings"] = [" Restore the dropped assertion. ",
                                                         "Restore the dropped assertion."]
        acquired = obtain_review(value, self.lenses, ctx)
        self.assertEqual(acquired.results[0].findings,
                         ("Correct the boundary check.", "Restore the dropped assertion."))
        self.assertEqual(acquired.results[0].late_findings, ("Restore the dropped assertion.",))
        self.assertEqual(acquired.envelope["entries"][0]["result"]["lateFindings"],
                         ["Restore the dropped assertion."])
        self.assertNotIn("lateFindings", acquired.envelope["entries"][1]["result"])
        self.assertEqual(acquired.results[1].late_findings, ())
        fake = FakeConsumer(ROOT, {**self.ctx, **ctx, "completedStages": {
            "implement": {"status": "succeeded", "outputKind": "delivery-candidate",
                          "evidenceRef": "A"}}})
        fake.set_review_context(self.lenses, 2)
        unmarked = envelope(self.lenses, ctx, ["changes-requested", "aligned", "aligned"])
        self.assertEqual(fake.review_round(value), fake.review_round(unmarked))
        self.assertEqual(fake.review_history[0]["entries"][0]["result"]["lateFindings"],
                         value["entries"][0]["result"]["lateFindings"])
        for mark in ("Correct the boundary check.", ["Unfiled finding."], [""], [None], {}, None):
            bad = copy.deepcopy(value)
            bad["entries"][0]["result"]["lateFindings"] = mark
            with self.subTest(mark=mark), self.assertRaises(ReviewAcquisitionError) as raised:
                obtain_review(bad, self.lenses, ctx)
            self.assertEqual(raised.exception.code, "invalid-result")
        first = envelope(self.lenses, self.ctx, ["changes-requested", "aligned", "aligned"])
        first["entries"][0]["result"]["lateFindings"] = ["Correct the boundary check."]
        self.reject(first, "invalid-result")

    def test_late_findings_do_not_change_the_reduced_outcome(self):
        first = obtain_review(envelope(self.lenses, self.ctx), self.lenses, self.ctx).results
        ctx = context("candidate-B", 2)
        marked = envelope(self.lenses, ctx, ["changes-requested", "aligned", "aligned"])
        marked["entries"][0]["result"]["lateFindings"] = ["Correct the boundary check."]
        unmarked = envelope(self.lenses, ctx, ["changes-requested", "aligned", "aligned"])
        outcomes = [review_work(ReviewRequest(self.lenses, (first, obtain_review(
            value, self.lenses, ctx).results), 3)) for value in (marked, unmarked)]
        self.assertEqual(outcomes[0].status, outcomes[1].status)
        self.assertEqual([item.findings for item in outcomes[0].dissent],
                         [item.findings for item in outcomes[1].dissent])
        self.assertEqual(outcomes[1].late_findings, ())
        self.assertEqual([(item.lens, item.round_number, item.finding)
                          for item in outcomes[0].late_findings],
                         [("correctness", 2, "Correct the boundary check.")])


if __name__ == "__main__":
    unittest.main()
