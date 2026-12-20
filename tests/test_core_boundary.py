from __future__ import annotations

import ast
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from agent_skills.catalog import resolve_profile
from agent_skills.validate import LEAKAGE_PATTERNS, Finding, validate_corpus
from tests.corpus_copy import SharedCorpus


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


class CoreBoundaryTests(unittest.TestCase):
    def test_execution_handoff_keeps_every_kernel_phase_observable(self) -> None:
        text = (ROOT / "skills/execute-work/SKILL.md").read_text(encoding="utf-8")
        normalized = " ".join(text.split())

        for required in (
            "selected execution posture",
            "review outcome",
            "who or what produced it",
            "compounding outcome",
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
            r"Slack|MCP|gh|pull requests?|merge requests?|PRs?)\b",
            re.IGNORECASE,
        )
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
