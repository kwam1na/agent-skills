---
title: Resolve decisions and recover work - Plan
type: feat
date: 2026-12-20
topic: operator-experience-decisions
reviewSlug: operator-experience-decisions
execution: code
status: proposed
---

# Resolve decisions and recover work - Plan

## Goal

An authorized operator can resolve one exception in chat or on the private page. A lost response, stale consent or conflicting answer cannot duplicate its effect.

## Scope

Deliver epic 4 of the [approved program](plan.md) on `integrate/operator-decisions`. Start after V26-4338 and V26-4341. Its exact scenarios, constraints, testing assignments, visual decisions, activation rules and non-goals apply to this delivery. Check V26-4248, V26-4249, V26-4250, V26-4251, V26-4252, V26-4253 for overlapping ownership and producer readiness. Use the [hardening acceptance table](plan.md#dependencies-on-workflow-hardening) to decide readiness feature by feature. A missing prerequisite holds its dependent action. It never turns an unknown into a pass.

### Decision safety

Treat every requirement in [When a decision takes effect](plan.md#when-a-decision-takes-effect), [One decision across two surfaces](plan.md#one-decision-across-two-surfaces) and scenarios 2 and 4 as acceptance criteria, including direct and final integration. First ship a genuine routine question from lead to browser and back, with a truthful recorded origin, protected by the authority established at pairing. No operation from a shared viewer. Require separate security review of grants, origins, expiry, replay and hostile payloads before enabling actions. Extend the existing question workflow and notification path. No command, code, raw file or sign-in operation from the UI. Keep restricted choices in the originating session.

Persist a narrow operation identity before external effects. Check every retry, subject swap, payload change and revision against the authoritative writer. Explicitly block when the writer cannot decide. Test two sessions and a disconnected peer, a stale or revoked capability, repeated and conflicting replies, a crash on both sides of the effect, and a candidate or grant that changes between acceptance and dispatch. Observe records and actual launches, messages and merges separately. Reconcile only from independent evidence. Show unresolved uncertainty without retry. Legacy deliveries retain their original rules.

Prove pauses, limited capacity, advice, assurance, cancellations, reassignment and holds with success and refusal paths on the CLI and dashboard. One independent lane stays active under a narrow hold. Record a real notification exercise without using private sign-in credentials or paid services. A disabled producer gives a clearly explained unavailable action. No alternative route may bypass admission, sign-off or stale-evidence checks. Test controlled fixtures before any real launch. The installed handoff under the credit example must satisfy the program's dispatch, merge and recovery cases.

### Activation evidence

| Slice | Producer | Example and required result |
| --- | --- | --- |
| Strategy, preview and visibility | Preceding operator deliveries | Run the immutable accepted rehearsal through fresh and resumed review. A stale authorization prevents the first dispatch. |
| Assignments and recovery | Hardening leads for reviewed work, stops, forge and tracker | A queued release respects pauses, an absent operator receives an actionable notice, and an accepted but unconfirmed effect is reconciled before retry. |
| Integration | Hardening leads for queue verdicts, check evidence and program lifecycle | A sign-off or required check holds both target paths. Verify partial runs, target movement, waiver and separate final promotion. |

For each row the member lead records the tested integration commit, exact installed package digest, host, surface, example record, outcome and owner. All installed results are pending at the planning cut. Use the previous deliverable's actual interface and the [program proof table](plan.md#dependencies-on-workflow-hardening) at integration and again in the isolated adopter. Record Codex and Claude Code support separately, with the installed lead command, private browser and permitted hosted projection as applicable. Hold unverified effects and label unavailable information. Invalidate the affected evidence on binding, producer, authority, host or schema change. Use the existing producer once it lands. Check overlap in [the coordination thread](https://github.com/kwam1na/agent-skills/issues/743) before editing any files named there.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4345, V26-4346, V26-4347 | `skills/run-delivery/`, `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_run_delivery_questions.py`, `tests/test_run_delivery_messaging.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_collab_scopes.py`, `tests/test_collab_two_machines.py`, `tests/test_delivery_views_page.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/`, `skills/compound-delivery-kernel/`, `skills/obtain-review/`, `skills/execute-work/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery.py`, `tests/test_workflow_observation.py`, `tests/test_review_orchestration.py` and `tests/test_merge_queue.py` |

## Stories

### V26-4345. Resolve a question once from conversation or a paired dashboard

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_run_delivery_questions.py`, `tests/test_run_delivery_messaging.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_collab_scopes.py`, `tests/test_collab_two_machines.py`, `tests/test_delivery_views_page.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Use one trusted lead decision path with the authenticated answer origin, scoped authority, visible effect and restart reconciliation. Support a closed page and existing notification routes. A valid response changes only the selected decision. A forged, stale, restricted or replayed response cannot act. A second seat cannot duplicate the effect.

Race opposite replies, check direct session-only questions, expired pairing, changed authority, a failed notifier, a lost response and an interrupted restart. Exercise real browser and local command paths. Verify in `test_run_delivery_questions`, `test_run_delivery_messaging`, `test_run_delivery_supervisor`, `test_collab_scopes`, `test_collab_two_machines`, `test_delivery_views_page` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4346. Enforce the approved strategy at admission and review

Lane 1, tier 1, after V26-4345. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/compound-delivery-kernel/`, `skills/obtain-review/`, `skills/execute-work/`, `skills/delivery-views/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_workflow_observation.py`, `tests/test_review_orchestration.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Bind approved proposals to explicit execution scope. Honor the delivery strategy for every new assignment, automatic release, review and restart without mutating registration or pinned work. A changed host, price, revision or policy holds affected work. An existing lane receives only a message. A new launch must match the approved and permitted pairing.

Compare simultaneous Economy and Quality deliveries through later review and restart. Withhold first consent, pause before a blocker lands and change a revision before dispatch. Verify actual launches and messages separately. Verify in `test_run_delivery_plan_preview`, `test_run_delivery`, `test_run_delivery_supervisor`, `test_workflow_observation`, `test_review_orchestration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4347. Recover work and guard every integration decision

Lane 1, tier 1, after V26-4346. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/compound-delivery-kernel/`, `skills/delivery-views/`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py`, `tests/test_collab_two_machines.py`, `tests/test_collab_scopes.py`, `tests/test_delivery_views_page.py`, `tests/test_review_orchestration.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Let an authorized operator pause, adjust capacity, request advice or higher assurance, restart, cancel, reassign and hold integration. Keep claims until acknowledgement and reconciliation prove a safe handoff. Protect direct merges and final promotion with current evidence, autonomy, holds and applicable human decisions. Disable unsupported actions with a reason and keep unrelated work moving.

Interrupt before and after effects. Lose acknowledgement, revoke permission and move the target and candidate separately. Exercise missing enforcement, fresh and stale checks, a cancelled lane, a waiting reviewer and a live parallel lane. Verify in `test_run_delivery`, `test_run_delivery_supervisor`, `test_merge_queue`, `test_collab_two_machines`, `test_collab_scopes`, `test_delivery_views_page`, `test_review_orchestration` and the installed product. Preserve executable regression evidence for each decision boundary.

## Shared resources and sensors

One lane owns the shared catalog, inventory, profiles and generated provenance updates. Use the provenance writer. Extend existing tests. The member owns affected assertion pins and fixture inventory. Characterize existing behavior first and prove each added scenario can fail for its intended reason. Use an isolated worktree, private Python and Node dependencies, separate temporary stores, cache, ports, sessions and review checkouts. Serialize live account access with the program lead until reconciliation. Refresh any checks selected by the merge base after a move. Run changed modules, registry, provenance, profile and installed archive checks. Where a page changes, test the browser and hosted projection, actual screenshots, both themes, 375 and 1280 px, keyboard, focus and reduced motion. Use the [program evidence table](plan.md#evidence-and-test-ownership) for release and migration checks, including the exact suite before tagging.

## Out of scope

Changing another program's producer, broadening existing grants, unapproved providers, external pilot charges, public controls, unrelated changes or treating an unverified host as available.

## Finish line

- A routine answer reaches both surfaces once.
- Dispatch honors the approved choices.
- Recovery and integration preserve ownership and approvals.
- The installed delivery retains inherited behavior and each permitted path meets its evidence requirements.

## Approval handoffs

The operator authorized implementation and delivery at program alignment on December 20. Require unbounded plan review and bounded implementation review, each with independent correctness and adversarial testing. Check the coordination thread before integration and release. Escalate scope or authority changes. Follow the program's adoption and release rules.
