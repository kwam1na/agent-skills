#!/usr/bin/env python3
"""Mutation sensors for the v1 metadata-only registry."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from corpus_copy import copy_corpus


ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "validate-registry.py"


def run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VALIDATOR), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def with_copy(mutator) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as temporary:
        copied = Path(temporary) / "corpus"
        copy_corpus(copied)
        mutator(copied)
        return run(copied)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def test_missing_provenance_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "provenance.lock.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["entries"] = document["entries"][1:]
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("missing provenance record for skill: bootstrap-agent-harness" in result.stdout, result.stdout)
    print("verified rejection: missing provenance")


def test_unknown_profile_member_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "profiles" / "core.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["members"].append("not-a-shipped-skill")
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("unknown profile member: core -> not-a-shipped-skill" in result.stdout, result.stdout)
    print("verified rejection: unknown profile member")


def test_missing_ownership_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "provenance.lock.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["entries"][0].pop("owner", None)
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("missing ownership: bootstrap-agent-harness" in result.stdout, result.stdout)
    print("verified rejection: missing ownership")


def test_non_releasable_inventory_cannot_be_selected() -> None:
    fixture = "retained-inventory-fixture"

    def mutate(root: Path) -> None:
        body = (
            "---\n"
            f"name: {fixture}\n"
            "description: Synthetic retained inventory used as a selection control.\n"
            "---\n"
            "\n"
            "# Retained Inventory Fixture\n"
            "\n"
            "Retained inventory that no profile may select.\n"
        )
        skill_path = root / "skills" / fixture / "SKILL.md"
        skill_path.parent.mkdir(parents=True)
        skill_path.write_text(body, encoding="utf-8")
        output = f"skills/{fixture}/SKILL.md"

        catalog_path = root / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        catalog["skills"].append({
            "dependencies": [],
            "externalTools": [],
            "hosts": ["claude-code", "codex"],
            "id": fixture,
            "path": output,
            "profiles": ["linear"],
            "provenanceId": fixture,
        })
        catalog["skills"].sort(key=lambda skill: skill["id"])
        write_json(catalog_path, catalog)

        provenance_path = root / "provenance.lock.json"
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        provenance["entries"].append({
            "classification": "retained-overlay",
            "distribution": "source-only",
            "id": fixture,
            "license": "LicenseRef-Athena-internal",
            "modification": {
                "reason": "Synthetic retained inventory for the selection control.",
                "status": "independently-authored",
            },
            "outputs": [{
                "path": output,
                "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            }],
            "owner": "agent-skills-corpus",
            "source": {
                "kind": "independent-origin",
                "ownerApproval": {
                    "owner": "agent-skills-corpus",
                    "reference": "registry-selection-control",
                },
                "rationale": "Selection control authored for this sensor only.",
            },
        })
        provenance["entries"].sort(key=lambda entry: entry["id"])
        write_json(provenance_path, provenance)

        profile_path = root / "profiles" / "linear.json"
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        profile["members"] = sorted([*profile["members"], fixture])
        profile["expectedFiles"] = sorted([*profile["expectedFiles"], output])
        write_json(profile_path, profile)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require(f"non-releasable profile member: linear -> {fixture}" in result.stdout, result.stdout)
    print("verified rejection: non-releasable inventory member")


def test_provenance_ordering_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "provenance.lock.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["entries"].reverse()
        next(
            entry
            for entry in document["entries"]
            if entry["id"] == "execute-linear-ticket"
        )["outputs"].reverse()
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("provenance entries are not sorted by id" in result.stdout, result.stdout)
    require("provenance outputs are not sorted by path: execute-linear-ticket" in result.stdout, result.stdout)
    print("verified rejection: provenance ordering")


def test_catalog_cannot_duplicate_provenance_classification() -> None:
    def mutate(root: Path) -> None:
        path = root / "catalog.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["skills"][0]["classification"] = "optional-guidance"
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("catalog duplicates provenance classification: bootstrap-agent-harness" in result.stdout, result.stdout)
    print("verified rejection: duplicated catalog classification")


def test_reordered_object_keys_reject() -> None:
    def mutate(root: Path) -> None:
        path = root / "catalog.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        write_json(path, {
            "skills": document["skills"],
            "schemaVersion": document["schemaVersion"],
        })

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("noncanonical serialization: catalog.json" in result.stdout, result.stdout)
    print("verified rejection: reordered object keys")


def test_core_profile_is_exact_and_deterministic() -> None:
    first = run(ROOT, "--profile", "core")
    second = run(ROOT, "--profile", "core")
    require(first.returncode == 0, first.stdout)
    require(first.stdout == second.stdout, "profile resolution is not deterministic")
    require(json.loads(first.stdout) == {
        "files": [
            "skills/compound-delivery-kernel/SKILL.md",
            "skills/compound-delivery-kernel/references/model-policy.md",
            "skills/compound-delivery-kernel/scripts/delivery_strategy.py",
            "skills/compound-delivery-kernel/scripts/model_comparison.py",
            "skills/compound-delivery-kernel/scripts/model_observation.py",
            "skills/compound-delivery-kernel/scripts/model_policy.py",
            "skills/compound-learning/SKILL.md",
            "skills/deliver-work/SKILL.md",
            "skills/deliver-work/agents/openai.yaml",
            "skills/deliver-work/references/capability-contract.md",
            "skills/diagnose-work/SKILL.md",
            "skills/execute-work/SKILL.md",
            "skills/execute-work/references/run-observation-contract.md",
            "skills/execute-work/scripts/report_observation.py",
            "skills/obtain-review/SKILL.md",
            "skills/obtain-review/references/round-brief-template.md",
            "skills/orchestrate-work/SKILL.md",
            "skills/orchestrate-work/references/journal-kinds.json",
            "skills/orchestrate-work/references/orchestration-guide.md",
            "skills/orchestrate-work/references/schemas.json",
            "skills/orchestrate-work/references/story.schema.json",
            "skills/orchestrate-work/references/wait-words.json",
            "skills/orchestrate-work/scripts/check_failures.py",
            "skills/orchestrate-work/scripts/collab.py",
            "skills/orchestrate-work/scripts/delivery_state.py",
            "skills/orchestrate-work/scripts/forge_budget.py",
            "skills/orchestrate-work/scripts/journal_words.py",
            "skills/orchestrate-work/scripts/machine.py",
            "skills/orchestrate-work/scripts/merge_queue.py",
            "skills/orchestrate-work/scripts/narrator.py",
            "skills/orchestrate-work/scripts/region_ownership.py",
            "skills/orchestrate-work/scripts/render_state.py",
            "skills/plan-work/SKILL.md",
            "skills/plan-work/references/plan-template.md",
            "skills/review-work/SKILL.md",
        ],
        "members": [
            "compound-delivery-kernel",
            "compound-learning",
            "deliver-work",
            "diagnose-work",
            "execute-work",
            "obtain-review",
            "orchestrate-work",
            "plan-work",
            "review-work",
        ],
        "profile": "core",
    }, first.stdout)
    print("verified resolution: exact deterministic core profile")


def test_unmanifested_charter_rejects() -> None:
    """A charter added to the corpus but absent from the manifest must fail.

    The set-wide coverage claim is what an absent mechanism satisfies for
    free, so this plants the exact drift the claim is supposed to catch.
    """

    def mutate(root: Path) -> None:
        (root / "personas" / "smuggled.md").write_text("# Smuggled charter\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("manifest does not exactly cover the shipped charters" in result.stdout, result.stdout)
    print("verified rejection: unmanifested reviewer charter")


def test_manifested_charter_without_provenance_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "provenance.lock.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["entries"] = [e for e in document["entries"] if e["id"] != "persona-security"]
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter names no provenance record" in result.stdout, result.stdout)
    print("verified rejection: reviewer charter without provenance")


def test_host_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "security.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nRun this lens under Claude Code.\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a host binding" in result.stdout, result.stdout)
    print("verified rejection: host-bound reviewer charter")


def test_stack_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "performance.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nCheck the Rails query cache.\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a stack binding" in result.stdout, result.stdout)
    print("verified rejection: stack-bound reviewer charter")


# Each neutrality arm needs its own falsifier. Deleting one pattern from
# PERSONA_BINDING_PATTERNS must fail a named sensor here, or the host- and
# stack-neutral claim is asserted by a rule set nothing pins.


def test_model_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "coherence.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nUse gpt-4 for this lens.\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a model binding" in result.stdout, result.stdout)
    print("verified rejection: model-bound reviewer charter")


def test_tool_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "scope.md"
        path.write_text(path.read_text(encoding="utf-8") + "\ntools: Grep, Bash\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a tool binding" in result.stdout, result.stdout)
    print("verified rejection: tool-bound reviewer charter")


def test_frontmatter_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "product.md"
        path.write_text("---\nname: reviewer\n---\n\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a frontmatter binding" in result.stdout, result.stdout)
    print("verified rejection: frontmatter-bound reviewer charter")


def test_presentation_bound_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "feasibility.md"
        path.write_text(path.read_text(encoding="utf-8") + "\ncolor: red\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a presentation binding" in result.stdout, result.stdout)
    print("verified rejection: presentation-bound reviewer charter")


def test_second_host_alternative_is_pinned() -> None:
    """The host arm names several hosts; one sensor pins only the one it plants."""

    def mutate(root: Path) -> None:
        path = root / "personas" / "simplicity.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nRun this lens under Codex.\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a host binding" in result.stdout, result.stdout)
    print("verified rejection: second host alternative")


def test_second_stack_alternative_is_pinned() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "reliability.md"
        path.write_text(path.read_text(encoding="utf-8") + "\nCheck the Django settings module.\n", encoding="utf-8")

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("charter carries a stack binding" in result.stdout, result.stdout)
    print("verified rejection: second stack alternative")


def test_inflated_observed_source_count_rejects() -> None:
    """The adjudication declares how many source files it covers.

    Without this, an author could drop a decision row, decrement the count,
    recanonicalise and restamp the digest, and shrink the adjudication with a
    clean validation run.
    """

    def mutate(root: Path) -> None:
        path = root / "personas" / "source-adjudication.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["source"]["observedFileCount"] = document["source"]["observedFileCount"] + 1
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("decision count does not match the observed source count" in result.stdout, result.stdout)
    print("verified rejection: adjudication count disagreeing with its decisions")


def test_unadjudicated_charter_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "source-adjudication.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["adjudications"] = [
            row for row in document["adjudications"] if row["sourceFile"] != "ce-security-reviewer"
        ]
        document["source"]["observedFileCount"] = len(document["adjudications"])
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("shipped charter has no adapted source decision" in result.stdout, result.stdout)
    print("verified rejection: shipped charter with no adapted source decision")


def test_excluded_source_without_a_declared_rule_rejects() -> None:
    def mutate(root: Path) -> None:
        path = root / "personas" / "source-adjudication.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        for row in document["adjudications"]:
            if row["disposition"] == "excluded":
                row["exclusionRule"] = "because-i-said-so"
                break
        write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    require("exclusion names an undeclared rule" in result.stdout, result.stdout)
    print("verified rejection: exclusion without a declared rule")


def test_unmodified_persona_set_is_accepted() -> None:
    """The allow side.

    Every rejection above is also satisfied by a validator that rejects
    everything. This pins that the shipped set, untouched, passes — so the
    persona rules are falsifiable in both directions.
    """
    result = with_copy(lambda root: None)
    require(result.returncode == 0, result.stdout)
    payload = json.loads(result.stdout)
    require(payload["ok"] is True, result.stdout)
    require(payload["findingCount"] == 0, result.stdout)
    print("verified acceptance: unmodified reviewer charter set")


HOOK_SKILL = "orchestrate-work"


def hook_entry(name: str, **changes: object) -> dict[str, object]:
    return {"argv": ["scripts/delivery_state.py", "focus"], "event": "stop", "hosts": ["claude-code"],
            "id": f"{HOOK_SKILL}.{name}", **changes}


def add_hooks(root: Path, document: object, *, hosts: list[str] | None = None) -> None:
    """Give the copy's orchestrate-work a hooks.json, catalogued, digested and profiled like any output."""
    contents = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    output = f"skills/{HOOK_SKILL}/hooks.json"
    (root / output).write_text(contents, encoding="utf-8")
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    skill = next(skill for skill in catalog["skills"] if skill["id"] == HOOK_SKILL)
    if hosts is not None:
        skill["hosts"] = hosts
        write_json(catalog_path, catalog)
    provenance_path = root / "provenance.lock.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    entry = next(entry for entry in provenance["entries"] if entry["id"] == skill["provenanceId"])
    entry["outputs"] = sorted([*entry["outputs"], {"path": output, "sha256": hashlib.sha256(contents.encode()).hexdigest()}],
                              key=lambda item: item["path"])
    write_json(provenance_path, provenance)
    for profile_id in skill["profiles"]:
        profile_path = root / "profiles" / f"{profile_id}.json"
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        if profile.get("expectedFiles") is not None:
            profile["expectedFiles"] = sorted([*profile["expectedFiles"], output])
            write_json(profile_path, profile)


def hook_codes(result: subprocess.CompletedProcess[str]) -> list[str]:
    return sorted(finding["ruleId"] for finding in json.loads(result.stdout)["findings"]
                  if finding["ruleId"].startswith("hooks."))


def manifest_of(*entries: object) -> dict[str, object]:
    return {"hooks": list(entries), "schemaVersion": "skill-hooks/1"}


def test_a_hook_manifest_validates() -> None:
    document = manifest_of(hook_entry("may-stop"), hook_entry("orient", event="session-start",
                                                              hosts=["claude-code", "codex"]))
    result = with_copy(lambda root: add_hooks(root, document))
    require(result.returncode == 0, result.stdout)
    print("verified acceptance: a skill-hooks/1 manifest")


def test_hook_manifest_refusals_each_have_their_own_code() -> None:
    cases = {
        "schema failure": (manifest_of(hook_entry("may-stop", matcher="*")), None, ["hooks.schema"]),
        "duplicate id across the profile": (manifest_of(hook_entry("may-stop"), hook_entry("may-stop")), None,
                                            ["hooks.duplicate_id"] * 5),
        "unknown event": (manifest_of(hook_entry("may-stop", event="pre-tool-use")), None, ["hooks.event"]),
        "host outside the skill's hosts": (manifest_of(hook_entry("may-stop", hosts=["codex"])), ["claude-code"],
                                           ["hooks.host"]),
        "unknown host": (manifest_of(hook_entry("may-stop", hosts=["cursor"])), None, ["hooks.host"]),
        "script outside the skill": (manifest_of(hook_entry("may-stop", argv=["../run-delivery/scripts/run_delivery.py"])),
                                     None, ["hooks.argv"]),
        "script not among the outputs": (manifest_of(hook_entry("may-stop", argv=["scripts/absent.py"])), None,
                                         ["hooks.argv"]),
    }
    for name, (document, hosts, expected) in cases.items():
        result = with_copy(lambda root: add_hooks(root, document, hosts=hosts))
        require(result.returncode == 1, f"{name}: {result.stdout}")
        require(hook_codes(result) == expected, f"{name}: {hook_codes(result)} != {expected}\n{result.stdout}")
    print("verified rejection: each hook manifest refusal by its own code")


def test_each_hook_rule_must_stay_in_the_inventory() -> None:
    for rule_id in ("hooks.argv", "hooks.duplicate_id", "hooks.event", "hooks.host", "hooks.schema"):
        def mutate(root: Path, rule_id: str = rule_id) -> None:
            path = root / "validation-inventory.json"
            inventory = json.loads(path.read_text(encoding="utf-8"))
            inventory["rules"] = [rule for rule in inventory["rules"] if rule["id"] != rule_id]
            write_json(path, inventory)

        result = with_copy(mutate)
        require(result.returncode == 1, result.stdout)
        findings = json.loads(result.stdout)["findings"]
        require({"artifact": rule_id, "exitClass": "invalid-corpus", "message": "checked rule is absent from inventory",
                 "ruleId": "inventory.anti_vacuity"} in findings, result.stdout)
    print("verified rejection: a hook rule missing from the inventory")


def test_a_corpus_with_the_dispatcher_needs_the_hook_schema() -> None:
    result = with_copy(lambda root: (root / "schemas" / "skill-hooks.schema.json").unlink())
    require(result.returncode == 1, result.stdout)
    findings = json.loads(result.stdout)["findings"]
    require({"artifact": "schemas/skill-hooks.schema.json", "exitClass": "invalid-corpus",
             "message": "missing document", "ruleId": "catalog.complete"} in findings, result.stdout)
    print("verified rejection: a dispatcher-bearing corpus without the hook schema")


def test_a_retained_corpus_without_the_dispatcher_keeps_its_closure() -> None:
    # A release cut before hooks carries no dispatcher, no hook schema and no
    # hook rules, and still validates, with no hook rule checked.
    def mutate(root: Path) -> None:
        (root / "agent_skills" / "hooks.py").unlink()
        (root / "schemas" / "skill-hooks.schema.json").unlink()
        path = root / "validation-inventory.json"
        inventory = json.loads(path.read_text(encoding="utf-8"))
        inventory["rules"] = [rule for rule in inventory["rules"] if not rule["id"].startswith("hooks.")]
        write_json(path, inventory)

    result = with_copy(mutate)
    require(result.returncode == 0, result.stdout)
    require(not [rule for rule in json.loads(result.stdout)["rulesChecked"] if rule.startswith("hooks.")],
            result.stdout)
    print("verified acceptance: a retained corpus without the hook dispatcher")


def test_a_corpus_without_the_dispatcher_may_not_claim_the_hook_rules() -> None:
    # Its inventory would claim rules nobody checks, which anti-vacuity refuses.
    def mutate(root: Path) -> None:
        (root / "agent_skills" / "hooks.py").unlink()
        (root / "schemas" / "skill-hooks.schema.json").unlink()

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    findings = json.loads(result.stdout)["findings"]
    for rule_id in ("hooks.argv", "hooks.duplicate_id", "hooks.event", "hooks.host", "hooks.schema"):
        require({"artifact": rule_id, "exitClass": "invalid-corpus", "message": "inventory names an unknown rule",
                 "ruleId": "inventory.anti_vacuity"} in findings, result.stdout)
    print("verified rejection: hook rules claimed by a corpus without the dispatcher")


def test_a_corpus_without_the_dispatcher_checks_no_manifest() -> None:
    # The hook rules are not checked there, so a manifest raises none of them.
    def mutate(root: Path) -> None:
        add_hooks(root, manifest_of(hook_entry("may-stop", event="pre-tool-use")))
        (root / "agent_skills" / "hooks.py").unlink()
        (root / "schemas" / "skill-hooks.schema.json").unlink()
        path = root / "validation-inventory.json"
        inventory = json.loads(path.read_text(encoding="utf-8"))
        inventory["rules"] = [rule for rule in inventory["rules"] if not rule["id"].startswith("hooks.")]
        write_json(path, inventory)

    result = with_copy(mutate)
    require(result.returncode == 0, result.stdout)
    print("verified acceptance: no hook rule checked without the dispatcher")


def _sentence_fields(root: Path) -> list[tuple[str, object]]:
    """Every catalog `degradedBehavior` and profile `description` the source holds, by where it is."""
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    fields = [(f"catalog.json {skill['id']}", skill["degradedBehavior"])
              for skill in catalog["skills"] if "degradedBehavior" in skill]
    for path in sorted((root / "profiles").glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        if "description" in document:
            fields.append((f"profiles/{path.name}", document["description"]))
    return fields


def test_every_source_sentence_field_is_a_list() -> None:
    fields = _sentence_fields(ROOT)
    require(len(fields) >= 20, f"too few sentence fields read: {len(fields)}")
    strings = [where for where, value in fields if not isinstance(value, list)]
    require(not strings, f"still a string, not a list of sentences: {strings}")
    print("verified: every catalog degradedBehavior and profile description is a list")


def test_sentence_lists_validate_and_bad_items_reject() -> None:
    def mutate(root: Path) -> None:
        catalog_path = root / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        skills = {skill["id"]: skill for skill in catalog["skills"]}
        skills["deliver-work"]["degradedBehavior"] = " ".join(skills["deliver-work"]["degradedBehavior"])
        skills["plan-work"]["degradedBehavior"] = []
        skills["review-work"]["degradedBehavior"] = ["A sentence.", ""]
        skills["execute-work"]["degradedBehavior"] = ["A sentence. ", "Another."]
        skills["obtain-review"]["degradedBehavior"] = ["One sentence.\nTwo sentences."]
        write_json(catalog_path, catalog)
        for name, value in (("bootstrap", " ".join), ("core", lambda _: [" Leading space."]),
                            ("jira", lambda _: ["Carriage\rreturn."])):
            path = root / "profiles" / f"{name}.json"
            document = json.loads(path.read_text(encoding="utf-8"))
            document["description"] = value(document["description"])
            write_json(path, document)

    result = with_copy(mutate)
    require(result.returncode == 1, result.stdout)
    findings = {(finding["artifact"], finding["message"])
                for finding in json.loads(result.stdout)["findings"] if finding["ruleId"] == "schema.supported"}
    expected = {
        ("plan-work", "catalog degradedBehavior sentence list must not be empty"),
        ("review-work", "catalog degradedBehavior sentence 1 must not be empty"),
        ("execute-work", "catalog degradedBehavior sentence 0 has leading or trailing whitespace"),
        ("obtain-review", "catalog degradedBehavior sentence 0 holds a line break"),
        ("core", "profile description sentence 0 has leading or trailing whitespace"),
        ("jira", "profile description sentence 0 holds a line break"),
    }
    require(findings == expected, f"sentence findings differ: {sorted(findings ^ expected)}\n{result.stdout}")
    print("verified: the string and list forms validate; an empty list or a bad item rejects")


def test_two_branches_adding_sentences_to_one_entry_merge_cleanly() -> None:
    from quiet_git import quieten

    def git(repository: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "core.hooksPath=/dev/null", *args],
                              cwd=repository, capture_output=True, text=True, check=False)

    def add(repository: Path, branch: str, sentence: str, at_start: bool) -> None:
        git(repository, "checkout", "--quiet", "-b", branch, "main")
        path = repository / "catalog.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        entry = next(skill for skill in catalog["skills"] if skill["id"] == "run-delivery")
        entry["degradedBehavior"].insert(0 if at_start else len(entry["degradedBehavior"]), sentence)
        path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        git(repository, "commit", "--quiet", "-am", branch)

    with tempfile.TemporaryDirectory() as temporary:
        repository = Path(temporary)
        git(repository, "init", "--quiet", "--initial-branch=main")
        quieten(repository)
        (repository / "catalog.json").write_bytes((ROOT / "catalog.json").read_bytes())
        git(repository, "add", "catalog.json")
        git(repository, "commit", "--quiet", "-m", "base")
        add(repository, "first", "The first story's sentence.", at_start=True)
        add(repository, "second", "The second story's sentence.", at_start=False)
        merged = git(repository, "merge", "--no-edit", "first")
        require(merged.returncode == 0, f"the two sentences conflicted: {merged.stdout}{merged.stderr}")
        catalog = json.loads((repository / "catalog.json").read_text(encoding="utf-8"))
        sentences = next(skill for skill in catalog["skills"] if skill["id"] == "run-delivery")["degradedBehavior"]
        require(sentences[0] == "The first story's sentence." and sentences[-1] == "The second story's sentence.",
                f"merged list lost a sentence: {sentences[:1]} ... {sentences[-1:]}")
    print("verified: two branches adding sentences to one entry merge without a conflict")


def main() -> int:
    tests = [
        test_missing_provenance_rejects,
        test_unknown_profile_member_rejects,
        test_missing_ownership_rejects,
        test_non_releasable_inventory_cannot_be_selected,
        test_provenance_ordering_rejects,
        test_catalog_cannot_duplicate_provenance_classification,
        test_reordered_object_keys_reject,
        test_core_profile_is_exact_and_deterministic,
        test_unmanifested_charter_rejects,
        test_manifested_charter_without_provenance_rejects,
        test_host_bound_charter_rejects,
        test_stack_bound_charter_rejects,
        test_model_bound_charter_rejects,
        test_tool_bound_charter_rejects,
        test_frontmatter_bound_charter_rejects,
        test_presentation_bound_charter_rejects,
        test_second_host_alternative_is_pinned,
        test_second_stack_alternative_is_pinned,
        test_inflated_observed_source_count_rejects,
        test_unadjudicated_charter_rejects,
        test_excluded_source_without_a_declared_rule_rejects,
        test_unmodified_persona_set_is_accepted,
        test_a_hook_manifest_validates,
        test_hook_manifest_refusals_each_have_their_own_code,
        test_each_hook_rule_must_stay_in_the_inventory,
        test_a_corpus_with_the_dispatcher_needs_the_hook_schema,
        test_a_retained_corpus_without_the_dispatcher_keeps_its_closure,
        test_a_corpus_without_the_dispatcher_may_not_claim_the_hook_rules,
        test_a_corpus_without_the_dispatcher_checks_no_manifest,
        test_every_source_sentence_field_is_a_list,
        test_sentence_lists_validate_and_bad_items_reject,
        test_two_branches_adding_sentences_to_one_entry_merge_cleanly,
    ]
    for test in tests:
        test()
    print(f"ok: {len(tests)} registry mutation sensors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
