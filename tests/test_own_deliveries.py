"""This repository delivers through the generation it has installed: a fresh clone is set up, and the corpus is unmoved."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ".agent-skills/current/skills/run-delivery/scripts/run_delivery.py"


# Every test module, by its module name: the lead selects checks by these ids. A story that adds a module adds its
# entry here and in the binding in the same diff, and both its hand-off and its acceptance can name it from its head.
CATALOGUE_MODULES = (
    "added_tests", "adoption", "bootstrap_qualification", "catalog", "check_failures", "collab_colead", "collab_colead_runtime", "collab_partitions", "collab_scopes", "compare_test_assertions", "compound_learning_corpus", "core_boundary", "corpus_copy",
    "cut_release", "declared_mechanics_corpus", "delivery_key_collision", "delivery_posture_vectors", "delivery_provider",
    "delivery_provider_rails_contract", "delivery_views", "delivery_views_adopter", "delivery_views_history",
    "delivery_views_hosted", "delivery_views_hosted_projection", "delivery_views_page", "delivery_views_plan", "delivery_views_plan_fixtures", "delivery_views_render",
    "delivery_views_review_projection", "delivery_views_snapshots", "diagnosis", "documented_install_surface",
    "fault_injection", "fixture_repositories", "forge_adapters", "forge_budget", "handoff_listing", "historical_qualifications", "hive_knowledge_adapter", "hooks", "host_exposure", "jira_profile", "journal_kinds", "journal_shape", "knowledge_library", "lane_changes", "lane_rows",
    "lane_ruling_corpus", "lead_assign_owns", "lead_plan_changes", "lead_add_lane", "lead_wait", "lifecycle", "linear_profile", "linear_qualification", "live_address_corpus", "machine",
    "measure_test_writes",
    "merge_check", "merge_occurrence", "merge_queue", "messaging_adapters", "messaging_contract", "narrator", "needs_kinds_docs",
    "no_current_set_names", "orchestration_adopter", "orchestration_render",
    "orchestration_state", "own_deliveries", "ownership_lock_race", "product_descriptors", "product_launcher", "product_release",
    "plan_sync",
    "planning_record",
    "program_hub_docs",
    "program_state",
    "program_view",
    "collab_join",
    "collab_messaging",
    "collab_two_machines",
    "profile_inventory", "provenance", "provider_qualification", "qualification", "readme", "receipt", "region_claims", "region_grants", "registry",
    "release_archive", "release_channel", "release_entry_budget", "release_integration", "review_and_compounding",
    "review_base_reopening", "review_bound_corpus", "review_grace", "review_orchestration", "round_brief_template_corpus",
    "router", "run_delivery", "run_delivery_compounding", "run_delivery_finish", "run_delivery_hooks", "run_delivery_hosted", "run_delivery_peers", "run_delivery_plan_preview", "run_delivery_plan_review",
    "run_delivery_format", "run_delivery_gaps", "run_delivery_lens_request", "run_delivery_pr_review",
    "run_delivery_messaging", "run_delivery_mutants",
    "run_delivery_pr_review_gates", "run_delivery_questions", "run_delivery_review_wait", "run_delivery_supervisor", "run_delivery_tracker", "run_delivery_tool_commits", "run_event_acceptance",
    "run_event_emission_corpus",
    "run_tests", "runless_reviews", "shared_outputs", "suite_budget", "test_dependency_guard", "test_environment", "tracker_contract", "update_provenance",
    "validate", "siblings", "waits", "waits_review", "workflow_graph_contract", "workflow_observation", "workflows",
)
# The binding lists them in canonical order, which the integration recipe relies on to insert a check.
CATALOGUE_IDS = tuple(sorted("tests.test_" + name for name in CATALOGUE_MODULES))
# Test modules left out of the catalogue on purpose, each as (module name, why): none today.
UNCATALOGUED_MODULES: tuple[tuple[str, str], ...] = ()
# A change to any test module brings the guard below, so a module added without its entry fails in the queue.
TEST_MODULE_READER = {"paths": ["tests/test_*.py"], "checks": ["tests.test_own_deliveries"]}
SERVICE_IDS = ('hosted.install', 'hosted.typecheck', 'hosted.build', 'hosted.test',
               'hosted.browser-install', 'hosted.browser', 'hosted.conformance', 'hosted.node-test', 'hosted.conformance-node')
GUARDS = ["tests.test_linear_qualification", "tests.test_registry"]
SKILL_PROSE_READERS = ["tests.test_declared_mechanics_corpus", "tests.test_lane_ruling_corpus",
                       "tests.test_live_address_corpus", "tests.test_review_bound_corpus", "tests.test_round_brief_template_corpus",
                       "tests.test_run_event_emission_corpus"]
# Modules that run as scripts, holding no unittest case.
SCRIPT_MODULES = ("tests.test_registry",)
# The first check of every readers entry, in no order: an entry added to the binding is declared here.
READERS = ("hosted.browser", "hosted.conformance-node", "hosted.install", "hosted.test", "hosted.typecheck",
           "tests.test_compound_learning_corpus", "tests.test_core_boundary",
           "tests.test_declared_mechanics_corpus", "tests.test_delivery_views_adopter", "tests.test_journal_shape",
           "tests.test_needs_kinds_docs", "tests.test_own_deliveries", "tests.test_own_deliveries",
           "tests.test_run_delivery_tool_commits")
# What single hosted checks read outside the service's own folders, by check. Each check was run in a repository holding
# only these files and the paths that bring every hosted check, and passed.
_STATE = "skills/orchestrate-work/"
_VIEWS = "skills/delivery-views/scripts/"
_PAGE = "tests/delivery_views_page/"
_CUT_READS = (f"{_VIEWS}program_state.py", f"{_VIEWS}public_projection.py", f"{_VIEWS}review_projection.py",
              f"{_STATE}references/journal-kinds.json", f"{_STATE}references/wait-words.json",
              f"{_STATE}scripts/delivery_state.py", f"{_STATE}scripts/journal_words.py", f"{_STATE}scripts/narrator.py",
              f"{_STATE}scripts/render_state.py")
HOSTED_READS = {
    "hosted.typecheck": (f"{_PAGE}machine-hosted.json", f"{_PAGE}program-fixtures.mjs"),
    "hosted.test": (*_CUT_READS, f"{_PAGE}machine-hosted.json",
                    "tests/fixtures/delivery-views/line-map/colead/document.json",
                    "tests/fixtures/delivery-views/line-map/colead/plan.json",
                    "tests/fixtures/delivery-views/line-map/plan-shared/document.json",
                    "tests/fixtures/delivery-views/line-map/plan-shared/plan.json"),
    "hosted.browser": (f"{_VIEWS}program.py", *_CUT_READS, f"{_STATE}scripts/machine.py", f"{_PAGE}machine-block.json",
                       f"{_PAGE}page_tools.py", f"{_PAGE}program-fixtures.mjs", f"{_PAGE}render-tools.mjs"),
    "hosted.conformance-node": ("agent_skills/__init__.py", "agent_skills/catalog.py", "agent_skills/errors.py",
                                "agent_skills/hooks.py", "agent_skills/release.py", "agent_skills/validate.py",
                                "scripts/cut-release.py"),
}
# The catalogue checks that list the files they need, and so run with only those in a delivery with an integration step.
LISTED_CHECKS = ("tests.test_merge_queue", "tests.test_run_delivery", "tests.test_run_delivery_supervisor")
# The other checks that usually take over 100 seconds, which docs/own-deliveries.md says why have no list.
SLOW_UNLISTED = ("hosted.browser", "tests.test_collab_two_machines", "tests.test_delivery_views_page",
                 "tests.test_host_exposure", "tests.test_qualification", "tests.test_run_delivery_pr_review",
                 "tests.test_run_delivery_pr_review_gates", "tests.test_run_delivery_tracker")
# Files that moved the base under a finished run of tests.test_run_delivery, by whether that run could have stood.
MOVES_IT_NEVER_READ = (".agents/deliveries/V26-4285.json", "tests/test_workflow_observation.py")
MOVES_IT_READS = ("scripts/run-tests.py", "tests/test_run_delivery.py")
QUEUE = ".agent-skills/current/skills/orchestrate-work/scripts/merge_queue.py"
STATE_TOOL = ".agent-skills/current/skills/orchestrate-work/scripts/delivery_state.py"
PUBLISHER = ".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py"


def _git(cwd: Path, *args: str) -> str:
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0"]
    return subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _generation_module(name: str, path: str):
    """A script of the installed generation, imported as its own commands run it, without writing bytecode into it."""
    import importlib.util
    previous, folder = sys.dont_write_bytecode, str((ROOT / path).parent)
    sys.dont_write_bytecode = True
    sys.path.insert(0, folder)
    try:
        spec = importlib.util.spec_from_file_location(name, ROOT / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # a dataclass looks its own module up while it is made
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
        sys.path.remove(folder)
    return module


def _reader(binding: dict, path: str, check: str) -> dict:
    """The one readers entry that names both this path and this check, wherever it sits in the list."""
    found = [entry for entry in binding["selection"]["readers"] if path in entry["paths"] and check in entry["checks"]]
    if len(found) != 1:
        raise AssertionError(f"{len(found)} readers entries name {path} and bring {check}, not one")
    return found[0]


def _files_named(source: str) -> set[str]:
    """Every repository file a test's source names: a string that is a file's path, whole or joined with ``/``
    or ``joinpath``, and the files a ``glob`` on a folder or on the root matches. Prose that only mentions a path inside it names none."""
    def joined(node: ast.AST) -> str:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return "/".join(part for part in (joined(node.left), joined(node.right)) if part)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "joinpath":
            return "/".join(part for part in map(joined, (node.func.value, *node.args)) if part)
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""

    named = set()
    for node in ast.walk(ast.parse(source)):
        path = joined(node)
        if path and "\n" not in path and not path.startswith("/") and (ROOT / path).is_file():
            named.add(Path(path).as_posix())
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("glob", "rglob")
                and node.args and joined(node.args[0])):
            owner = node.func.value
            if not joined(owner) and getattr(owner, "id", getattr(owner, "attr", None)) not in ("ROOT", "root"):
                continue
            found = getattr(ROOT / joined(owner), node.func.attr)(joined(node.args[0]))
            named.update(path.relative_to(ROOT).as_posix() for path in found if path.is_file())
    return named


def _listed(binding: dict) -> dict[str, dict]:
    """The catalogue entries that list their files, by id."""
    return {entry["id"]: entry for entry in binding["selection"]["catalogue"] if "files" in entry}


def _print_unmatched(binding: dict, tracked: list[str], matches, stream) -> None:
    """Print each listed pattern that matches no tracked file, with its check."""
    for name, entry in _listed(binding).items():
        for pattern in entry["files"]:
            if not any(matches(path, [pattern]) for path in tracked):
                print(f"{name} lists {pattern}, which matches no tracked file", file=stream)


def _section(heading: str, following: str) -> str:
    text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
    return text[text.index(f"## {heading}"):text.index(f"## {following}")]


class FreshClone(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        top = Path(os.path.realpath(cls.temporary.name))
        # What HEAD holds, on a base of its own, since a checkout under test may have no main branch to clone.
        seed = top / "seed"
        seed.mkdir()
        tree = subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(seed)], input=tree, check=True)
        _git(seed, "init", "-q", "-b", "main")
        _git(seed, "add", "-A")
        _git(seed, "commit", "-q", "-m", "seed")
        binding = json.loads((seed / ".agents/orchestration.json").read_text(encoding="utf-8"))
        base = binding["base"]["ref"]
        if base != "main":
            _git(seed, "branch", base)
        cls.remote = top / "remote.git"
        _git(top, "clone", "-q", "--bare", str(seed), str(cls.remote))
        cls.clone = top / "clone"
        _git(top, "clone", "-q", str(cls.remote), str(cls.clone))
        shutil.rmtree(seed)
        python = str(Path(sys.executable).parent)
        cls.environment = {"PATH": os.pathsep.join([python, os.environ["PATH"]]), "HOME": cls.temporary.name,
                           "PYTHONDONTWRITEBYTECODE": "1", "LINEAR_API_KEY": "fixture", "GITHUB_TOKEN": "fixture",
                           "AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN": "fixture-publishing-" + "a" * 32}

    def doctor(self, cwd: Path | None = None, *, without: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
        environment = {key: value for key, value in self.environment.items() if key not in without}
        return subprocess.run(["python3", "-B", TOOL, "doctor", "--offline"], cwd=cwd or self.clone, env=environment,
                              capture_output=True, text=True, timeout=120)

    def test_the_integration_recipe_s_last_step_runs_the_standing_check_as_a_pull_request_into_main(self) -> None:
        # The step that publishes the change request to main runs the standing-base check in the pull request's mode,
        # at the head it will carry: a binding that kept its integration base fails there, not only in CI.
        recipe = _section("Later deliveries", "Hooks")
        last = ("Run the integration gates and review on that exact candidate before publishing the change request to "
                "`main`. At that exact head, the one the pull request into `main` will carry, whichever branch holds "
                "it, run `GITHUB_EVENT_NAME=pull_request GITHUB_BASE_REF=main .venv/bin/python -m unittest "
                "tests.test_own_deliveries`: it fails while that head's binding still names its integration base.")
        self.assertTrue(recipe.rstrip().endswith(last), recipe[-600:])

    def test_the_setup_check_passes_from_a_fresh_clone(self) -> None:
        done = self.doctor()
        lines = done.stdout.splitlines()
        self.assertEqual([line for line in lines if line.split()[0] not in ("ok", "skipped")], [], done.stdout + done.stderr)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(any(line.startswith("ok") and "release on the delivery base" in line for line in lines), done.stdout)
        self.assertTrue(any(line.startswith("ok") and "orchestration binding" in line for line in lines), done.stdout)

    def test_missing_publishing_credential_warns_without_selecting_a_delivery(self) -> None:
        done = self.doctor(without=("AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN",))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        warnings = [line for line in done.stdout.splitlines() if line.split()[0] not in ("ok", "skipped")]
        self.assertEqual(len(warnings), 1, done.stdout + done.stderr)
        self.assertRegex(warnings[0], r"^warn\s+hosted delivery: hosted: configured; no delivery selected; "
                                     r"AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN is unset;")
        self.assertNotIn("Traceback", done.stdout + done.stderr)
        self.assertFalse((self.clone / ".orchestration/state").exists())

    def test_a_missing_piece_is_named(self) -> None:
        done = self.doctor(without=("LINEAR_API_KEY",))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stdout, r"(?m)^missing\s+tracker snapshot token: LINEAR_API_KEY is unset")

        binding = self.clone / ".agents/orchestration.json"
        kept = binding.read_bytes()
        self.addCleanup(binding.write_bytes, kept)
        binding.unlink()
        done = self.doctor()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertRegex(done.stdout, r"(?m)^missing\s+orchestration binding: no \.agents/orchestration\.json")

    def test_stray_bytecode_in_the_generation_moves_nothing(self) -> None:
        stray = self.clone / ".agent-skills/current/skills/run-delivery/scripts/__pycache__"
        stray.mkdir()
        self.addCleanup(shutil.rmtree, stray)
        (stray / "run_delivery.cpython-311.pyc").write_bytes(b"stray")
        generation = self.doctor()
        self.assertRegex(generation.stdout, r"(?m)^ok\s+release generation")

        environment = {**self.environment, "PYTHONPATH": str(self.clone)}
        validated = subprocess.run(["python3", "-B", "scripts/validate-registry.py"], cwd=self.clone, env=environment,
                                   capture_output=True, text=True, timeout=120)
        self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
        with tempfile.TemporaryDirectory() as out:
            built = subprocess.run(["python3", "-B", "scripts/cut-release.py", "--version", "v99.0.0-rc.1", "--out", out + "/release"],
                                   cwd=self.clone, env=environment, capture_output=True, text=True, timeout=600)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertTrue((Path(out) / "release/linear-v99.0.0-rc.1.zip").is_file())


# The archive published and attested for the repository's installed delivery generation.
ATTESTED_ARCHIVES = {
    "linear-v2.1.0-rc.1": "e7feafe885899be8bbb2ec76b27eff4d2a27c4b75fe0fbdb080565c49685ea1c",
    "linear-v2.2.0": "716a4fc4faf371d7ac5bff392958232610c7e1561e6879b28c63bfd2cb721e68",
    "linear-v2.3.0": "cf47a56998e6e9d599053523da596747ce318b294ff6da2f110a955f516d7ed5",
    "linear-v2.4.0": "40c95a2fce838307a7ba4598a6881a6fa126e2743a34387908cfb62151d076ff",
    "linear-v2.5.0-rc.1": "1293e7f2082626bb31c41236efbda5a88e9a16c5b47894175b02cf2a4c263a34",
    "linear-v2.5.0": "8bd3c1ad6bfd5320d665acbf6a2c09fc412f4cd94dab6b87a6d2a5a035c37440",
    "linear-v2.5.1-rc.1": "781dcb94ef83d3fdd50a843a573179c820b9b1ee4f9ecc59bd2b56d22549c33f",
    "linear-v2.5.1": "1ea6f84cf44dd40f0c4bb242dabcfbafa2ba673f3dd028dfcc5558552ba95f96",
    "linear-v2.5.2-rc.1": "a1d890352faecaaf8cfc8813b6246154c40c4577cb2d642e0cd9c45d6ffd09f4",
    "linear-v2.5.2": "85766f57568c0db1588b0f8a90441cac7a3b71a671c668acca866a8afcfaa331",
    "linear-v3.0.0": "7ff4b0e53430d539806d9bb0a10fc8eb8d129bded68e5c603e22c71b1010e7c8",
    "linear-v3.1.0-rc.1": "eaa41b88298de8e71a6b43949e1ce4f6c7646f38c8267fff621d5f6d1b93912a",
    "linear-v3.1.0": "44c396accce958850aec9854cd0c295e4d88d7e8512c9620c447e68b0be4e9bb",
    "linear-v3.2.0": "e13cd6d1937db33af0989270f088a98f68ff86f5bc834539084a1c544c7133c4",
    "linear-v3.3.0": "e8e583ecb2b63372ed40f39b883504390d411ba1574690614ab79aee64869284",
    "linear-v3.4.0": "124be4db375748c44e1c2e371253bb58025326810afdc63d82a0ed4c2d822847",
    "linear-v4.0.0-rc.1": "4b3922a1ca59e38b21d905919528a60509aee2d6136aea5db904ddc03251d05c",
    "linear-v4.0.0": "708f68768ce0813789c45ccc3e559a595c214274e4a8c78f2304c6424f248352",
    "linear-v4.1.0": "e31655c6720baebc7047e97ba1069af7d7691ed6a395b0bc47bcf8e7b3c8822d",
    "linear-v4.2.0": "5fcd0f8c6e1f8956712f2ee7058a91d7dd65aec2febe3926ca21f1e75cbc68cb",
    "linear-v4.3.0": "fb9de676c2b2879fd9f614b0e96bdef59eebddb62584d9c6dc1aa847fc6ebcbb",
    "linear-v4.5.0": "0de0a56e05e792b7aa45abc17627dff400cccc69ea7bd07cfdfcd6860d124cc1",
    "linear-v4.6.0": "04927a69edaea06441b0d6050d5893f70a66b37b068f10cd5f0084560b59315f",
    "linear-v4.7.0-rc.1": "68f746190108a788df60b5e48e784b342f59c2f2a03988f874c562421d0a5723",
    "linear-v4.7.0": "a862a13efa87368529bc18ecfcccbf2c3dcf7ba5734a641b4f32ac65ada692c1",
    "linear-v4.8.0": "bbb4fc27270fd4ef2728f89a382cefc59c8dfddf875c9f7866430021a94dd85c",
    "linear-v4.8.1": "ff9249018ef2b43c96cf7e589e962e2eb3e7f8dee4a3b521b44fd71074176d8e",
    "linear-v4.8.2": "a0f980dd73e31cac1ccc95f15ecf87712ba4a7eafe610614816fb7c8abbf4719",
    "linear-v4.9.0-rc.1": "ba2b46b0d89bc21a0ea3b56db61de297cdebd584d73a8b184585059de17a113b",
    "linear-v4.9.0": "9d2c141058e8db4c0902613bdd028e069405d1f88a6fb700f59ba52f6c3d47da",
    "linear-v4.10.0-rc.1": "6e28ec41df939758cad1bfcbfb6a8049c2185a953bfa3879bb9928cca8d293fe",
    "linear-v4.10.0": "96de31a222290c4006924c1667908024e533c981ae7732cf523d414b1a1a327b",
    "linear-v4.11.0-rc.1": "55a5f369926e62b064c61cf63ec902ed4d1c8882916490a0207eff2894ffff77",
    "linear-v4.11.0": "ec1df7b5fdf306aa939af79ce3e8d0eedda8d4c88eac16d3f3b830ecdd5331f8",
    "linear-v4.12.0-rc.1": "c8a008ca56540fcedcdf78519adc54b43b05706b33b050d9937c791b03ccdc2f",
    "linear-v4.12.0": "8412a12ad6a1346414f8c06f48a9a0ebb37852f6852c26a209d97b9e7ae4a95c",
    "linear-v4.13.0-rc.1": "42046abc558c6d7d2254219c10b7ce8a498741f02369434945a0393f24cfc74e",
    "linear-v4.13.0": "5ec977facacb365098b1ca2cd91520f009797ece7be81cadba27944c0b1a0ee6",
    "linear-v4.14.0-rc.1": "69a7e092325a8b01450466d859ef6bb98903dcd2115fbc529bf48a29c44ee637",
    "linear-v4.14.0": "bd7a1b1968ca4b28fbddaa0264685718fefea5999588137aa7a958f209cdc878",
    "linear-v4.15.0-rc.1": "8fc8e842c8733cdbe04f2386773f22daa28b2e61c62b5f490504e5afd89ba7c7",
    "linear-v4.15.0": "a519990d4caf5efe62248b65e2a8325ef1c94e9e0807fe17cecc570f990a0a75",
    "linear-v4.16.0-rc.1": "62bc4a29ae4e01acd9068aa45c12aa16e59df5961b288a6d516133de27673d11",
    "linear-v4.16.0": "0d4a84a737b3b16adb00f15dfa06a953141578d09551cfd046a6a6307e347f40",
    "linear-v4.17.0": "9f2994e7d68e6201bbe1e61a0b724c92ce95558520ff9ad1b065501341a79d32",
    "linear-v4.18.0-rc.1": "adc2256c6c1d1de9cfd06ccebff399b1769d7fb77e22560897ff6378eff815d2",
    "linear-v4.18.0-rc.2": "b99b587a413a375ae14c20ad98ed685db41ce27b1f243fc9bd5d69cb9b0e40e2",
    "linear-v4.19.0-rc.1": "fd30ac9050d294744288c370b26384e1f19ebe948047be42af7fe7a5c0c3b1a7",
    "linear-v4.19.0": "a6851564b3e06f336803275efa19662075a05bb0b8af07894c6c7c3f29c51cf9",
}
HOOK_COMMAND = 'python3 -B "${CLAUDE_PROJECT_DIR}/.agent-skills/current/__main__.py" hook claude-code %s || exit 1'


def _hook_entry(event: str) -> dict:
    return {"hooks": [{"type": "command", "command": HOOK_COMMAND % event, "timeout": 30}]}


class StandingBinding(unittest.TestCase):
    def test_this_repository_enforces_the_lead_s_wait(self) -> None:
        settings = json.loads((ROOT / ".agents/run-delivery.json").read_text(encoding="utf-8"))
        self.assertEqual(settings["hooks"], {"lead.may-stop": "enforce"})

    def test_every_lane_gate_runs_the_catalogue_guard(self) -> None:
        # The cheap catalogue guard the queue runs on every candidate also runs in every lane's gate, so a lane meets
        # it before review. It runs through sh, so a fresh clone without .venv still resolves the gate.
        settings = json.loads((ROOT / ".agents/run-delivery.json").read_text(encoding="utf-8"))
        gates = {gate["id"]: gate["argv"] for gate in settings["gates"]}
        self.assertEqual(gates.get("catalogue"),
                         ["sh", "-c", "exec .venv/bin/python -B -m unittest tests.test_own_deliveries.StandingBinding"])
        self.assertNotIn("durable-text", gates)

    def test_the_committed_settings_hold_exactly_the_two_dispatcher_entries(self) -> None:
        settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(settings, {"hooks": {"SessionStart": [_hook_entry("session-start")],
                                              "Stop": [_hook_entry("stop")]}})
        receipt = json.loads((ROOT / ".agent-skills/active.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["hooks"], {"created": True, "events": ["session-start", "stop"],
                                            "file": ".claude/settings.json"})

    def test_the_installed_delivery_generation_matches_the_attested_archive(self) -> None:
        receipt = json.loads((ROOT / ".agent-skills/active.json").read_text(encoding="utf-8"))
        self.assertIn(receipt["release"]["releaseId"], ATTESTED_ARCHIVES)
        archive_digest = ATTESTED_ARCHIVES[receipt["release"]["releaseId"]]
        # The published archive's own digest, which the release notes and its .release.json carry: a generation
        # holding the same release id but other bytes fails here. Applying a later release updates this pin with it.
        self.assertEqual(receipt["generation"], archive_digest)
        self.assertEqual(receipt["release"]["archiveSha256"], archive_digest)
        # The installed lifecycle's own verdict: every committed generation file matches the receipt's digests,
        # the projections are current, and the hook entries match the receipt.
        done = subprocess.run(["python3", "-B", ".agent-skills/current/__main__.py", "--root", str(ROOT), "status"],
                              cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True,
                              text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        status = json.loads(done.stdout)
        self.assertEqual((status["blockers"], status["lifecycle"]), ([], "current"), done.stdout)
        self.assertEqual(status["active"]["generation"], archive_digest)
        self.assertEqual(receipt["release"]["profile"], "linear")
        current = os.readlink(ROOT / ".agent-skills/current")
        self.assertEqual(current, "generations/" + receipt["generation"])
        manifest = json.loads((ROOT / ".agent-skills/current/skills/run-delivery/hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(hook["event"] for hook in manifest["hooks"]), ["session-start", "stop"])

    def test_the_hooks_section_says_what_runs_how_to_turn_it_off_and_that_the_folder_is_trusted(self) -> None:
        section = _section("Hooks", "Setting a machine up")
        self.assertIn(" ".join((HOOK_COMMAND % "stop").split()), section)
        for phrase in ("`lead.may-stop`, on every stop.", "`delivery.orient`, on every session start",
                       "This repository sets it to `enforce` in `.agents/run-delivery.json`",
                       "To turn a hook off, or to `warn`, for one delivery, set it in `hooks` in "
                       "`.agents/run-delivery.json` on that delivery's base.",
                       '"hooks": {"lead.may-stop": "off"}',
                       "Claude Code runs a project's hooks only once the folder is trusted."):
            self.assertIn(phrase, section)

    def test_it_holds_no_machine_and_no_delivery(self) -> None:
        for name in ("orchestration.json", "delivery-views.json", "run-delivery.json", "delivery/candidate.py"):
            text = (ROOT / ".agents" / name).read_text(encoding="utf-8")
            self.assertNotIn("/Users/", text, name)
            self.assertNotIn("delivery-artifacts", text, name)
            self.assertNotIn("backlog-followups", text, name)
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        deliveries = [json.loads(path.read_text(encoding="utf-8"))
                      for path in (ROOT / ".agents/deliveries").glob("*.json")]
        self.assert_standing_here(binding, deliveries)
        self.assertEqual(binding["state"]["liveHome"], "line-map")
        self.assertNotIn("PATH", binding["environment"])
        renderer = next(entry for entry in binding["state"]["renderers"] if entry["id"] == "line-map")
        self.assertTrue(renderer["argv"][2].startswith(".agent-skills/current/"), renderer["argv"])
        # Any later delivery's tickets, not this one's.
        pattern = binding["state"]["forgeSnapshot"]["argv"]
        self.assertEqual(pattern[pattern.index("--subject-pattern") + 1], "V26-[0-9]+")

    @staticmethod
    def delivery_check_branch(branch: str, environment) -> str:
        if environment.get("GITHUB_EVENT_NAME") == "pull_request":
            return environment.get("GITHUB_BASE_REF") or branch
        if environment.get("GITHUB_EVENT_NAME") == "push":
            return environment.get("GITHUB_REF_NAME") or branch
        return branch

    def assert_standing_here(self, binding: dict, deliveries: list[dict]) -> None:
        """The standing base, checked against this checkout's branch as the process's own environment names it: what
        the integration recipe's pull-request run into main relies on."""
        branch = _git(ROOT, "branch", "--show-current").strip()
        self.assert_standing_base(binding, deliveries, branch=self.delivery_check_branch(branch, os.environ))

    def test_the_standing_check_here_reads_the_pull_request_mode_from_the_process_environment(self) -> None:
        declaration = {"baseBranch": "integrate/fixture", "integrationTarget": "main"}
        binding = {"base": {"remote": "origin", "ref": "main"}, "bases": ["main", "integrate/*"]}
        integration = {**binding, "base": {**binding["base"], "ref": "integrate/fixture"}}
        with mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}):
            with self.assertRaises(AssertionError):
                self.assert_standing_here(integration, [declaration])
            self.assert_standing_here(binding, [declaration])

    def assert_standing_base(self, binding: dict, deliveries: list[dict], *, branch: str = "") -> None:
        # A detached check checkout can establish its mode from the committed
        # binding and delivery declaration alone.
        self.assertEqual(binding["base"]["remote"], "origin")
        base = binding["base"]["ref"]
        if branch == "main" or branch.startswith("integrate/"):
            self.assertEqual(base, branch, "the standing binding must match the checked base")
        if base != "main":
            self.assertRegex(base, r"^integrate/[^/]+$")
            self.assertIn("integrate/*", binding.get("bases", []))
            self.assertEqual([d.get("integrationTarget") for d in deliveries if d.get("baseBranch") == base],
                             ["main"], "the active integration binding needs one matching delivery declaration")

    def test_standing_binding_accepts_only_declared_integration_mode(self) -> None:
        binding = {"base": {"remote": "origin", "ref": "main"}, "bases": ["main", "integrate/*"]}
        declaration = {"baseBranch": "integrate/fixture", "integrationTarget": "main"}
        self.assert_standing_base(binding, [declaration])
        integration = {**binding, "base": {**binding["base"], "ref": "integrate/fixture"}}
        self.assert_standing_base(integration, [declaration], branch="integrate/fixture")
        self.assert_standing_base(integration, [declaration])
        for branch, environment in (
            ("main", {}),
            ("", {"GITHUB_EVENT_NAME": "push", "GITHUB_REF_NAME": "main"}),
            ("", {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}),
        ):
            target = self.delivery_check_branch(branch, environment)
            with self.subTest(branch=branch, environment=environment), self.assertRaises(AssertionError):
                self.assert_standing_base(integration, [declaration], branch=target)
        for declarations in ([], [{"baseBranch": "integrate/fixture"}],
                             [{**declaration, "integrationTarget": "other"}], [declaration, declaration]):
            with self.subTest(declarations=declarations), self.assertRaises(AssertionError):
                self.assert_standing_base(integration, declarations)

    def test_the_tracker_publisher_posts_linear_updates_and_no_host_publisher_is_left(self) -> None:
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        publishers = binding["state"]["publishers"]
        # The entry lead-setup adds, from the generation this repository runs, and nothing else.
        tracker = _generation_module("own_tracker_publisher", PUBLISHER)
        self.assertEqual(publishers, [tracker.publisher_entry(PUBLISHER)])
        self.assertEqual(publishers[0]["argv"][:3], ["python3", "-B", PUBLISHER])
        self.assertFalse([entry for entry in publishers if "kind" in entry or "argv" not in entry], publishers)
        # The Linear snapshot implies the adapter, reading its token from the variable the snapshot names.
        flow = json.loads((ROOT / ".agents/run-delivery.json").read_text(encoding="utf-8"))
        self.assertNotIn("tracker", flow)
        conf = tracker.settings(ROOT, flow, binding)
        self.assertEqual((conf["mode"], conf["problems"], conf["unrunnable"], conf["publisher"]),
                         ("publisher", [], [], "tracker"), conf)
        self.assertEqual((conf["adapter"]["name"], conf["adapter"]["tokenEnv"]), ("linear", "LINEAR_API_KEY"), conf)
        snapshot = binding["state"]["trackerSnapshot"]["argv"]
        self.assertEqual(snapshot[snapshot.index("--token-env") + 1], "LINEAR_API_KEY")

    def test_the_candidate_step_takes_the_key_only_where_a_title_opens_with_it(self) -> None:
        def candidate(key: str, *titles: str) -> subprocess.CompletedProcess:
            with tempfile.TemporaryDirectory() as folder:
                pulls = [{"headRefName": f"branch-{index}", "headRefOid": "a" * 40, "title": title} for index, title in enumerate(titles)]
                gh = Path(folder) / "gh"
                gh.write_text("#!/bin/sh\ncat <<'EOF'\n" + json.dumps(pulls) + "\nEOF\n", encoding="utf-8")
                gh.chmod(0o755)
                return subprocess.run([sys.executable, "-B", str(ROOT / ".agents/delivery/candidate.py"), key], capture_output=True, text=True,
                                      env={**os.environ, "PATH": os.pathsep.join([folder, os.environ["PATH"]])})

        for title in ("WORK-1: the opened form", "[WORK-1]: the bracketed form"):
            done = candidate("WORK-1", title, "WORK-2: Follow up on WORK-1", "WORK-12: a longer key")
            self.assertEqual(json.loads(done.stdout)["branch"], "branch-0", done.stderr)
        self.assertEqual(candidate("WORK-1", "WORK-2: Follow up on WORK-1").returncode, 1)
        # A change request for two tickets names both, and each resolves to it, as the forge snapshot counts it.
        for key in ("WORK-1", "WORK-2"):
            done = candidate(key, "[WORK-1, WORK-2]: one change for both", "WORK-12: a longer key")
            self.assertEqual(json.loads(done.stdout)["branch"], "branch-0", done.stderr)
        # A key named only after the opening list, or one the list holds only as a prefix, is not one it names.
        self.assertEqual(candidate("WORK-1", "[WORK-2, WORK-12]: Follow up on WORK-1").returncode, 1)
        # A key in brackets further on isn't one the title opens with either.
        self.assertEqual(candidate("WORK-1", "WORK-2: Follow up on [WORK-1]").returncode, 1)
        # The title is read exactly as the forge snapshot reads it: a space-separated list and a leading space count,
        # an opened key with no space after its colon doesn't.
        self.assertEqual(json.loads(candidate("WORK-2", "[WORK-1 WORK-2]: space-separated").stdout)["branch"], "branch-0")
        self.assertEqual(json.loads(candidate("WORK-1", " WORK-1: leading space").stdout)["branch"], "branch-0")
        self.assertEqual(candidate("WORK-1", "WORK-1:no space").returncode, 1)
        # Two change requests that both name the key are refused, as two that open with it are.
        done = candidate("WORK-2", "[WORK-1, WORK-2]: one change", "WORK-2: another change")
        self.assertEqual(done.returncode, 1)
        self.assertIn("expected one open change request, found 2", done.stderr)

    def test_the_lock_listing_is_pinned_and_prints_what_the_lock_lists(self) -> None:
        # The merge queue regenerates a digest-only conflict in the lock and stops one where a candidate added or removed
        # an output. It tells them apart only through this listing, so without it, or with one that lists nothing, a
        # candidate's new outputs are dropped silently.
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        regenerable = binding["regenerable"]
        self.assertIn("provenance.lock.json", regenerable["paths"])
        entries = [entry for entry in regenerable.get("listings", []) if entry.get("path") == "provenance.lock.json"]
        self.assertEqual(entries, [{"path": "provenance.lock.json",
                                    "argv": ["python3", "-B", "scripts/update-provenance.py", "--list-outputs"]}])

        def listing(lock: str) -> list[str]:
            # Run as merge_queue.listed_outputs does: one version of the lock on stdin, from the root, with no file
            # argument, in the binding's environment over this one.
            done = subprocess.run(entries[0]["argv"], cwd=ROOT, input=lock, capture_output=True, text=True, timeout=120,
                                  env={**os.environ, **binding.get("environment", {})})
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

        def listed(lock: str) -> list[str]:  # what the lock JSON itself lists, sorted and once each
            return sorted({output["path"] for entry in json.loads(lock)["entries"] for output in entry["outputs"]})

        committed = _git(ROOT, "show", "HEAD:provenance.lock.json")
        self.assertGreater(len(listed(committed)), 1)
        self.assertEqual(listing(committed), listed(committed))
        # A version that isn't the one on disk, as the merge base and a candidate aren't: the listing reads its stdin.
        other = json.loads(committed)
        dropped = other["entries"][0]["outputs"].pop()["path"]
        added = "skills/fixture-only/ADDED.md"
        other["entries"][-1]["outputs"].append({"path": added, "sha256": "0" * 64})
        other = json.dumps(other, indent=2) + "\n"
        self.assertNotIn(dropped, listed(other))
        self.assertIn(added, listed(other))
        self.assertEqual(listing(other), listed(other))

    def test_the_lead_selects_by_catalogue_id_and_the_guards_join_every_selection(self) -> None:
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        selection = binding["selection"]
        self.assertTrue(selection["lead"])
        catalogue = selection["catalogue"]
        self.assertEqual([entry["id"] for entry in catalogue], [*CATALOGUE_IDS,*SERVICE_IDS])
        for entry in catalogue[:len(CATALOGUE_IDS)]:
            # Each id is a test module that exists, run on its own through the worktree's environment.
            module = entry["id"]
            source = ROOT / (module.replace(".", "/") + ".py")
            self.assertTrue(source.is_file(), module)
            if module in SCRIPT_MODULES:
                # unittest finds no case in it and passes having run nothing, so the entry runs it as the script it is.
                self.assertNotIn("TestCase", source.read_text(encoding="utf-8"), module)
                self.assertEqual(entry["argv"], [".venv/bin/python", "-B", source.relative_to(ROOT).as_posix()])
            else:
                self.assertIn("TestCase", source.read_text(encoding="utf-8"), module)
                # Through the suite's runner, as the fallback runs, since a serial unittest of a large module can time out.
                self.assertEqual(entry["argv"], [".venv/bin/python", "-B", "scripts/run-tests.py", "--workers", "4",
                                                 "--failures", f".failures-{module}.json", "-p", source.name])
            self.assertEqual((entry["cwd"], entry["prerequisites"]), (".", []), module)
            # The run-delivery module is the slowest, so it alone gets the ceiling.
            self.assertEqual(entry["timeoutSeconds"], 5400 if module == "tests.test_run_delivery" else 3600, module)
            self.assertLessEqual(entry["timeoutSeconds"], binding["checkTimeoutCeiling"], module)
            self.assertTrue(entry["reasons"], module)
        # Every entry the suite's runner runs writes what failed to a report of its own at the checkout's root, which
        # git ignores, and runs only some of its tests through the same runner.
        runner_entries = [entry for entry in [*binding["alwaysRun"], *binding["fallback"], *catalogue]
                          if "scripts/run-tests.py" in entry["argv"]]
        self.assertTrue(runner_entries)
        for entry in runner_entries:
            report = f".failures-{entry['id']}.json"
            with self.subTest(check=entry["id"]):
                self.assertEqual(entry["argv"][entry["argv"].index("--failures") + 1], report)
                self.assertEqual(entry["report"], {"path": report, "format": "check-failures/1"})
                self.assertEqual(entry["namedTests"], [".venv/bin/python", "-B", "scripts/run-tests.py", "--workers", "4",
                                                       "--failures", report, "{ids}"])
                ignored = subprocess.run(["git", "check-ignore", "-q", "--no-index", report], cwd=ROOT)
                self.assertEqual(ignored.returncode, 0, report)
        self.assertNotIn("fullHealthReports", binding)
        self.assertEqual(selection["guards"], GUARDS)
        self.assertEqual(sorted(entry["checks"][0] for entry in selection["readers"]), sorted(READERS))
        for expected in ({"paths": ["skills/delivery-views/scripts/snapshot.py"],
                          "checks": ["tests.test_delivery_views_adopter", "tests.test_delivery_views_snapshots"]},
                         {"paths": ["docs/solutions/**"], "checks": ["tests.test_compound_learning_corpus"]}):
            self.assertEqual(_reader(binding, expected["paths"][0], expected["checks"][0]), expected)
        # A runner entry's pattern selects its own module's units and nothing else.
        guard = next(entry for entry in catalogue if entry["id"] == "tests.test_linear_qualification")
        listed = subprocess.run([sys.executable, "-B", *guard["argv"][2:], "--list"], cwd=ROOT, capture_output=True, text=True,
                                timeout=120)
        self.assertEqual(listed.returncode, 0, listed.stdout + listed.stderr)
        units = [line.split()[0] for line in listed.stdout.splitlines() if line.strip()]
        self.assertTrue(units, listed.stdout)
        self.assertEqual([unit for unit in units if not unit.startswith("tests.test_linear_qualification.")], [], units)
        # Corpus validation still runs on every candidate, as it did before the catalogue, and so do the plan-record
        # fixtures, so every change to a record's shape is checked against them.
        self.assertEqual([entry["id"] for entry in binding["alwaysRun"]], ["validate-registry", "plan-record-fixtures"])
        self.assertNotIn("validate-registry", CATALOGUE_IDS)

        with tempfile.TemporaryDirectory() as folder:
            top = Path(os.path.realpath(folder))
            repo = top / "repo"
            (repo / "skills/delivery-views/scripts").mkdir(parents=True)
            (repo / "skills/delivery-views/scripts/snapshot.py").write_text("one\n", encoding="utf-8")
            (repo / "README.md").write_text("one\n", encoding="utf-8")
            _git(top, "init", "-q", "-b", "main", str(repo))
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "base")
            base = _git(repo, "rev-parse", "HEAD").strip()

            def candidate(path: str) -> str:
                _git(repo, "checkout", "-q", "-B", "work", base)
                (repo / path).write_text("two\n", encoding="utf-8")
                _git(repo, "commit", "-q", "-am", "work")
                return _git(repo, "rev-parse", "HEAD").strip()

            def select(head: str, checks: str) -> dict:
                state = top / "state"
                shutil.rmtree(state, ignore_errors=True)
                tool = [sys.executable, "-B", str(ROOT / STATE_TOOL), "--dir", str(state)]
                subprocess.run([*tool, "init", "--headline", "Fixture"], check=True, capture_output=True, text=True)
                item = {"order": 1, "subject": "WORK-1", "title": "Work", "lane": "lane-1", "stage": "queued", "head": head,
                        "syncedHead": None, "leadInputs": [], "reportedRounds": 1, "runId": None, "checks": []}
                lane = {"id": "lane-1", "title": "Lane", "focus": "", "state": "working", "waitingOn": None,
                        "since": "2026-11-09T00:00:00Z"}
                patched = subprocess.run([*tool, "patch", "--writer", "lead", "--version", "1", "--patch", "-"],
                                         input=json.dumps({"lanes": [lane], "queue": [item]}), capture_output=True, text=True)
                self.assertEqual(patched.returncode, 0, patched.stdout + patched.stderr)
                done = subprocess.run([*tool, "select", "--subject", "WORK-1",
                                       "--binding", str(ROOT / ".agents/orchestration.json"), "--head", head, "--checks", checks, "--reason", "the story's sensors",
                                       "--repo", str(repo), "--base-head", base], capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return json.loads(done.stdout)

            entries = {entry["id"]: entry for entry in catalogue}
            done = select(candidate("README.md"), "tests.test_own_deliveries,tests.test_run_delivery")
            chosen = done["item"]["leadSelection"]["checks"]
            # The ids resolve to the catalogue's entries, in the order named, with the guards added after them.
            self.assertEqual([check["id"] for check in chosen],
                             ["tests.test_own_deliveries", "tests.test_run_delivery", *GUARDS])
            self.assertEqual(chosen, [entries[check["id"]] for check in chosen])
            # A selection naming a guard selects it once.
            done = select(candidate("README.md"), "tests.test_registry")
            self.assertEqual([check["id"] for check in done["item"]["leadSelection"]["checks"]],
                             ["tests.test_registry", "tests.test_linear_qualification"])
            # A change to the snapshot producer brings the line map's outside adopter, which once broke main unselected.
            done = select(candidate("skills/delivery-views/scripts/snapshot.py"), "tests.test_run_delivery")
            self.assertEqual([check["id"] for check in done["item"]["leadSelection"]["checks"]],
                             ["tests.test_run_delivery", *GUARDS, "tests.test_delivery_views_adopter",
                              "tests.test_delivery_views_snapshots"])

    def test_a_changed_note_brings_the_corpus_check_and_only_a_note_does(self) -> None:
        # Through the installed generation's own resolver, as select resolves a lead's selection.
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
        finally:
            sys.dont_write_bytecode = previous
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        for changed, brought in ((["docs/solutions/test-failures/a-note-2026-11-10.md"], True),
                                 (["docs/solutions/best-practices/another-2026-11-10.md", "README.md"], True),
                                 (["docs/solutions.md", "docs/own-deliveries.md"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                ids = [check["id"] for check in checks]
                self.assertEqual("tests.test_compound_learning_corpus" in ids, brought, ids)
                if brought:
                    self.assertIn({"id": "tests.test_compound_learning_corpus", "why": f"reads {changed[0]}"}, added)

    def test_every_test_module_is_catalogued(self) -> None:
        found = {path.stem.removeprefix("test_") for path in (ROOT / "tests").glob("test_*.py")}
        excluded = [name for name, _ in UNCATALOGUED_MODULES]
        self.assertTrue(all(why.strip() for _, why in UNCATALOGUED_MODULES), "each exclusion gives its reason")
        both = sorted(set(CATALOGUE_MODULES) & set(excluded))
        self.assertEqual(both, [], f"catalogued and excluded both: {both}")
        expected = set(CATALOGUE_MODULES) | set(excluded)
        missing, extra = sorted(found - expected), sorted(expected - found)
        self.assertEqual((missing, extra), ([], []),
                         f"test modules in neither the catalogue nor UNCATALOGUED_MODULES: {missing}; listed but not "
                         f"found under tests/: {extra}")

    def test_a_changed_test_module_brings_the_catalogue_guard(self) -> None:
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
        finally:
            sys.dont_write_bytecode = previous
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        self.assertEqual(_reader(binding, "tests/test_*.py", "tests.test_own_deliveries"), TEST_MODULE_READER)
        for changed, brought in ((["tests/test_brand_new.py"], True), (["tests/test_run_delivery.py", "README.md"], True),
                                 (["tests/fixtures/test_data.py", "tests/corpus_copy.py", "docs/own-deliveries.md"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                ids = [check["id"] for check in checks]
                self.assertEqual("tests.test_own_deliveries" in ids, brought, ids)
                if brought:
                    self.assertIn({"id": "tests.test_own_deliveries", "why": f"reads {changed[0]}"}, added)

    def test_a_changed_skill_page_brings_the_corpus_tests_that_read_skill_prose(self) -> None:
        # A journal kind named in a skill that doesn't own it once reached the base twice, unselected both times.
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
        finally:
            sys.dont_write_bytecode = previous
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        prose = _reader(binding, "skills/**/*.md", SKILL_PROSE_READERS[0])
        self.assertEqual(prose, {"paths": ["skills/**/*.md"], "checks": SKILL_PROSE_READERS})
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
        self.assertIn("A change to any Markdown file under `skills/` brings the six corpus tests that read the "
                      "shipped skill prose, `tests.test_run_event_emission_corpus` among them,", text)
        for changed, brought in ((["skills/run-delivery/SKILL.md"], True),
                                 (["README.md", "skills/orchestrate-work/references/orchestration-guide.md"], True),
                                 (["skills/run-delivery/scripts/run_delivery.py", "docs/own-deliveries.md"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                ids = [check["id"] for check in checks]
                for reader in SKILL_PROSE_READERS:
                    self.assertEqual(reader in ids, brought, ids)
                if brought:
                    page = next(path for path in changed if path.startswith("skills/"))
                    self.assertIn({"id": "tests.test_run_event_emission_corpus", "why": f"reads {page}"}, added)

    def test_a_changed_journal_writer_brings_the_journal_shape_walk(self) -> None:
        # The walk reads each script that writes the journal and the kinds registry it holds them to, so a change to
        # any one of them brings it. Its own SCRIPTS and REGISTRY are the source: a script added there without the
        # reader entry fails here, by name.
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
            spec = importlib.util.spec_from_file_location("own_journal_shape", ROOT / "tests/test_journal_shape.py")
            walk = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(walk)
        finally:
            sys.dont_write_bytecode = previous
        read = [path.relative_to(ROOT).as_posix() for path in (*walk.SCRIPTS.values(), walk.REGISTRY)]
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        readers = binding["selection"]["readers"]
        mapped = [path for entry in readers if "tests.test_journal_shape" in entry["checks"] for path in entry["paths"]]
        unmapped = [path for path in read if path not in mapped]
        self.assertEqual(unmapped, [], f"read by tests/test_journal_shape.py with no reader entry: {unmapped}")
        self.assertEqual(_reader(binding, read[0], "tests.test_journal_shape"), {"paths": read, "checks": ["tests.test_journal_shape"]})
        self.assertEqual(len(read), 6, read)
        for changed, brought in (*(([path], True) for path in read),
                                 (["README.md", "skills/run-delivery/scripts/run_delivery.py"], True),
                                 (["docs/own-deliveries.md"], False),
                                 (["tests/test_journal_shape.py"], False),
                                 (["skills/orchestrate-work/scripts/render_state.py",
                                   "skills/orchestrate-work/references/orchestration-guide.md"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                ids = [check["id"] for check in checks]
                self.assertEqual("tests.test_journal_shape" in ids, brought, ids)
                if brought:
                    script = next(path for path in changed if path in read)
                    self.assertIn({"id": "tests.test_journal_shape", "why": f"reads {script}"}, added)
                else:
                    self.assertNotIn("tests.test_journal_shape", [row["id"] for row in added])
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
        self.assertIn("A change to any of the five scripts that write the journal, `delivery_state.py`, "
                      "`merge_queue.py`, `run_delivery.py`, `decisions.py` and `collab.py`, or to "
                      "`skills/orchestrate-work/references/journal-kinds.json` brings `tests.test_journal_shape`,", text)

    def test_a_changed_doc_or_needs_producer_brings_the_needs_kinds_check(self) -> None:
        # The check ties each "Needs you" kind a standing doc names to a producer in run-delivery's source, so a change
        # to either side brings it.
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
            spec = importlib.util.spec_from_file_location("own_needs_kinds_docs", ROOT / "tests/test_needs_kinds_docs.py")
            check = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(check)
        finally:
            sys.dont_write_bytecode = previous
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        read = ["skills/**/*.md", check.REGISTRY.relative_to(ROOT).as_posix(),
                *(path.relative_to(ROOT).as_posix() for path in check.PRODUCERS)]
        self.assertEqual(_reader(binding, read[0], "tests.test_needs_kinds_docs"),
                         {"paths": read, "checks": ["tests.test_needs_kinds_docs"]})
        for changed, brought in ((["skills/run-delivery/SKILL.md"], True),
                                 (["skills/run-delivery/scripts/tracker_publisher.py"], True),
                                 (["skills/orchestrate-work/references/journal-kinds.json"], True),
                                 (["README.md", "skills/delivery-views/scripts/render.py"], False)):
            with self.subTest(changed=changed):
                checks, _ = tool.resolve_selection([], binding, lambda: changed)
                self.assertEqual("tests.test_needs_kinds_docs" in [entry["id"] for entry in checks], brought)

    def test_a_changed_file_the_core_boundary_test_reads_brings_it(self) -> None:
        # It polices the core skills' text. A guide section that said "pull request" once landed without it and broke
        # the base. Its own source and `core_outputs` say what it reads, so a file added to either fails here by name.
        import inspect
        from tests.test_core_boundary import CORE_RUNTIME_PATHS, CORE_SKILL_PATHS, core_outputs
        from tests.test_workflow_observation import StrategyFixture
        tool = _generation_module("own_delivery_state", STATE_TOOL)
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        source = (ROOT / "tests/test_core_boundary.py").read_text(encoding="utf-8")
        outputs = core_outputs(ROOT)
        # What it reads through the fixture it inherits counts as its own.
        inherited = _files_named(inspect.getsource(StrategyFixture))
        self.assertIn("tests/fixtures/model-selection/strategy.json", inherited)
        config = "skills/run-delivery/references/config.md"

        def unread(text: str, core: list[str] = outputs) -> list[str]:
            """The files the test would read, were its source `text`, whose change doesn't propose it."""
            return [path for path in sorted(_files_named(text) | inherited | set(core))
                    if "tests.test_core_boundary" not in
                    [check["id"] for check in tool.resolve_selection([], binding, lambda: [path])[0]]]

        named = _files_named(source)
        scenarios = {f"tests/scenarios/core/{name}.json"
                     for name in ("compound", "diagnose", "execute", "obtain-review", "plan", "review")}
        self.assertEqual({path for path in named if path.startswith("tests/scenarios/")}, scenarios)
        self.assertLessEqual({*CORE_RUNTIME_PATHS, *CORE_SKILL_PATHS, config, "catalog.json", "provenance.lock.json",
                              *(path.relative_to(ROOT).as_posix() for path in (ROOT / "profiles").glob("*.json"))}, named)
        self.assertEqual(unread(source), [], "read by tests/test_core_boundary.py with no reader entry")
        # The entry names nothing else: each core skill's folder, and each other file by its path.
        folders = {"/".join(path.split("/")[:2]) + "/" for path in outputs}
        others = {"profiles/*.json" if path.startswith("profiles/") else path
                  for path in named | inherited if not path.startswith(tuple(folders))}
        entry = _reader(binding, "catalog.json", "tests.test_core_boundary")
        self.assertEqual({**entry, "paths": sorted(entry["paths"])},
                         {"paths": sorted({*others, *(folder + "**" for folder in folders)}),
                          "checks": ["tests.test_core_boundary"]})
        # Each way the test could come to read another file is caught while the entry leaves that file out.
        for before, after in (("CORE_RUNTIME_PATHS = (", 'CORE_RUNTIME_PATHS = (\n    "agent_skills/fs.py",'),
                              ("CORE_SKILL_PATHS = (", 'CORE_SKILL_PATHS = (\n    "agent_skills/fs.py",'),
                              ('"tests/scenarios/core/compound.json",', '"tests/scenarios/core/compound.json", "agent_skills/fs.py",'),
                              (f'(ROOT / "{config}")', '(ROOT / "agent_skills/fs.py")'),
                              (f'(ROOT / "{config}")', '(ROOT / "agent_skills" / "fs.py")'),
                              (f'(ROOT / "{config}")', 'ROOT.joinpath("agent_skills", "fs.py")'),
                              ('(root / "profiles").glob("*.json")', '(root / "agent_skills").glob("fs.p*")'),
                              ('(root / "profiles").glob("*.json")', 'root.glob("agent_skills/fs.p*")')):
            with self.subTest(after=after):
                self.assertEqual(source.count(before), 1, before)
                self.assertEqual(unread(source.replace(before, after)), ["agent_skills/fs.py"])
        self.assertEqual(unread(source, [*outputs, "skills/run-delivery/SKILL.md"]), ["skills/run-delivery/SKILL.md"])
        for changed in (["README.md"], ["docs/own-deliveries.md", "skills/run-delivery/scripts/run_delivery.py"],
                        ["skills/delivery-views/scripts/render.py", "agent_skills/fs.py"]):
            with self.subTest(changed=changed):
                checks, _ = tool.resolve_selection([], binding, lambda: changed)
                self.assertNotIn("tests.test_core_boundary", [check["id"] for check in checks])
        section = _section("Checks", "Later deliveries")
        self.assertIn("A change to any file of a `core` profile skill, to a runtime module, core scenario or fixture "
                      "`tests/test_core_boundary.py` reads, to `skills/run-delivery/references/config.md`, or to the "
                      "catalog, a profile or the provenance lock brings `tests.test_core_boundary`, which holds the core skills' text and modules to words that name "
                      "no provider, forge or tracker.", section)

    def test_a_changed_tool_or_its_configuration_page_brings_the_tool_commit_check(self) -> None:
        from tests import test_run_delivery_tool_commits as commits
        tool = _generation_module("own_delivery_state", STATE_TOOL)
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        read = [commits.TOOL_SOURCE.relative_to(ROOT).as_posix(), "skills/run-delivery/references/config.md"]
        # It also names a binding, but the one in the base-move fixture it builds, never this repository's.
        fixture = {".agents/orchestration.json"}
        self.assertEqual(_files_named(Path(commits.__file__).read_text(encoding="utf-8")), {*read, *fixture})
        self.assertEqual(_reader(binding, read[0], "tests.test_run_delivery_tool_commits"),
                         {"paths": read, "checks": ["tests.test_run_delivery_tool_commits"]})
        for changed, brought in (*(([path], True) for path in read),
                                 (["README.md", "skills/run-delivery/SKILL.md"], False),
                                 (["skills/orchestrate-work/scripts/merge_queue.py"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                self.assertEqual("tests.test_run_delivery_tool_commits" in [check["id"] for check in checks], brought)
                if brought:
                    self.assertIn({"id": "tests.test_run_delivery_tool_commits", "why": f"reads {changed[0]}"}, added)
        self.assertIn("A change to `skills/run-delivery/scripts/run_delivery.py` or to "
                      "`skills/run-delivery/references/config.md` brings `tests.test_run_delivery_tool_commits`,",
                      _section("Checks", "Later deliveries"))

    def test_the_delivery_s_setup_brings_the_fresh_clone_check(self) -> None:
        # A lead's gate whose argv only resolved in a prepared checkout broke the setup check on the base; lead-push now
        # runs a setup reader's check when the lead's own commits change what it names.
        import importlib.util
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("own_delivery_state", ROOT / STATE_TOOL)
            tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tool)
        finally:
            sys.dont_write_bytecode = previous
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        setup = [".agents/run-delivery.json", ".agents/orchestration.json", "scripts/bootstrap-test-environment.py"]
        self.assertEqual(_reader(binding, setup[0], "tests.test_own_deliveries"),
                         {"paths": setup, "checks": ["tests.test_own_deliveries"]})
        self.assertEqual(binding["prepare"], [["python3", "-B", setup[2]]])
        for changed, brought in (*(([path], True) for path in setup), (["docs/plan.md", "README.md"], False)):
            with self.subTest(changed=changed):
                checks, added = tool.resolve_selection([], binding, lambda: changed)
                self.assertEqual("tests.test_own_deliveries" in [check["id"] for check in checks], brought)
                if brought:
                    self.assertIn({"id": "tests.test_own_deliveries", "why": f"reads {changed[0]}"}, added)
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
        self.assertIn("`lead-push` runs its check with the guards when the lead's own commits change a path it names, "
                      "and publishes nothing when it fails.", text)

    def test_the_checks_section_names_the_binding_s_guards_and_readers(self) -> None:
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        selection = binding["selection"]
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
        section = text[text.index("## Checks"):text.index("## Later deliveries")]
        first, second = selection["guards"]
        self.assertIn(f"Two guards join every selection, named or not: `{first}`,", section)
        self.assertIn(f"and `{second}`.", section)
        self.assertEqual(len(selection["guards"]), 2)
        snapshot = _reader(binding, "skills/delivery-views/scripts/snapshot.py", "tests.test_delivery_views_adopter")
        notes = _reader(binding, "docs/solutions/**", "tests.test_compound_learning_corpus")
        (path,) = snapshot["paths"]
        adopter, snapshots = snapshot["checks"]
        self.assertIn(f"A change to `{path}` also brings `{adopter}` and `{snapshots}`,", section)
        (folder,) = notes["paths"]
        (corpus,) = notes["checks"]
        self.assertIn(f"A change under `{folder.removesuffix('**')}` brings `{corpus}`, which pins each note's shape.",
                      section)
        self.assertIn("The lead selects by catalogue id.", section)

    def test_the_delivery_folders_are_ignored(self) -> None:
        for path in (".orchestration/lanes/x", ".orchestration/state/state.json", ".worktrees/x", ".claude/worktrees/x"):
            done = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
            self.assertEqual(done.returncode, 0, path)


# Each way scripts/run-tests.py can report a unit as failed, and one that passes.
RUNNER_KINDS = """
import os, time, unittest

class Fails(unittest.TestCase):
    def test_fails(self):
        self.assertEqual(1, 2)

class Errors(unittest.TestCase):
    def test_errors(self):
        raise RuntimeError("boom")

class Unexpected(unittest.TestCase):
    @unittest.expectedFailure
    def test_passes_unexpectedly(self):
        pass

class Crashes(unittest.TestCase):
    def test_crashes(self):
        os._exit(9)

class Hangs(unittest.TestCase):
    def test_hangs(self):
        time.sleep(120)

class SubTests(unittest.TestCase):
    def test_sub(self):
        with self.subTest(i=1):
            self.fail("always")

class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise RuntimeError("fixture")

    def test_under_fixture(self):
        pass

class Passes(unittest.TestCase):
    def test_passes(self):
        pass
"""


class FullHealthRerunMember(unittest.TestCase):
    """The fullHealthRerun member this file gives, against the runner's own output for every kind of failure."""

    def test_each_failure_the_runner_reports_is_named_for_a_rerun_or_left_unrechecked(self) -> None:
        import re
        text = (ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8")
        member = json.loads(re.search(r"```json fullHealthRerun\n(.*?)\n```", text, re.S).group(1))
        tmp = Path(tempfile.mkdtemp(prefix="full-health-rerun-member-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "probe").mkdir()
        (tmp / "probe/__init__.py").write_text("")
        (tmp / "probe/test_kinds.py").write_text(RUNNER_KINDS)
        # The binding's own report declaration, as a catalogue entry gives it, read the way the queue reads it.
        binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        declared = next(entry["report"] for entry in binding["selection"]["catalogue"] if "report" in entry)
        run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/run-tests.py"), "-s", "probe", "-t", ".",
                              "--workers", "2", "--unit-timeout", "5", "--failures", declared["path"]], cwd=tmp,
                             capture_output=True, text=True, timeout=120)
        out = run.stdout + run.stderr
        self.assertEqual(run.returncode, 1, out)
        sys.path.insert(0, str(ROOT / "skills/orchestrate-work/scripts"))
        try:
            import check_failures
        finally:
            sys.path.remove(str(ROOT / "skills/orchestrate-work/scripts"))
        found = check_failures.read(tmp, ".", declared)
        self.assertIn("probe.test_kinds.Fails.test_fails", [failure["id"] for failure in found.get("failures") or []],
                      found)
        named = [match.group(1) for match in re.finditer(member["failurePattern"], out)]
        self.assertEqual(sorted(named), ["probe.test_kinds.Errors.test_errors", "probe.test_kinds.Fails.test_fails",
                                         "probe.test_kinds.Unexpected.test_passes_unexpectedly"], out)
        # Each failure line the runner prints is either named for a rerun or matched as unrechecked, line by line.
        lines = re.findall(r"(?m)^(?:FAIL|ERROR|UNEXPECTED SUCCESS|CRASHED|TIMED OUT): .*$", out)
        self.assertEqual(len(lines), 7, out)
        unrechecked = [line for line in lines if re.search(member["unrecheckedPattern"], line)]
        self.assertEqual(len(unrechecked), 4, out)
        for line in lines:
            with self.subTest(line=line):
                self.assertTrue(re.fullmatch(member["failurePattern"].replace("(?m)", ""), line)
                                or line in unrechecked, line)
                self.assertFalse(re.fullmatch(member["failurePattern"].replace("(?m)", ""), line) and line in unrechecked,
                                 f"named and unrechecked at once: {line}")
        # The member's argv, its interpreter this one since the probe has no .venv: a test that ran is matched, and
        # the named failures fail again.
        rerun = lambda tests: subprocess.run(
            [sys.executable, *[arg for element in member["argv"][1:]
                               for arg in (tests if element == "{tests}" else [element])]],
            cwd=tmp, capture_output=True, text=True, timeout=60)
        passed = rerun(["probe.test_kinds.Passes.test_passes"])
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
        self.assertRegex(passed.stdout + passed.stderr, member["ranPattern"])
        self.assertNotEqual(rerun(named).returncode, 0)


class ListedChecks(unittest.TestCase):
    """The checks that list their files, held to what the list is for: each file it needs, and no more that moves."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.binding = json.loads((ROOT / ".agents/orchestration.json").read_text(encoding="utf-8"))
        cls.queue = _generation_module("own_merge_queue", QUEUE)
        cls.tracked = _git(ROOT, "ls-files", "-z").split("\0")[:-1]

    def test_the_slowest_checks_list_their_files_and_run_in_full_health(self) -> None:
        listed = _listed(self.binding)
        self.assertEqual(tuple(sorted(listed)), LISTED_CHECKS)
        self.assertEqual([name for name, entry in listed.items() if entry.get("inFullHealth") is not True], [])
        for name, entry in listed.items():
            self.assertEqual(entry["files"], sorted(set(entry["files"])), f"{name}'s list is sorted, each pattern once")
        self.assertEqual(self.queue.binding_errors(self.binding), [])

    def test_each_list_holds_what_the_preparation_reads(self) -> None:
        # prepare runs with the listed files too. A missing licence file only warns in the install today, and a later
        # setuptools refuses it, which no run would show until then.
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        reads = [self.binding["prepare"][0][-1], ".python-version", "pyproject.toml", "package.json", "package-lock.json",
                 "agent_skills/__init__.py", *project["license-files"]]
        for name, entry in _listed(self.binding).items():
            self.assertEqual([path for path in reads if not self.queue.matches_any(path, entry["files"])], [], name)

    def test_a_base_move_reruns_the_slowest_check_only_when_it_touches_what_the_check_reads(self) -> None:
        files = _listed(self.binding)["tests.test_run_delivery"]["files"]
        moved = lambda paths: [path for path in paths if self.queue.matches_any(path, files)]
        self.assertEqual(moved(MOVES_IT_NEVER_READ), [])
        self.assertEqual(moved(MOVES_IT_READS), list(MOVES_IT_READS))

    def test_no_list_holds_what_nearly_every_merge_moves(self) -> None:
        # Another delivery's setup, plan or review, a learning note, or a test module the check doesn't import.
        others = [".agents/deliveries/V26-9999.json", "docs/plans/another/plan.md", "docs/plans/another/plan.lane-brief.md",
                  "docs/solutions/another/note.md", "docs/own-deliveries.md", "tests/test_brand_new.py",
                  "scripts/release_channel.py", "hosted/delivery-viewer/src/index.ts"]
        for name, entry in _listed(self.binding).items():
            with self.subTest(name):
                own = f"{name.replace('.', '/')}.py"
                needed = [own, "scripts/run-tests.py", "skills/run-delivery/scripts/run_delivery.py"]
                self.assertEqual([path for path in [*others, *needed] if self.queue.matches_any(path, entry["files"])], needed)

    def test_each_slow_check_without_a_list_has_its_reason_in_the_docs(self) -> None:
        section = _section("Checks", "Later deliveries")
        said = section[section.index("Each other check that usually takes over 100 seconds"):
                       section.index("A test that comes to need another file")]
        for name in SLOW_UNLISTED:
            with self.subTest(name):
                self.assertIn(f"`{name}`", said)
                self.assertNotIn(name, _listed(self.binding))

    def test_a_listed_pattern_that_matches_no_file_is_printed(self) -> None:
        # A list may name a file before the change that adds it lands, so this only says so, for whoever runs it.
        _print_unmatched(self.binding, self.tracked, self.queue.matches_any, sys.stderr)

    def test_a_pattern_that_matches_no_file_yet_prints_one_line_and_fails_nothing(self) -> None:
        # The test above, run on the committed list with one more pattern in it.
        case = type(self)("test_a_listed_pattern_that_matches_no_file_is_printed")
        case.binding = json.loads(json.dumps(self.binding))
        _listed(case.binding)["tests.test_run_delivery"]["files"].append("no/such/**")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            case.debug()  # raises what the test would fail with
        lines = said.getvalue().splitlines()
        self.assertIn("tests.test_run_delivery lists no/such/**, which matches no tracked file", lines)
        self.assertEqual([line for line in lines if " lists skills/**," in line], [], "a pattern that matches is not said")

    def test_a_file_taken_out_of_the_list_fails_the_check_and_the_failure_names_it(self) -> None:
        # The committed list, on one quick test of the module, prepared by this environment rather than one of its own.
        needed = ".agents/run-delivery.json"
        case = ("tests.test_run_delivery.RunDeliveryPlanFormatTests."
                "test_this_repositorys_binding_reaches_the_registries_its_solution_note_lists")
        with tempfile.TemporaryDirectory() as temporary:
            clone = Path(os.path.realpath(temporary)) / "clone"
            _git(ROOT, "clone", "-q", "--no-hardlinks", str(ROOT), str(clone))
            said = {}
            for name in ("whole list", "one short"):
                binding = json.loads(json.dumps(self.binding))
                binding.update(prepare=[])
                entry = _listed(binding)["tests.test_run_delivery"]
                entry["argv"] = [sys.executable, "-B", "-m", "unittest", case]
                for member in ("report", "namedTests"):
                    entry.pop(member, None)
                if name == "one short":
                    entry["files"].remove(needed)
                (clone / ".agents/orchestration.json").write_text(json.dumps(binding, indent=2) + "\n", encoding="utf-8")
                _git(clone, "commit", "-qam", name)
                done = subprocess.run([sys.executable, "-B", str(ROOT / QUEUE), "--repo", str(clone), "--remote", "origin",
                                       "--base", binding["base"]["ref"], "run-checks", "--head", "HEAD", "--checks",
                                       "tests.test_run_delivery", "--sealed", "--now", "--why", "a test of one quick case"],
                                      cwd=clone, capture_output=True, text=True, timeout=300)
                self.assertTrue(done.stdout.strip(), done.stderr)
                said[name] = (json.loads(done.stdout), done.stderr)
        records, words = said["whole list"]
        self.assertEqual([(record["result"], record["sealed"]) for record in records], [("passed", True)], words)
        records, words = said["one short"]
        self.assertEqual([(record["result"], record["sealed"]) for record in records], [("failed", True)], words)
        self.assertIn("tests.test_run_delivery ran with only the files it lists", words)
        self.assertRegex(words, rf"Its output names [^.]*{needed.replace('.', '[.]')}[^.]*, which its list leaves out")

    def test_the_docs_say_how_to_extend_a_list_and_what_a_missing_file_looks_like(self) -> None:
        section = _section("Checks", "Later deliveries")
        for phrase in ("`tests.test_run_delivery`, `tests.test_run_delivery_supervisor` and `tests.test_merge_queue` "
                       "list the files they need",
                       "`<id> ran with only the files it lists`",
                       "`Its output names <path>, which its list leaves out.`",
                       "Add the path to the entry's `files` on the delivery's base",
                       "`.venv/bin/python -B -m unittest tests.test_own_deliveries.ListedChecks` prints",
                       "marked `inFullHealth`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, section)


class LeadSuite(unittest.TestCase):
    def test_the_lead_s_full_suite_is_run_with_lead_suite_and_the_budget(self) -> None:
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split())
        self.assertIn("lead-suite --at <commit> -- --budget tests/suite-budget.json", text)
        self.assertIn("appends its result, with the commit, the platform and the interpreter's version, to the flow "
                      "log's `<delivery>.suite.jsonl`. Cite that line when marking the finish line.", text)


class TrackerUpdatesAndCredentials(unittest.TestCase):
    """The document says what the switched binding does: the tracker publisher posts with LINEAR_API_KEY, and an agent
    shell gets the key the way the operator's never reaches it."""

    def test_nothing_says_linear_is_reached_only_through_the_host(self) -> None:
        text = " ".join((ROOT / "docs/own-deliveries.md").read_text(encoding="utf-8").split()).lower()
        for phrase in ("reachable only through the host", "only through the host's connector", "only through the host's tools",
                       "host-only tracker", "by this corpus's rule", "linear needs a host publisher", "host publisher",
                       "host outbox", "outbox", "the host's tools", "with those tools", "acks", "`ack`"):
            with self.subTest(phrase=phrase):
                self.assertFalse(phrase in text, phrase)

    def test_the_tracker_publisher_posts_with_the_linear_key(self) -> None:
        section = _section("Tracker updates", "Checks")
        self.assertIn("The binding names run-delivery's tracker publisher, which posts this repository's deliveries' "
                      "Linear updates and moves through Linear's API with `LINEAR_API_KEY`, with no lead action.", section)
        self.assertIn("A record a host-mode generation opened is seeded on the publisher's first run: every entry at or "
                      "below the `journalThrough` the last acknowledgement left in `published.json` is skipped, and "
                      "nothing is posted twice.", section)
        adapter = ".agent-skills/current/skills/run-delivery/adapters/tracker_linear.py"
        self.assertIn(f"python3 -B {adapter} markers --ticket <key>", section)
        self.assertTrue((ROOT / adapter).is_file(), adapter)
        # The ledger the lead reads is the one the installed publisher writes.
        tracker = _generation_module("own_tracker_publisher", PUBLISHER)
        self.assertIn(f"and records it in the ledger, `{tracker.LEDGER}` beside the record.", section)
        self.assertIn("A post Linear refuses shows in the line map's Needs you box.", section)
        self.assertIn("The binding configures no status moves, so starting, reviewing and closing a ticket stay with "
                      "people and Linear's GitHub integration.", section)

    def test_the_credentials_give_an_agent_shell_the_key_from_the_keychain(self) -> None:
        section = _section("Credentials", "Tracker updates")
        self.assertIn("`LINEAR_API_KEY`, a personal key from Linear's settings, for the tracker publisher and the tracker "
                      "snapshot.", section)
        self.assertIn("An agent's shell never sees a variable exported in the operator's terminal.", section)
        self.assertIn('security add-generic-password -a "$USER" -s LINEAR_API_KEY -w', section)
        self.assertIn('export LINEAR_API_KEY="$(security find-generic-password -a "$USER" -s LINEAR_API_KEY -w)"', section)
        self.assertIn('export GITHUB_TOKEN="$(gh auth token)"', section)
        # How the plan's doctor fix line is met here: the setup check names the variable, and this recipe sets it.
        self.assertIn("The setup check names `LINEAR_API_KEY` when it's unset, and this recipe is its fix here.", section)
        self.assertIn("Then export them from `~/.zshenv`:", section)
        # The publishing token is stored and exported the same way, so an agent's shell has it too.
        self.assertIn("security add-generic-password -s v26.hosted-delivery-publishing -a agent-skills -w", section)
        self.assertIn('export AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN="$(security find-generic-password -s '
                      'v26.hosted-delivery-publishing -a agent-skills -w 2>/dev/null)"', section)
        # The interactive-only file is named once, as what an agent's shell doesn't read.
        self.assertEqual(section.count("~/.zshrc"), 1, section)
        self.assertIn("zsh reads `~/.zshenv` for every shell, the non-interactive one an agent's tool runs included, "
                      "and `~/.zshrc` only for an interactive one.", section)


    def test_hosted_progress_says_the_recipe_supplies_the_token_and_a_running_supervisor_needs_a_restart(self) -> None:
        section = _section("Hosted progress", "Runs on the live view")
        self.assertIn("The Credentials recipe exports it from `~/.zshenv` to every shell, an agent's included, so "
                      "`lead-init` and `lead-run --resume` find it in their environment.", section)
        self.assertIn("A running supervisor cannot receive a later export: after storing or changing the token, restart "
                      "it with `lead-run --resume`.", section)
        # The old by-hand step is gone: the recipe supplies the variable.
        self.assertNotIn("supply the named variable", section)


class LeadChoosesChecksAtAcceptance(unittest.TestCase):
    """Under selection.lead the lead names a candidate's checks, or the fallback, as it accepts it; a lane names the
    checks it ran as it hands off."""

    def test_the_checks_section_says_acceptance_chooses_the_checks_or_the_full_suite(self) -> None:
        section = _section("Checks", "Later deliveries")
        self.assertIn("lead-accept <key> --checks tests.test_run_delivery,tests.test_lead_wait --reason \"<why these "
                      "cover the diff>\"", section)
        self.assertIn("`lead-accept` refuses a candidate with neither `--checks` nor `--full-suite`, and prints a "
                      "proposed `--checks`", section)
        self.assertIn("`--full-suite` accepts it on the fallback, the whole suite, as the lead's recorded decision.",
                      section)
        self.assertIn("A lane names the catalogue ids it ran with `handoff --checks`", section)
        # The selection is made at acceptance, not by a separate call to the state tool.
        self.assertNotIn(" select --subject", section)
        self.assertNotIn("With no selection the queue runs the whole suite.", section)



class HostedServiceBoundaryTests(unittest.TestCase):
    def test_service_ci_and_catalogue_keep_dependencies_in_the_service(self):
        workflow=json.loads((ROOT/'.github/workflows/hosted-delivery-viewer.yml').read_text())
        self.assertEqual(workflow['permissions'],{'contents':'read'})
        self.assertEqual(workflow['on']['push']['branches'],['main','integrate/**'])
        required=['hosted/delivery-viewer/**','hosted/protocol/**','hosted/conformance/**','skills/delivery-views/assets/**',
                  'skills/delivery-views/scripts/render.py',
                  'skills/delivery-views/references/hosted-snapshot.schema.json',
                  'skills/delivery-views/references/hosted-program-snapshot.schema.json',
                  'tests/fixtures/delivery-views/hosted/**','.nvmrc','.github/workflows/hosted-delivery-viewer.yml']
        for event in ('push','pull_request'):
            self.assertEqual(workflow['on'][event]['paths'],required)
        # Four parallel jobs, each inside the 30-minute job timeout: the fast checks, the Worker's slow tier, the
        # portable server's slow tier, and the container built from an extracted bundle.
        jobs=workflow['jobs']
        self.assertEqual(list(jobs),['fast','worker-slow','node-slow','container'])
        install='npm ci --ignore-scripts --no-audit --no-fund --engine-strict'
        expected_commands={
            'fast':[install,'npm run typecheck','npm run build','npm test','npm run test:node',
                    'npx playwright install --with-deps chromium webkit','npm run test:browser',
                    'node test/conformance/check.mjs','node test/conformance/bundle.mjs'],
            'worker-slow':[install,'npm run build','node test/conformance/check.mjs --slow'],
            'node-slow':[install,'npm run build:node','node test/conformance/check-node.mjs --slow'],
            'container':['node test/conformance/container.mjs'],
        }
        for name,job in jobs.items():
            with self.subTest(job=name):
                self.assertEqual(job['timeout-minutes'],30)
                self.assertEqual(job['runs-on'],'ubuntu-latest')
                for field in ('if','continue-on-error','needs'):self.assertNotIn(field,job)
                for step in job['steps']:
                    self.assertNotIn('continue-on-error',step)
                    if step.get('uses','').startswith('actions/upload-artifact@'):
                        self.assertEqual(step.get('if'),'always()')
                    else:self.assertNotIn('if',step)
                self.assertEqual(job['defaults']['run']['working-directory'],'hosted/delivery-viewer')
                self.assertEqual(job['env'],{'WRANGLER_SEND_METRICS':'false','CI':'true'})
                self.assertEqual([step['with']['node-version-file'] for step in job['steps'] if step.get('uses','').startswith('actions/setup-node@')],['.nvmrc'])
                self.assertEqual([step['run'] for step in job['steps'] if 'run' in step],expected_commands[name])
        commands=expected_commands['fast']
        self.assertNotIn('deploy',' '.join(sum(expected_commands.values(),[])))
        binding=json.loads((ROOT/'.agents/orchestration.json').read_text())
        rows={entry['id']:entry for entry in binding['selection']['catalogue']}
        for key in SERVICE_IDS:self.assertEqual(rows[key]['cwd'],'hosted/delivery-viewer')
        # The browser install keeps the machine's other Playwright browsers: a shared machine runs more than one.
        expected=[install.split(),['npm','run','typecheck'],['npm','run','build'],
                  ['npm','test'],['env','PLAYWRIGHT_SKIP_BROWSER_GC=1','npx','playwright','install','chromium','webkit'],['npm','run','test:browser'],
                  ['node','test/conformance/check.mjs'],['npm','run','test:node'],['node','test/conformance/bundle.mjs']]
        for key,argv in zip(SERVICE_IDS,expected,strict=True):self.assertEqual(rows[key]['argv'],argv,key)
        # Every field of a hosted row is pinned, so a hand-built restore can't change a timeout or add a field unnoticed.
        for key in SERVICE_IDS:
            self.assertEqual(sorted(rows[key]),['argv','cwd','id','prerequisites','reasons','timeoutSeconds'],key)
            self.assertEqual(rows[key]['timeoutSeconds'],1200,key)
            self.assertTrue(rows[key]['reasons'] and all(isinstance(reason,str) and reason for reason in rows[key]['reasons']),key)
        # The integration recipe inserts by canonical order, so the binding's own Python checks stay sorted.
        python_ids=[entry['id'] for entry in binding['selection']['catalogue'] if entry['id'].startswith('tests.')]
        self.assertEqual(python_ids,sorted(python_ids))
        self.assertEqual(rows['hosted.typecheck']['prerequisites'],['hosted.install'])
        self.assertEqual(rows['hosted.build']['prerequisites'],['hosted.install'])
        self.assertEqual(rows['hosted.test']['prerequisites'],['hosted.install'])
        self.assertEqual(rows['hosted.install']['prerequisites'],[])
        self.assertEqual(rows['hosted.browser-install']['prerequisites'],['hosted.install'])
        self.assertEqual(rows['hosted.browser']['prerequisites'],['hosted.build','hosted.browser-install'])
        # The conformance check runs the built Worker and builds its planted-failure copies from the generated sources.
        self.assertEqual(rows['hosted.conformance']['prerequisites'],['hosted.build'])
        self.assertEqual(rows['hosted.node-test']['prerequisites'],['hosted.install'])
        # The bundle check installs and builds inside its own extraction, so it needs nothing from this checkout's.
        self.assertEqual(rows['hosted.conformance-node']['prerequisites'],[])
        # The real-publisher test imports the corpus publisher, so its transport and origin rules bring the service checks.
        for path in (*required,'skills/delivery-views/scripts/hosted.py','skills/delivery-views/scripts/views_common.py'):
            matched=[entry for entry in binding['selection']['readers'] if path in entry['paths']]
            self.assertTrue(any(entry['checks']==list(SERVICE_IDS) for entry in matched),path)
        root=json.loads((ROOT/'package.json').read_text())
        self.assertNotIn('wrangler',root.get('devDependencies',{}))
        self.assertNotIn('playwright',root.get('devDependencies',{}))

    def test_browser_check_runs_chromium_against_both_servers(self):
        # hosted.browser and the fast job run `npm run test:browser`: it must reach the portable server and the
        # real-publisher spec, which skips itself against the Worker.
        scripts=json.loads((ROOT/'hosted/delivery-viewer/package.json').read_text())['scripts']
        self.assertEqual(scripts['test:browser'],
                         'npm run build && npm run build:node && playwright test && playwright test -c playwright.node.config.ts')

    @unittest.skipUnless(shutil.which('node'),'needs Node')
    def test_container_check_without_docker_is_unavailable_not_passed(self):
        with tempfile.TemporaryDirectory() as empty:
            done=subprocess.run([shutil.which('node'),'test/conformance/container.mjs'],cwd=ROOT/'hosted/delivery-viewer',
                                env={'PATH':empty,'HOME':empty},capture_output=True,text=True,timeout=60)
        self.assertEqual(done.returncode,3,done.stderr)
        self.assertIn('the container check is unavailable',done.stderr)
        self.assertIn('(not passed)',done.stderr)
        self.assertEqual(done.stdout,'')

    def test_service_readers_resolve_dependencies_without_loading_service_for_other_changes(self):
        tool=_generation_module('hosted_selection',STATE_TOOL)
        binding=json.loads((ROOT/'.agents/orchestration.json').read_text())
        for changed in ('hosted/delivery-viewer/src/worker.ts','skills/delivery-views/assets/line-map.js',
                        'hosted/protocol/hosted-delivery-api-1.md','hosted/conformance/suite.mjs',
                        'skills/delivery-views/scripts/hosted.py','skills/delivery-views/scripts/views_common.py',
                        'skills/delivery-views/scripts/render.py',
                        'skills/delivery-views/references/hosted-snapshot.schema.json',
                        'skills/delivery-views/references/hosted-program-snapshot.schema.json',
                        'tests/fixtures/delivery-views/hosted/valid-plan-review.json',
                        '.github/workflows/hosted-delivery-viewer.yml','docs/own-deliveries.md'):
            with self.subTest(changed=changed):
                checks,_=tool.resolve_selection([],binding,lambda:[changed])
                ids={row['id'] for row in checks}
                self.assertEqual(set(SERVICE_IDS).issubset(ids),changed!='docs/own-deliveries.md')
                for row in checks:self.assertLessEqual(set(row['prerequisites']),ids)

    def test_a_change_to_a_file_one_hosted_check_reads_brings_the_checks_that_read_it_and_no_other(self):
        tool=_generation_module('hosted_selection',STATE_TOOL)
        binding=json.loads((ROOT/'.agents/orchestration.json').read_text())
        needs={row['id']:row['prerequisites'] for row in binding['selection']['catalogue']}
        def with_prerequisites(ids):
            found=set(ids)
            while more:={need for key in found for need in needs[key]}-found:found|=more
            return found
        for path in sorted({path for paths in HOSTED_READS.values() for path in paths}):
            with self.subTest(path=path):
                self.assertTrue((ROOT/path).is_file())
                checks,added=tool.resolve_selection([],binding,lambda:[path])
                read=[key for key,paths in HOSTED_READS.items() if path in paths]
                self.assertEqual({row['id'] for row in checks} & set(SERVICE_IDS),with_prerequisites(read))
                for key in read:self.assertIn({'id':key,'why':f'reads {path}'},added)
        self.assertIn('scripts/cut-release.py',HOSTED_READS['hosted.conformance-node'])

    def test_each_file_a_hosted_source_names_outside_the_service_brings_the_checks_that_run_the_source(self):
        # A new import or fixture outside the service's folders, named whole in its source, needs a reader of each check
        # that runs that source; a source no one check runs needs any. A path built from parts, or read by a program the
        # source starts, shows only when the check runs without it.
        queue=_generation_module('hosted_queue',QUEUE)
        binding=json.loads((ROOT/'.agents/orchestration.json').read_text())
        readers=[entry for entry in binding['selection']['readers'] if entry['checks'][0].startswith('hosted.')]
        def brought(path):
            return {key for entry in readers if queue.matches_any(path,entry['paths']) for key in entry['checks']}
        runs=((r'test/browser/.*[.]ts','hosted.browser'),(r'test/node/[^/]*[.]test[.]ts','hosted.node-test'),
              (r'test/[^/]*[.]test[.]ts','hosted.test'),(r'test/conformance/bundle[.]mjs','hosted.conformance-node'))
        named,missing=set(),[]
        for source in _git(ROOT,'ls-files','--','hosted').splitlines():
            if not source.endswith(('.ts','.mjs','.js','.py')):continue
            for match in re.finditer(r"""(\b(?:from|import)\s*\(?\s*)?["'`](?:\.\./)*((?:skills|tests|scripts|agent_skills)/[\w./-]+)["'`]""",
                                     (ROOT/source).read_text(encoding='utf-8')):
                imported,path=match.groups()
                if not (ROOT/path).is_file():continue
                needs={key for pattern,key in runs if re.fullmatch('hosted/delivery-viewer/'+pattern,source)}
                if imported and source.endswith('.ts'):needs.add('hosted.typecheck')
                named.add((source.rsplit('/',1)[-1],path))
                found=brought(path)
                if needs-found or not found:missing.append((source,path,sorted(needs-found)))
        for source,path in (('bundle.mjs','scripts/cut-release.py'),
                            ('viewer.test.ts','tests/delivery_views_page/machine-hosted.json'),
                            ('program-hub.spec.ts','tests/delivery_views_page/program-fixtures.mjs')):
            self.assertIn((source,path),named)
        self.assertEqual(missing,[])

    def test_integration_recipe_carries_only_named_checks_and_refuses_collisions(self):
        import copy
        text=(ROOT/'docs/own-deliveries.md').read_text()
        self.assertIn("PYTHONOPTIMIZE=0 python3 - <<'PY'",text)
        start=text.index('python3 - <<\'PY\'\n',text.index('Preserve only the reviewed hosted check additions'))
        recipe=text[start+len('python3 - <<\'PY\'\n'):text.index('\nPY\n',start)]
        source=json.loads((ROOT/'.agents/orchestration.json').read_text())
        source['selection']['catalogue'].sort(key=lambda row:
            (row['id'] in SERVICE_IDS,SERVICE_IDS.index(row['id'])
             if row['id'] in SERVICE_IDS else row['id']))
        allowed=['tests.test_delivery_views_hosted','tests.test_delivery_views_hosted_projection',
                 'tests.test_run_delivery_hosted',*SERVICE_IDS]
        target=copy.deepcopy(source)
        target['base']={'remote':'standing','ref':'standing-main'}
        target['prepare']=[['standing-only']]
        target['selection']['catalogue']=[r for r in target['selection']['catalogue'] if r['id'] not in allowed]
        reader=_reader(target,'hosted/delivery-viewer/**','hosted.install')
        target['selection']['readers'].remove(reader)
        for mode in ('add','already-identical','target-extension','partial-target','target-python-order','target-service-order','collision','reader-collision','missing-reader','not-restored','missing-source-check','duplicate-source-check'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'.agents/orchestration.json';path.parent.mkdir()
                old=copy.deepcopy(target);candidate=copy.deepcopy(source)
                if mode=='partial-target':
                    old['selection']['catalogue']=[r for r in old['selection']['catalogue'] if r['id']<allowed[2]]
                    old['selection']['catalogue'].extend(copy.deepcopy(next(r for r in source['selection']['catalogue'] if r['id']==key))
                                                        for key in (SERVICE_IDS[0],SERVICE_IDS[2],SERVICE_IDS[4],SERVICE_IDS[5]))
                if mode=='target-python-order':old['selection']['catalogue'][:2]=reversed(old['selection']['catalogue'][:2])
                if mode=='target-service-order':
                    old['selection']['catalogue'].extend(copy.deepcopy(next(r for r in source['selection']['catalogue'] if r['id']==key))
                                                        for key in reversed(SERVICE_IDS[:2]))
                if mode in ('already-identical','collision'):
                    row=copy.deepcopy(next(r for r in source['selection']['catalogue'] if r['id']==allowed[0]))
                    if mode=='collision':row['argv']=['unreviewed']
                    at=next((i for i,r in enumerate(old['selection']['catalogue']) if r['id']>row['id']),len(old['selection']['catalogue']))
                    old['selection']['catalogue'].insert(at,row)
                if mode=='target-extension':
                    row=copy.deepcopy(old['selection']['catalogue'][0])
                    row['id']='tests.test_delivery_views_hosted_extra'
                    at=next(i for i,r in enumerate(old['selection']['catalogue']) if r['id']>row['id'])
                    old['selection']['catalogue'].insert(at,row)
                if mode=='reader-collision':old['selection']['readers'].append({**reader,'checks':['unreviewed']})
                if mode=='missing-reader':candidate['selection']['readers'].remove(reader)
                if mode=='missing-source-check':
                    candidate['selection']['catalogue']=[r for r in candidate['selection']['catalogue'] if r['id']!='hosted.test']
                if mode=='duplicate-source-check':
                    candidate['selection']['catalogue'].append(copy.deepcopy(next(r for r in candidate['selection']['catalogue'] if r['id']=='hosted.test')))
                written=copy.deepcopy(old)
                if mode=='not-restored':written['merge']=['branch-specific']
                path.write_text(json.dumps(written,indent=2)+'\n');before=path.read_bytes()
                answers={'origin/main:.agents/orchestration.json':old,
                         'origin/integrate/<name>:.agents/orchestration.json':candidate}
                prefix='import subprocess,json\nanswers='+repr(answers)+'\nsubprocess.check_output=lambda args:json.dumps(answers[args[2]]).encode()\n'
                done=subprocess.run([sys.executable,'-B','-c',prefix+recipe],cwd=directory,
                                    env={**os.environ,'PYTHONOPTIMIZE':'0'},capture_output=True,text=True,timeout=10)
                if mode not in ('add','already-identical','target-extension','partial-target'):
                    self.assertNotEqual(done.returncode,0,mode)
                    self.assertIn('AssertionError',done.stderr)
                    self.assertEqual(path.read_bytes(),before)
                    continue
                self.assertEqual(done.returncode,0,done.stderr)
                merged=json.loads(path.read_text())
                expected=sorted({r['id'] for r in old['selection']['catalogue'] if r['id'].startswith('tests.')} |
                                {key for key in allowed if key.startswith('tests.')})
                self.assertEqual([r['id'] for r in merged['selection']['catalogue']],[*expected,*SERVICE_IDS])
                self.assertEqual([r['id'] for r in merged['selection']['catalogue'] if r['id'] in allowed],allowed)
                self.assertEqual(merged['selection']['readers'],[*old['selection']['readers'],reader])
                old_ids={r['id'] for r in old['selection']['catalogue']}
                self.assertEqual([r for r in merged['selection']['catalogue'] if r['id'] in old_ids],old['selection']['catalogue'])
                merged['selection']['catalogue']=old['selection']['catalogue']
                merged['selection']['readers']=old['selection']['readers']
                self.assertEqual(merged,old)

    def test_nonsecret_production_config_is_exact_and_live_proof_stays_separate(self):
        config=json.loads((ROOT/'hosted/delivery-viewer/wrangler.jsonc').read_text())
        self.assertEqual(config['routes'],[{'pattern':'deliveries.v26technologies.com','custom_domain':True}])
        self.assertFalse(config['workers_dev']);self.assertFalse(config['preview_urls'])
        self.assertFalse(config['observability']['enabled'])
        self.assertNotIn('vars',config)
        doc=(ROOT/'docs/hosted-deliveries.md').read_text()
        for phrase in ('Published candidate','Exact deployed bytes','No live proof is claimed',
                       'npx wrangler secret put PUBLISHERS','npx wrangler deploy',
                       'same commit','two repositories','disconnect','catch-up'):
            self.assertIn(phrase,doc)


if __name__ == "__main__":
    unittest.main()
