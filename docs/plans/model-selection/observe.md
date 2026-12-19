---
title: Observe model use - Plan
type: feat
date: 2026-12-19
topic: model-selection-observe
reviewSlug: model-selection-observe
execution: code
status: proposed
---

# Observe model use - Plan

## Goal

Deliver step 1 of the [approved program](plan.md) on `integrate/model-selection`. Keep dispatch inherited. The program's evidence boundaries, exclusions, approvals and acceptance criteria apply throughout.

## Scope

Ship one small standard-library helper with `compound-delivery-kernel`, available in every profile selecting that skill. The calling agent records an assignment at entry for an existing session or at each native launch attempt, then records a receipt when known. Cover standalone work, plan and delivery reviews, lane sessions, subagent lanes, and existing exploration. Put instructions at the corresponding skill and generated prompt boundaries. A missing observation must never change a verdict or trigger a retry.

Keep a separate versioned local record under the git common directory, private to this clone, outside candidate trees, review results, journals, published snapshots and the frozen run-event grammar. Use opaque generated assignment and attempt IDs, with parent, subject, stage, role, timestamps and optional run, delivery, story, lane, review slug, round, lens and candidate identities where applicable. Allocate IDs before launch and pass only the needed correlation identifiers. Use the originating checkout's recorder for results from a separate clone. One writer per attempt, the invoking agent. Atomic creation and updates, duplicate identical receipts are harmless, conflicting receipts are flagged and excluded. Preserve interrupted starts. A new attempt links its predecessor. Do not infer a launch from a prepared brief.

Keep these facts distinct for both model and effort.

| Fact | Meaning |
| --- | --- |
| Requested | Policy version and digest, posture, class floor and preference, capability requirements, effort preference and reason codes, or no request. |
| Selected | Host, launch surface, binding digest and actual arguments requested from the host, including omitted fields, substitution or refusal. |
| Observed | Host-confirmed identity and effort when exposed, with source. Preserve discrepancies. Record agent reports separately and leave unavailable fields unknown. |
| Outcome | Completion, interruption or refusal, elapsed time and host-metered usage or cost with unit and coverage if exposed. |

Use bounded typed fields, allowlisted identifiers and reason codes. Exclude prompts, tool output, arbitrary environment values, credentials and hidden reasoning. Limit local access to the owner, reject unsafe paths, support explicit purge and expire completed records after 30 days on the next write. Provide list, inspect and export by subject, with missing coverage and pending receipts visible. Keep historical prose untouched. Without an attempt record report no evidence. Compare expected versus recorded assignments only where an independent manifest exists.

**Done when** an installed adopter can inspect a plan round without a run, a lane with multiple stories and an interrupted explorer. A fake host traces exactly the same launch arguments and count as before, including when the recorder fails. Follow the comparison through acquisition and reduction for both a clean result and one with a known finding. Separately fail the start write and the receipt write. Require the inherited launch trace, identical findings and identical concrete verdict in each case. Supply a confirmed pairing alongside unique forbidden markers in raw output and extra fields. Assert the pairing and source survive in both stored bytes and subject export, check the exact allowed fields and exclude every marker.

Concurrent worktrees cannot overwrite each other's receipts. Legacy review reduction, old runs and archives remain readable.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4286, V26-4287 | `skills/compound-delivery-kernel/`, `tests/test_workflow_observation.py`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `skills/execute-work/`, `skills/plan-work/`, `skills/diagnose-work/`, `skills/compound-learning/`, `skills/obtain-review/`, `skills/orchestrate-work/`, `skills/run-delivery/`, `tests/test_runless_reviews.py`, `tests/test_run_event_emission_corpus.py`, `tests/test_round_brief_template_corpus.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json` |

## Stories

### V26-4286. Record and inspect private model assignment receipts across worktrees

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/compound-delivery-kernel/`, `tests/test_workflow_observation.py`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Update the exact core inventory in `tests/test_registry.py` and run it. In `test_workflow_observation.py` supply a host-confirmed model without effort and a conflicting agent report with effort. Check the exact host identity, source, unknown host effort and separate report in storage and export. Reverse the missing field and verify both sources again.

Handle retries, interrupted attempts, expiry, purge and export without leaking raw data. Include tests with passing controls, failure injection and regression cases for this part of the scope.

### V26-4287. Record inherited sessions and reviewer launches without changing outcomes

Lane 1, tier 1, after V26-4286. Characterization-first. Files: `skills/execute-work/`, `skills/plan-work/`, `skills/diagnose-work/`, `skills/compound-learning/`, `skills/obtain-review/`, `skills/orchestrate-work/`, `skills/run-delivery/`, `tests/test_runless_reviews.py`, `tests/test_run_event_emission_corpus.py`, `tests/test_round_brief_template_corpus.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Preserve verdicts, findings and launch traces when recording fails, including runless reviews. In `test_run_delivery.py` check installed dispatch instructions and generated handoff for start and receipt obligations. Drive the host transcript from that boundary. Assert matching start before launch, completed receipt after success, each injected failure actually firing in its own comparison and pending start after receipt failure. Require a unique valid observation ID in local inspection and known review evidence in both acquired result and reduced journal with that ID absent from both. Pin the installed instruction excluding private fields from evidence. Prove the integrated behavior through the installed archive and check every related scope example.

## Shared resources and sensors

One lane serializes generated profile and provenance changes. Use private environments, temporary git common directories and separate dynamic ports per lens. The lead serializes live account exercises through confirmed completion. Each story owns the affected catalog, profile inventories and provenance entries and uses the provenance writer. Extend existing modules. Run test_workflow_observation, test_runless_reviews, test_run_event_emission_corpus and every affected module in full, registry and provenance checks, and the installed product smoke tests. Refresh ownership and diff-based selection on base movement. The program's sensor table assigns additional literal and inventory pins. Run the full budgeted suite before tagging.

## Out of scope

Other program steps, changes to existing review authority, new providers, hosted disclosure and automatic changes to defaults.

## Finish line

- Handle retries, interrupted attempts, expiry, purge and export without leaking raw data.
- Preserve verdicts, findings and launch traces when recording fails, including runless reviews.
- Both stories land with aligned correctness and testing review and their required checks at the accepted candidates.
- The integration branch preserves the preceding work and the program's compatibility boundaries.

## Approval handoffs

The operator approved the program and end-to-end integration delivery on 2026-12-19. Apply existing release qualification and the program's separate paid-pilot limits. Plan review runs without a round bound. Agent alignment and operator approval are recorded separately.
