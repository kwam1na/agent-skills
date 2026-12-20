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

### Activation evidence

| Feature and owner | Required producer and example | Verification at this cut |
| --- | --- | --- |
| Strategy, operator experience lead | The trusted resolver and model policy registration merged at `2538da75`. The credit fixture raises an executor's Standard floor to Advanced. | Source reference only. Tested integration commit, package digest, installed Codex and Claude Code session and subagent results pending. Selection stays unavailable on v4.13.0. |
| Coordination, operator experience lead | Existing authenticated forge issue reads and posts plus the opt-in tool. Read request op-001 and its [actual acknowledgement](https://github.com/kwam1na/agent-skills/issues/743#issuecomment-7882086675) on the selected issue. | Manually confirmed on the forge. Tested commit, installed package digest and Codex and Claude Code CLI exercise pending. Sender remains off until explicitly configured. |

Record the pending fields for each feature at integration and again in the isolated adopter. Check the exact installed CLI and mark unsupported or untested surfaces unavailable. Invalidate on changed producer, binding, package or host. The hardening lead owns review carry and delivery snapshot scheduling. The first feature computes proposals without changing either. The second reads one selected discussion on demand, without polling or writing through the delivery tracker. Coordinate shared outputs in [the handoff thread](https://github.com/kwam1na/agent-skills/issues/743#issuecomment-7882122991) and avoid the shared dispatcher and test regions during wave two. Use a standalone installed lead command in `skills/run-delivery/scripts/lead_coordination.py` and the existing `test_run_delivery_peers` module for the coordination cases specified under `test_run_delivery` in the program. Retain the existing dispatcher tests as regression coverage.

### Coordination contract

Use the forge configured for the existing delivery workflow. Reuse the lead's authenticated forge boundary and require an explicit repository and issue, public fields and a deliberate send. Support the existing request format in [the shared thread](https://github.com/kwam1na/agent-skills/issues/743). The first line gives the kind, sender, recipient and stable request ID. Use that header only to route a reply. To prove a send require the selected destination, authenticated author and exact outbound body or its digest, including any structured commit. Prose confers no authority. A request is scoped to a repository, issue and ordered pair of leads. Only an authorized writer in the opposite direction can acknowledge or flag that request. Keep actual login and claimed lead visible. Distinguish an acknowledgement of timing from a later landing. Record conflicts, delivery and unreadable history separately. On an ambiguous write require a complete read of the selected destination and one exact matching message. Never resend an uncertain write. Treat a missing page, rate limit, duplicate identity or contradictory acknowledgement as uncertain. No command execution, privilege, notification relay, or release from a comment. Use a bounded local record for unresolved writes outside the checkout, never pushed.

Prove all cases in [Coordination between programs](plan.md#coordination-between-programs) with captured arguments, observable effects, the posted body and raw projections. Also race two clients on one pending item. Drop the response before and after an accepted send, then restart. Require an unresolved result with no duplicate post until proven, even when the remote accepted it but readback is delayed. Exercise the installed read path with the real selected thread. No test comments, no automatic account changes.

Designate one sending machine per lead and direction in trusted setup. Only that machine may send. Refuse a second writer, including one with the same login and another local store. Transfer requires revoking the previous writer and reconciling pending sends. Durably reserve the identity and exact payload digest before posting. If the store cannot retain the reservation, hold the send. In `test_run_delivery_peers`, race independent stores, delay readback across restart and count actual posts. Fill the bound with unresolved writes, attempt another, then retry the oldest while its accepted comment is invisible. Hold without eviction or a second post. Reconcile and prove a fresh request can use freed space. Lose a landing response. When a full read returns only an older commit with the same header and author, report uncertainty with zero retries. When it returns exactly the intended body, confirm the correct permalink without another post.

In `test_run_delivery_peers` verify the transfer is blocked first with the former sender still authorized, then with it revoked but a send unresolved. After revocation and reconciliation restart both stores under the same login. The former sender must stay blocked. Only the new sender posts one fresh request. With room available fail reservation persistence. Require a visible hold and zero posts. In a separate case terminate the sender immediately after the simulated forge accepts a post, before any response handling. Restart with delayed readback. Keep the retry on hold and the post count at one. Supply the same issue, author, header and commit but one changed body field on a complete read. Maintain uncertainty without retry until a complete read proves the exact body and its permalink.

### Strategy contract

Extend the trusted resolver beside `model_policy.py`. Keep trusted defaults in a versioned optional configuration, with closed names, bounded choices and a provenance explanation. Use one deterministic, side-effect-free result for a lead, CLI and later dashboard. For a given grant, requested outcome, risk, role, live capability and trusted snapshot, compare the lead and CLI against independent expected fields. Freeze the same inputs and expectations for the preview delivery's installed browser exercise in `test_delivery_views_plan`. Dashboard parity stays unverified until that comparison passes. A candidate has no power to register configuration. Keep the existing activation, work pin and assignment protocols intact. No enabled selection on a missing policy. An invalid trusted source, unknown choice or contradictory limit has a named remedy and no new dispatch. Confirm parity for missing policy and for off, observe and select modes. Make the three autonomy levels and assurance obligations executable as decision predicates against the same candidate and target, current independent evidence and real operator grants. Exercise the [strategy scenario](plan.md#scenarios-that-must-distinguish-success-from-failure) for each value. This delivery computes decisions. Enforcement at the real admission, review and merge paths belongs to the later controls delivery.

In an installed archive compare the untouched host trace before and after rehearsal, including evidence and registry bytes. Rehearse a filter and a credit balance request. Change only the source of policy, then only the program default, delivery choice, grant, capability, assignment revision, check identity or freshness. Keep unaltered requirements and provenance visible. Reject an increased mandatory limit or permission regardless of preference order. Show an explicit uncertainty when a host cannot confirm a model, effort or notification. Freeze working examples for subsequent deliveries.

### Decision cases

- In `test_workflow_observation`, exercise a planner with Advanced minimum and Frontier target, and a routine executor with Standard target and a stronger eligible pairing. Supply known eligible effort for each fixture and assert the resolver's exact model, effort, class and reason for Economy, Balanced and Quality. The planner distinguishes Economy from Balanced. The executor distinguishes Balanced from Quality. Keep the credit floor under Economy.
- In `test_review_orchestration`, make a fully authorized Critical decision. Change only the candidate, then only the target and then only the reviewer's independence. Separately omit each required check and the human decision. Hold each time with the missing obligation named. Restore all current evidence and allow. For an accepted, granted assignment allow a single retry after a temporary failure as an exception. Guided asks again. Autonomous proceeds if that retry was delegated. Both stop on an added mandatory checkpoint. Test the decision here and the actual operation in the controls delivery.
- In `test_core_boundary` pair an attempt to raise a repository concurrency ceiling of four to five with an otherwise identical delivery request for two. Require refusal in the first case and an eligible proposal with effective limit two, delivery origin and unchanged mandatory checks in the second.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4335, V26-4336, V26-4337 | `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_run_delivery_peers.py`, `tests/test_run_delivery.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `skills/compound-delivery-kernel/`, `skills/plan-work/`, `tests/test_workflow_observation.py`, `tests/fixtures/model-selection/` and `tests/test_review_orchestration.py` |

## Stories

### V26-4335. Coordinate delivery leads through a shared repository thread

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_run_delivery_peers.py`, `tests/test_run_delivery.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Leads can read and deliberately send requests, acknowledge handoffs, raise conflicts and record landed work across machines. Carry the source author, declared program and permalink separately. Reads send nothing. Bind each reply to the selected issue, direction and request. Exclude private data, hold ambiguity after a lost response and leave workflow authority unchanged.

Use two clients, the same author on different issues, an unrelated author, missing pages, rate limits, conflicting replies and receipt loss. Inspect sent bytes and public projections. Read the real thread without posting test messages. Verify in `test_run_delivery_peers`, `test_run_delivery`, `test_delivery_views_hosted_projection`, `test_release_integration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4336. Resolve operator preferences against trusted delivery policy

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/compound-delivery-kernel/`, `skills/plan-work/`, `skills/run-delivery/`, `tests/test_workflow_observation.py`, `tests/fixtures/model-selection/`, `tests/test_review_orchestration.py`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Describe intelligence, autonomy and assurance through one trusted proposal with named presets, provenance, required checks and role assignments. Inherit repository settings on an untouched installation. Repository floors, availability, grants, capability and host restrictions survive all overrides. Refuse untrusted policy changes and invalid trusted configuration. Rehearsal has no execution effects.

Exercise all three axes with a filter and a credit entry. Compare trusted and candidate-only configuration, off and observing installations, stale approvals, missing capacity and two differing eligible strategies. Verify in `test_workflow_observation`, `test_review_orchestration`, `test_core_boundary`, `test_registry`, `test_release_integration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4337. Guide operators through strategy and handoff setup

Lane 1, tier 1, after V26-4335 and V26-4336. Sensor-only. Files: `skills/compound-delivery-kernel/`, `skills/run-delivery/`, `tests/test_workflow_observation.py`, `tests/fixtures/model-selection/`, `tests/test_run_delivery_peers.py`, `tests/test_run_delivery.py`, `tests/test_release_integration.py`, `tests/test_registry.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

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
