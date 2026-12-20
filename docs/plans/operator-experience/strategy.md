---
title: Choose a delivery strategy - Plan
type: feat
date: 2026-12-20
topic: operator-experience-strategy
reviewSlug: operator-experience-strategy
execution: code
status: proposed
---

# Choose a delivery strategy - Plan

## Goal

An operator sees how role requirements, authority and saved choices resolve before work runs. Leads can exchange scoped handoffs between machines.

## Scope

Deliver epic 1 of the [approved program](plan.md) on `integrate/operator-strategy`. Start from the merged model engine and the existing forge integration. Its exact scenarios, constraints, testing assignments, visual decisions, activation rules and non-goals apply to this delivery. Check V26-4250, V26-4252 for overlapping ownership and producer readiness. Use the [hardening acceptance table](plan.md#dependencies-on-workflow-hardening) to decide readiness feature by feature. A missing prerequisite holds its dependent action. It never turns an unknown into a pass.

### Coordination contract

Use the forge configured for the existing delivery workflow. Reuse the lead's authenticated forge boundary and require an explicit repository and issue, public fields and a deliberate send. Support the existing request format in [the shared thread](https://github.com/kwam1na/agent-skills/issues/743). The first line gives the kind, sender, recipient and stable request ID. Ignore prose for matching. A request is scoped to a repository, issue and ordered pair of leads. Only an authorized writer in the opposite direction can acknowledge or flag that request. Keep actual login and claimed lead visible. Distinguish an acknowledgement of timing from a later landing. Record conflicts, delivery and unreadable history separately. On an ambiguous write require a complete read of the selected destination and one exact matching message. Never resend an uncertain write. Treat a missing page, rate limit, duplicate identity or contradictory acknowledgement as uncertain. No command execution, privilege, notification relay, or release from a comment. Use a bounded local record for unresolved writes outside the checkout, never pushed.

Prove all cases in [Coordination between programs](plan.md#coordination-between-programs) with captured arguments, observable effects, the posted body and raw projections. Also race two clients on one pending item. Drop the response before and after an accepted send, then restart. Require an unresolved result with no duplicate post until proven, even when the remote accepted it but readback is delayed. Exercise the installed read path with the real selected thread. No test comments, no automatic account changes.

### Strategy contract

Extend the trusted resolver beside `model_policy.py`. Keep trusted defaults in a versioned optional configuration, with closed names, bounded choices and a provenance explanation. Use one deterministic, side-effect-free result for a lead, CLI and later dashboard. For a given grant, requested outcome, risk, role, live capability and trusted snapshot, compare all three surfaces to explicit expected fields. A candidate has no power to register configuration. Keep the existing activation, work pin and assignment protocols intact. No enabled selection on a missing policy. An invalid trusted source, unknown choice or contradictory limit has a named remedy and no new dispatch. Confirm parity for missing policy and for off, observe and select modes. Make the three autonomy levels and assurance obligations executable as decision predicates against the same candidate and target, current independent evidence and real operator grants. Exercise the [strategy scenario](plan.md#scenarios-that-must-distinguish-success-from-failure) for each value. This delivery computes decisions. Enforcement at the real admission, review and merge paths belongs to the later controls delivery.

In an installed archive compare the untouched host trace before and after rehearsal, including evidence and registry bytes. Rehearse a filter and a credit balance request. Change only the source of policy, then only the program default, delivery choice, grant, capability, assignment revision, check identity or freshness. Keep unaltered requirements and provenance visible. Reject an increased mandatory limit or permission regardless of preference order. Show an explicit uncertainty when a host cannot confirm a model, effort or notification. Freeze working examples for subsequent deliveries.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4335, V26-4336, V26-4337 | `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_run_delivery.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `skills/compound-delivery-kernel/`, `skills/plan-work/`, `tests/test_workflow_observation.py` and `tests/test_review_orchestration.py` |

## Stories

### V26-4335. Coordinate delivery leads through a shared repository thread

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_run_delivery.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Leads can read and deliberately send requests, acknowledge handoffs, raise conflicts and record landed work across machines. Carry the source author, declared program and permalink separately. Reads send nothing. Bind each reply to the selected issue, direction and request. Exclude private data, hold ambiguity after a lost response and leave workflow authority unchanged.

Use two clients, the same author on different issues, an unrelated author, missing pages, rate limits, conflicting replies and receipt loss. Inspect sent bytes and public projections. Read the real thread without posting test messages. Verify in `test_run_delivery`, `test_delivery_views_hosted_projection`, `test_release_integration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4336. Resolve operator preferences against trusted delivery policy

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/compound-delivery-kernel/`, `skills/plan-work/`, `skills/run-delivery/`, `tests/test_workflow_observation.py`, `tests/test_review_orchestration.py`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Describe intelligence, autonomy and assurance through one trusted proposal with named presets, provenance, required checks and role assignments. Inherit repository settings on an untouched installation. Repository floors, availability, grants, capability and host restrictions survive all overrides. Refuse untrusted policy changes and invalid trusted configuration. Rehearsal has no execution effects.

Exercise all three axes with a filter and a credit entry. Compare trusted and candidate-only configuration, off and observing installations, stale approvals, missing capacity and two differing eligible strategies. Verify in `test_workflow_observation`, `test_review_orchestration`, `test_core_boundary`, `test_registry`, `test_release_integration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4337. Guide operators through strategy and handoff setup

Lane 1, tier 1, after V26-4335 and V26-4336. Sensor-only. Files: `skills/compound-delivery-kernel/`, `skills/run-delivery/`, `tests/test_workflow_observation.py`, `tests/test_run_delivery.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Document adoption, inherited defaults, private setup, opt-in lead coordination and how to check readiness. Include a small runnable example for both supported hosts. A clean adopter can explain a constrained choice and find the return path for another lead. The installed proof records any unsupported capabilities and no policy is changed by reading guidance.

Follow the examples on a disposable installation. Compare default and explicit strategy output and verify a coordination read with no send. Verify in `test_workflow_observation`, `test_run_delivery`, `test_release_integration` and the installed product. Preserve executable regression evidence for each decision boundary.

## Shared resources and sensors

One lane owns the shared catalog, inventory, profiles and generated provenance updates. Use the provenance writer. Extend existing tests. The member owns affected assertion pins and fixture inventory. Characterize existing behavior first and prove each added scenario can fail for its intended reason. Use an isolated worktree, private Python and Node dependencies, separate temporary stores, cache, ports, sessions and review checkouts. Serialize live account access with the program lead until reconciliation. Refresh any checks selected by the merge base after a move. Run changed modules, registry, provenance, profile and installed archive checks. Where a page changes, test the browser and hosted projection, actual screenshots, both themes, 375 and 1280 px, keyboard, focus and reduced motion. Use the [program evidence table](plan.md#evidence-and-test-ownership) for release and migration checks, including the exact suite before tagging.

## Out of scope

Changing another program's producer, broadening existing grants, unapproved providers, external pilot charges, public controls, unrelated changes or treating an unverified host as available.

## Finish line

- Leads can coordinate across machines.
- Strategy choices respect repository rules.
- A new operator can start safely.
- The installed delivery retains inherited behavior and each permitted path meets its evidence requirements.

## Approval handoffs

The operator authorized implementation and delivery at program alignment on December 20. Require unbounded plan review and bounded implementation review, each with independent correctness and adversarial testing. Check the coordination thread before integration and release. Escalate scope or authority changes. Follow the program's adoption and release rules.
