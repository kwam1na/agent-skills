from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_skills.catalog import resolve_profile
from agent_skills.validate import LEAKAGE_PATTERNS, Finding, validate_corpus
from tests.corpus_copy import SharedCorpus
from tests.test_workflow_observation import StrategyFixture


ROOT = Path(__file__).resolve().parents[1]
CORE_RUNTIME_PATHS = (
    "agent_skills/capabilities.py",
    "agent_skills/fake_tracker.py",
    "agent_skills/router.py",
    "agent_skills/workflows.py",
    "agent_skills/workflow_graph.py",
    "agent_skills/diagnosis.py",
    "agent_skills/review_orchestration.py",
)
CORE_SKILL_PATHS = (
    "skills/compound-delivery-kernel/SKILL.md",
    "skills/compound-delivery-kernel/references/model-policy.md",
    "skills/compound-delivery-kernel/scripts/delivery_strategy.py",
    "skills/compound-delivery-kernel/scripts/model_comparison.py",
    "skills/compound-delivery-kernel/scripts/model_observation.py",
    "skills/compound-delivery-kernel/scripts/model_policy.py",
    "skills/compound-learning/SKILL.md",
    "skills/deliver-work/SKILL.md",
    "skills/deliver-work/references/capability-contract.md",
    "skills/diagnose-work/SKILL.md",
    "skills/execute-work/SKILL.md",
    "skills/execute-work/references/run-observation-contract.md",
    "skills/execute-work/scripts/report_observation.py",
    "skills/obtain-review/SKILL.md",
    "skills/obtain-review/references/round-brief-template.md",
    "skills/orchestrate-work/SKILL.md",
    "skills/orchestrate-work/references/orchestration-guide.md",
    "skills/orchestrate-work/references/schemas.json",
    "skills/orchestrate-work/scripts/delivery_state.py",
    "skills/orchestrate-work/scripts/merge_queue.py",
    "skills/orchestrate-work/scripts/render_state.py",
    "skills/plan-work/SKILL.md",
    "skills/plan-work/references/plan-template.md",
    "skills/review-work/SKILL.md",
)
# The same rule the corpus validator applies, so the two never drift apart.
FORBIDDEN = dict(LEAKAGE_PATTERNS)["provider-boundary"]
# Field names a messaging provider uses. The neutral messaging contract speaks only of a
# conversation, a post, a reply and a sender, so no core output holds any of them.
MESSAGING_PROVIDER_SHAPES = ("channel_id", "thread_ts", "guild", "webhook")


def core_outputs(root: Path) -> list[str]:
    """Every output the provenance lock lists for a member of the core profile."""
    profiles = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in (root / "profiles").glob("*.json")}
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    provenance_ids = {skill["id"]: skill["provenanceId"] for skill in catalog["skills"]}
    lock = json.loads((root / "provenance.lock.json").read_text(encoding="utf-8"))
    outputs = {entry["id"]: entry["outputs"] for entry in lock["entries"]}
    return [output["path"] for member in sorted(resolve_profile("core", profiles))
            for output in outputs[provenance_ids[member]]]


def messaging_shapes_in_core(root: Path) -> list[tuple[str, str]]:
    """Each (core output, provider shape) where the output holds that shape, in any case."""
    found = []
    for relative in core_outputs(root):
        text = (root / relative).read_text(encoding="utf-8").lower()
        found.extend((relative, shape) for shape in MESSAGING_PROVIDER_SHAPES if shape in text)
    return found


class StrategyBoundaryTests(StrategyFixture, unittest.TestCase):
    def test_registration_is_the_only_source_of_repository_policy(self):
        from tests.lifecycle_support import initialize_repository, run_git
        from tests.quiet_git import quieten
        with tempfile.TemporaryDirectory() as tmp:
            root = initialize_repository(Path(tmp))
            quieten(root)
            folder = root / ".agents"
            folder.mkdir(exist_ok=True)
            (folder / "model-policy.json").write_text(json.dumps(self.model))
            path = folder / "delivery-strategy.json"
            self.config["defaults"] = {"preset": "careful"}
            path.write_text(json.dumps(self.config))
            run_git(root, "add", "-f", str(path), str(folder / "model-policy.json"))
            run_git(root, "commit", "-qm", "Configuration under review")
            commit = run_git(root, "rev-parse", "HEAD")
            source = root / ".git/model-selection/source.json"
            self.write_facts(root, self.facts)
            with contextlib.chdir(root):
                before = self.strategy.propose(self.request)
                self.assertIsNone(before["source"]["commit"])
                self.assertEqual(before["mode"], "off")
                self.assertEqual(before["execution"], "inherited")
                self.assertEqual(before["source"]["strategyDigest"], hashlib.sha256(b'{"version":1}').hexdigest())
                self.assertEqual(before["choices"], {
                    "intelligence": {"value": "balanced", "source": "inherited"},
                    "autonomy": {"value": "supervised", "source": "inherited"},
                    "assurance": {"value": "standard", "source": "inherited"},
                })
                self.assertEqual([item["name"] for item in before["checks"]], ["smoke"])
                self.assertNotIn("model", before["roles"][0])
                self.assertFalse(source.exists())
                fake = self.strategy.propose(self.request | {"commit": commit, "grant": self.facts["grant"]})
                self.assertEqual(fake["status"], "held")
                self.assertFalse(source.exists())
                source.parent.mkdir(mode=0o700)
                source.write_text(json.dumps({"commit": commit}))
                trusted = self.strategy.propose(self.request)
                self.assertEqual(trusted["source"]["commit"], commit)
                for key, document in (("modelDigest", self.model), ("strategyDigest", self.config)):
                    canonical = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
                    self.assertEqual(trusted["source"][key], hashlib.sha256(canonical).hexdigest())
                    self.assertNotEqual(trusted["source"][key], before["source"][key])
                self.assertEqual(trusted["choices"]["intelligence"],
                                 {"value": "quality", "source": "repository", "preset": "careful"})
                self.assertEqual(trusted["choices"]["assurance"]["value"], "critical")
                self.assertEqual([item["name"] for item in trusted["checks"]],
                                 ["tests", "smoke", "independent", "adversarial"])
                self.assertEqual(trusted["roles"][0]["model"], "sample-strong")
                path.write_text('{"version":1,"defaults":{"preset":"untrusted"}}')
                run_git(root, "commit", "-qam", "Candidate edits have no authority")
                other = run_git(root, "rev-parse", "HEAD")
                self.assertEqual(self.strategy.propose(self.request), trusted)
                run_git(root, "replace", commit, other)
                self.assertEqual(self.strategy.propose(self.request), trusted)
                run_git(root, "replace", "-d", commit)
                for registration, reason in (({"commit": other}, "preset"), ({"commit": "bad"}, "commit"),
                                             ({"commit": "a" * 40}, "commit"), ({"commit": commit, "extra": 1}, "source")):
                    source.write_text(json.dumps(registration))
                    refused = self.strategy.propose(self.request)
                    self.assertEqual(refused["status"], "held")
                    self.assertIn(reason, str(refused["issues"]))
                    self.assertEqual(refused["roles"], [])
                source.unlink()
                source.symlink_to(path)
                self.assertEqual(self.strategy.propose(self.request)["status"], "held")

    def test_private_facts_cannot_be_supplied_or_redirected_by_the_candidate(self):
        import os
        from tests.lifecycle_support import initialize_repository
        from tests.quiet_git import quieten
        with tempfile.TemporaryDirectory() as tmp:
            root = initialize_repository(Path(tmp))
            quieten(root)
            candidate = root / "facts.json"
            candidate.write_text(json.dumps(self.facts))
            candidate.chmod(0o600)
            with contextlib.chdir(root):
                for key in ("policy", "strategy", "facts", "grant", "scope", "program", "evidence", "decisions"):
                    with self.subTest(key=key):
                        refused = self.strategy.propose(self.request | {key: self.facts})
                        self.assertEqual(refused["status"], "held")
                        self.assertFalse(refused["permissions"])
                path = self.write_facts(root, self.facts)
                self.assertEqual(self.strategy.propose(self.request)["permissions"],
                                 ["assign", "delegate", "integrate", "retry"])
                if os.name != "nt":
                    for entry, exposed, private in ((path, 0o644, 0o600), (path.parent, 0o755, 0o700)):
                        entry.chmod(exposed)
                        rejected = self.strategy.propose(self.request)
                        self.assertEqual(rejected["status"], "held")
                        self.assertEqual(rejected["permissions"], [])
                        entry.chmod(private)
                path.unlink()
                path.symlink_to(candidate)
                self.assertEqual(self.strategy.propose(self.request)["status"], "held")
                path.unlink()
                path.parent.rmdir()
                path.parent.touch(mode=0o600)
                wrong_kind = self.strategy.propose(self.request)
                self.assertEqual(wrong_kind["status"], "held")
                self.assertIn("facts: use an owner-private directory", str(wrong_kind["issues"]))
                path.parent.unlink()
                path.parent.symlink_to(root, target_is_directory=True)
                self.assertEqual(self.strategy.propose(self.request)["status"], "held")

    def test_rehearsal_rejects_mismatched_outcome_and_undeclared_authority_fields(self):
        for change in ({"outcome": "Different"}, {"scope": self.facts["scope"] | {"delivery": "different"}},
                       {"confirmation": {"model": 1}}, {"program": {"grant": "other"}},
                       {"live": []}, {"live": [*self.facts["live"], *self.facts["live"]]},
                       {"grant": self.facts["grant"] | {"permissions": ["deploy"]}},
                       {"grant": self.facts["grant"] | {"fresh": 1}}, {"decisions": {"strategy": {"override": True}}},
                       {"evidence": {"tests": {"selfReported": True}}}):
            with patch.dict(self.facts, change), self.subTest(change=change):
                result = self.proposal(autonomy="autonomous")
                self.assertEqual(result["status"], "held")
                self.assertFalse(any(d["eligible"] for d in result["decisions"].values()))

    def test_preferences_never_expand_repository_or_host_ceilings(self):
        before = self.proposal()
        self.assertEqual(before["concurrency"]["value"], 4)
        for choices in ({"concurrency": 5}, {"concurrency": True}, {"concurrency": 0},
                        {"preset": "unknown"}, {"assurance": "skip"}, {"role": "executor"},
                        {"permissions": ["sign-in"]}, {"intelligence": "unbounded"}, {"autonomy": "auto"}):
            with self.subTest(choices=choices):
                held = self.proposal(**choices)
                self.assertEqual(held["status"], "held")
                self.assertTrue(held["issues"])
                self.assertFalse(held["decisions"]["assignment"]["eligible"])
        lower = self.proposal(concurrency=2)
        self.assertEqual(lower["status"], "eligible")
        self.assertEqual(lower["concurrency"]["value"], 2)
        self.assertEqual(lower["concurrency"]["source"], "delivery")
        self.assertEqual(before["checks"], lower["checks"])
        self.assertEqual(before["source"], lower["source"])
        self.assertEqual(before["roles"], lower["roles"])
        self.assertEqual(lower["authority"]["grant"], ["assign", "integrate", "retry", "delegate"])
        self.facts["limits"].update(permissions=["assign"], concurrency=2)
        self.assertEqual(self.proposal()["permissions"], ["assign"])
        self.assertEqual(self.proposal()["authority"]["host"], ["assign"])
        self.assertEqual(self.proposal(permissions=["integrate"])["status"], "held")
        self.assertEqual(self.proposal(concurrency=3)["status"], "held")
        self.facts["grant"]["concurrency"] = 1
        self.assertEqual(self.proposal(concurrency=2)["status"], "held")
        self.assertEqual(self.proposal()["concurrency"]["value"], 1)
        self.facts["grant"]["fresh"] = False
        self.assertEqual(self.proposal()["permissions"], [])
        self.assertEqual(self.proposal()["authority"]["grant"], [])

    def test_policy_posture_and_delivery_override_have_distinct_sources(self):
        self.config.pop("defaults")
        self.model["posture"] = "quality"
        policy = self.proposal()
        self.assertEqual(policy["choices"]["intelligence"], {"value": "quality", "source": "model-policy"})
        self.assertEqual(policy["roles"][0]["model"], "sample-strong")
        explicit = self.proposal(preset="careful", intelligence="economy")
        self.assertEqual(explicit["choices"]["intelligence"], {"value": "economy", "source": "delivery"})
        self.assertEqual(explicit["roles"][0]["model"], "sample-small")
        self.assertEqual(explicit["choices"]["assurance"],
                         {"value": "critical", "source": "delivery", "preset": "careful"})
        self.assertEqual([item["name"] for item in explicit["checks"]],
                         ["tests", "smoke", "independent", "adversarial"])
        self.assertIn("human", explicit["decisions"]["integration"]["approvals"])

    def test_precedence_preserves_provenance_and_intersects_restrictions(self):
        baseline = self.proposal()
        self.assertEqual(baseline["choices"]["assurance"]["source"], "repository")
        self.facts["program"] = {"defaults": {"preset": "careful", "concurrency": 3},
                                 "limits": {"checks": ["coverage"], "floor": "advanced",
                                            "permissions": ["assign", "integrate"]}}
        program = self.proposal()
        self.assertEqual(program["choices"]["assurance"]["value"], "critical")
        self.assertEqual(program["choices"]["assurance"]["source"], "program")
        self.assertEqual(program["choices"]["assurance"]["preset"], "careful")
        self.assertEqual(program["concurrency"]["value"], 3)
        delivery = self.proposal(intelligence="economy", concurrency=2)
        self.assertEqual(delivery["choices"]["intelligence"]["source"], "delivery")
        self.assertEqual(delivery["choices"]["autonomy"], program["choices"]["autonomy"])
        self.assertEqual(delivery["checks"], program["checks"])
        self.assertEqual(delivery["roles"][0]["class"], "advanced")
        self.assertEqual(delivery["permissions"], ["assign", "integrate"])
        self.assertEqual(self.proposal(permissions=["retry"], preset="routine")["status"], "held")
        self.assertIn("coverage", [item["name"] for item in self.proposal(preset="routine")["checks"]])
        self.config["limits"]["assurance"] = "thorough"
        self.assertEqual(self.proposal(preset="routine")["status"], "held")

    def test_repository_settings_ignore_preferences_but_keep_program_restrictions(self):
        self.facts["program"] = {"defaults": {"preset": "careful"}, "limits": {
            "floor": "advanced", "concurrency": 2, "checks": ["coverage"]}}
        self.assertEqual(self.proposal()["choices"]["intelligence"]["value"], "quality")
        self.request["useRepositorySettings"] = True
        default = self.proposal()
        self.assertEqual(default["status"], "eligible")
        self.assertEqual(default["choices"]["intelligence"]["value"], "balanced")
        self.assertEqual(default["choices"]["intelligence"]["source"], "repository")
        self.assertEqual(default["roles"][0]["floor"], "advanced")
        self.assertEqual(default["concurrency"]["value"], 2)
        self.assertIn("coverage", [c["name"] for c in default["checks"]])
        self.assertEqual(self.proposal(autonomy="autonomous")["status"], "held")
        self.facts["program"]["defaults"]["preset"] = "unknown"
        self.assertEqual(self.proposal()["status"], "held")

    def test_explicit_limits_and_authority_hold_in_each_layer(self):
        for source in (self.config["limits"], self.facts["limits"], self.facts["grant"]):
            with patch.dict(source, permissions=["assign"], concurrency=1):
                for choices in ({"concurrency": 2}, {"permissions": ["integrate"]}):
                    result = self.proposal(**choices)
                    self.assertEqual(result["status"], "held")
                    self.assertEqual(result["concurrency"]["value"], 1)
                    self.assertEqual(result["permissions"], [] if "permissions" in choices else ["assign"])
                    self.assertFalse(any(row["eligible"] for row in result["decisions"].values()))
        self.assertEqual(self.proposal(permissions=[])["permissions"], [])
        self.facts.pop("grant")
        self.assertFalse(any(row["eligible"] for row in self.proposal()["decisions"].values()))
        self.assertEqual(self.proposal()["permissions"], [])

    def test_the_strongest_floor_and_mandatory_checks_survive_every_preset(self):
        self.facts["task"]["risks"] = ["financial", "disputed-invariant", "cross-system"]
        self.facts["program"] = {"limits": {"assurance": "thorough", "checks": ["tests", "additional"]}}
        self.facts["limits"]["assurance"] = "critical"
        for strategy in ("routine", "careful"):
            result = self.proposal(preset=strategy, intelligence="economy")
            self.assertEqual(result["roles"][0]["floor"], "frontier")
            self.assertEqual(result["choices"]["assurance"]["value"], "critical")
            self.assertEqual([item["name"] for item in result["checks"]],
                             ["tests", "additional", "smoke", "independent", "adversarial"])
            self.assertEqual(result["checks"][0]["sources"], ["repository", "program"])
        self.config.pop("defaults")
        self.assertEqual(self.proposal()["status"], "eligible")
        self.assertEqual(self.proposal()["choices"]["assurance"]["source"], "host")

    def test_trusted_bounds_apply_even_to_unused_presets(self):
        presets = self.config["presets"]
        presets.update({f"unused-{i}": {"intelligence": "balanced"} for i in range(30)})
        self.config["limits"]["concurrency"] = 1024
        self.assertEqual(len(presets), 32)
        accepted = self.proposal()
        self.assertEqual(accepted["status"], "eligible")
        self.assertEqual(accepted["concurrency"]["limits"]["repository"], 1024)
        with patch.dict(self.config["limits"], concurrency=1025):
            held = self.proposal()
            self.assertEqual(held["status"], "held")
            self.assertIn("repository.limits.concurrency: choose a concurrency limit from 1 to 1024", held["issues"])
        with patch.dict(presets, excess={"autonomy": "guided"}):
            held = self.proposal()
            self.assertEqual(held["status"], "held")
            self.assertIn("presets: define at most 32 combinations", held["issues"])
        presets.pop("unused-0")
        for key, value, expected in (("Bad Name", {"autonomy": "guided"}, "use a short lowercase identifier"),
                                     ("too-long-" + "a" * 55, {"autonomy": "guided"}, "use a short lowercase identifier"),
                                     ("empty", {}, "specify at least one preference")):
            with patch.dict(presets, {key: value}), self.subTest(key=key):
                held = self.proposal()
                self.assertEqual(held["status"], "held")
                self.assertIn("preset: " + expected, held["issues"])

    def test_invalid_trusted_defaults_and_ambiguous_requests_are_never_eligible(self):
        for bad in ({"version": True}, {"version": 2}, {"private-unexpected": True},
                    {"presets": {"a": {"intelligence": "unknown"}}},
                    {"presets": {"unused": {"permissions": ["assign"]}}},
                    {"limits": {"concurrency": -1}}, {"limits": {"floor": "unlimited"}}):
            with patch.dict(self.config, bad), self.subTest(bad=bad):
                held = self.proposal()
                self.assertEqual(held["status"], "held")
                self.assertTrue(held["issues"])
                self.assertNotIn("private-unexpected", str(held))
                self.assertEqual(held["roles"], [])
        self.request["ambiguous"] = True
        draft = self.proposal(autonomy="autonomous")
        self.assertEqual(draft["status"], "draft")
        self.assertFalse(any(row["eligible"] for row in draft["decisions"].values()))


class CoreBoundaryTests(unittest.TestCase):
    def test_execution_handoff_keeps_every_kernel_phase_observable(self) -> None:
        text = (ROOT / "skills/execute-work/SKILL.md").read_text(encoding="utf-8")
        normalized = " ".join(text.split())

        for required in (
            "selected execution posture",
            "review outcome",
            "who or what produced it",
            "compounding outcome",
            "and the docs response and its reason or what carries it",
            "A missing docs response does not.",
            "leaves the delivery `partial`",
            "incidental sensor mechanics",
            "without weakening that behavior",
            "accidental formatting or extraction constraint",
        ):
            with self.subTest(required=required):
                self.assertIn(required, normalized)

    def test_core_has_no_provider_or_transport_vocabulary(self) -> None:
        for relative in (*CORE_RUNTIME_PATHS, *CORE_SKILL_PATHS):
            with self.subTest(path=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertIsNone(FORBIDDEN.search(text))

    def test_core_python_imports_only_standard_library_and_core_modules(self) -> None:
        allowed_roots = {"__future__", "copy", "dataclasses", "enum", "hashlib", "json", "pathlib", "re", "typing", "unicodedata"}
        for relative in CORE_RUNTIME_PATHS:
            with self.subTest(path=relative):
                tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.level:
                        self.assertEqual(node.level, 1)
                        self.assertIn(node.module, {"workflow_graph", "workflows"})
                imported = {
                    node.module.split(".")[0]
                    for node in ast.walk(tree)
                    if isinstance(node, ast.ImportFrom) and node.module and not node.level
                }
                imported.update(
                    alias.name.split(".")[0]
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Import)
                    for alias in node.names
                )
                self.assertLessEqual(imported, allowed_roots | {"agent_skills"})

    def test_portable_workflows_have_no_repository_provider_dependencies(self) -> None:
        forbidden = re.compile(
            r"\b(?:Athena|Compound Engineering|delivery harness|Linear|MCP)\b",
            re.IGNORECASE,
        )
        for relative in (
            "agent_skills/workflows.py",
            "agent_skills/workflow_graph.py",
            "agent_skills/diagnosis.py",
            "agent_skills/review_orchestration.py",
            "skills/compound-learning/SKILL.md",
            "skills/diagnose-work/SKILL.md",
            "skills/execute-work/SKILL.md",
            "skills/obtain-review/SKILL.md",
            "skills/orchestrate-work/SKILL.md",
            "skills/plan-work/SKILL.md",
            "skills/review-work/SKILL.md",
            "tests/scenarios/core/compound.json",
            "tests/scenarios/core/execute.json",
            "tests/scenarios/core/diagnose.json",
            "tests/scenarios/core/obtain-review.json",
            "tests/scenarios/core/plan.json",
            "tests/scenarios/core/review.json",
        ):
            with self.subTest(path=relative):
                self.assertIsNone(
                    forbidden.search((ROOT / relative).read_text(encoding="utf-8"))
                )


    def test_orchestration_text_names_no_host_forge_tracker_or_plan_unit(self) -> None:
        # Names in any case or spelling; identifiers exactly as they are written.
        names = re.compile(
            r"\b(?:Athena|Linear|Jira|GitHub|GitLab|Gitea|Bitbucket|Claude|Codex|Cursor|"
            r"Slack|MCP|gh|pull\s+requests?|merge\s+requests?|PRs?)\b",
            re.IGNORECASE,
        )
        # A two-word name split by a hard wrap is still the name.
        self.assertIsNotNone(names.search("merges the pull\nrequest through the forge"))
        self.assertIsNotNone(names.search("the merge\nrequest"))
        identifiers = re.compile(r"\b(?:V26-\d+|U\d+|A\d+|C\d+)\b")
        for relative in (
            "skills/orchestrate-work/SKILL.md",
            "skills/orchestrate-work/references/orchestration-guide.md",
        ):
            text = (ROOT / relative).read_text(encoding="utf-8")
            with self.subTest(path=relative):
                self.assertIsNone(names.search(text))
                self.assertIsNone(identifiers.search(text))

class ProviderBoundaryRuleTests(unittest.TestCase):
    """The provider rule allows exactly three forms of http, and nothing else."""

    def test_the_three_allowed_forms_pass(self) -> None:
        for text in ("import http.server", "class Server(http.server.ThreadingHTTPServer):",
                     'protocol_version = "HTTP/1.1"', "open http://127.0.0.1:8080/ in a browser",
                     "http://localhost", "http://localhost:3000/events?x=1", "http://[::1]:9/"):
            with self.subTest(text=text):
                self.assertIsNone(FORBIDDEN.search(text))

    def test_everything_else_still_matches(self) -> None:
        for text in ("http://example.com", "http://localhost.example.com/", "http://127.0.0.1.example/",
                     "http://10.0.0.1:80/", "an http request", "http/2", "HTTP/1.0",
                     "https://localhost", "https://127.0.0.1:8080/", "https://example.com",
                     "http://localhost@evil.com/", "http://127.0.0.1@example.com", "http://localhost:80@evil.com",
                     "http://[::1]@evil.com", "http://localhost#@evil.com",
                     "import http.client", "from http import cookies", "http.cookies",
                     "linear", "mcp", "sdk", "oauth", "credentials", "credential"):
            with self.subTest(text=text):
                self.assertIsNotNone(FORBIDDEN.search(text))

    def test_the_knowledge_library_providers_names_match_as_whole_words(self) -> None:
        for text in ("hive", "Hive", "hive-mined", "Hive-Mined search", "qmd", "QMD query"):
            with self.subTest(text=text):
                self.assertIsNotNone(FORBIDDEN.search(text))
        for text in ("archive", "archived", "beehives", "qmdx"):
            with self.subTest(text=text):
                self.assertIsNone(FORBIDDEN.search(text))

    def test_the_messaging_providers_match_as_whole_words(self) -> None:
        for text in ("Post the question to Discord.", "discord", "a Slack channel", "SLACK",
                     "slack-bot", "the discord.py library"):
            with self.subTest(text=text):
                self.assertIsNotNone(FORBIDDEN.search(text))
        # The state tool's start-up allowance and an ordinary English word are not provider names.
        for text in ("slackened", "START_SLACK_SECONDS", "slacks", "discordant", "discordance"):
            with self.subTest(text=text):
                self.assertIsNone(FORBIDDEN.search(text))


class MessagingProviderBoundaryTests(unittest.TestCase):
    """A messaging provider's name or field in a core output is a finding naming that output."""

    PLANTED = "skills/deliver-work/SKILL.md"

    @classmethod
    def setUpClass(cls) -> None:
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.corpus = SharedCorpus(Path(holder.name) / "corpus")

    def setUp(self) -> None:
        self.root = self.corpus.restored()
        self.addCleanup(self.corpus.restored)

    def plant(self, line: str) -> None:
        """Add one line to a core skill and refresh its digest, so the planted line is the only finding left."""
        path = self.root / self.PLANTED
        path.write_text(path.read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8")
        lock_path = self.root / "provenance.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        for entry in lock["entries"]:
            for output in entry["outputs"]:
                if output["path"] == self.PLANTED:
                    output["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        lock_path.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def test_a_planted_messaging_provider_is_core_leakage_naming_the_file(self) -> None:
        for line in ("Post the question to Discord.", "Post the question to Slack."):
            with self.subTest(line=line):
                self.root = self.corpus.restored()
                self.plant(line)
                self.assertEqual(
                    validate_corpus(self.root).findings,
                    (Finding("core.leakage", self.PLANTED, "forbidden provider-boundary literal"),),
                )

    def test_words_that_only_contain_a_provider_name_scan_clean(self) -> None:
        self.plant("The schedule slackened, as START_SLACK_SECONDS allows.")
        self.assertEqual(validate_corpus(self.root).findings, ())

    def test_no_core_output_holds_a_messaging_provider_shape(self) -> None:
        self.assertTrue(core_outputs(self.root))
        self.assertEqual(messaging_shapes_in_core(self.root), [])
        self.assertEqual(validate_corpus(self.root).findings, ())

    def test_a_planted_provider_shape_is_found_in_the_file_it_was_planted_in(self) -> None:
        # Proves the absence pin red: the corpus still validates, so only the pin can catch it.
        self.plant("Read the channel_id from the answer.")
        self.assertEqual(validate_corpus(self.root).findings, ())
        self.assertEqual(messaging_shapes_in_core(self.root), [(self.PLANTED, "channel_id")])


class MessagingContractDocumentTests(unittest.TestCase):
    def test_the_contract_section_names_reply_to(self) -> None:
        text = (ROOT / "skills/run-delivery/references/config.md").read_text(encoding="utf-8")
        start = text.index("## The messaging adapter contract (`messaging-adapter/1`)")
        end = text.find("\n#", start + 1)
        self.assertIn("`replyTo`", text[start:end if end != -1 else None])


if __name__ == "__main__":
    unittest.main()
