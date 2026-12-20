---
title: Steer several deliveries together - Plan
type: feat
date: 2026-12-20
topic: operator-experience-programs
reviewSlug: operator-experience-programs
execution: code
status: proposed
---

# Steer several deliveries together - Plan

## Goal

An operator can prioritize decisions across deliveries and change only eligible members, with honest coverage and enforced launch limits.

## Scope

Deliver epic 5 of the [approved program](plan.md) on `integrate/operator-programs`. Start after V26-4344. Its exact scenarios, constraints, testing assignments, visual decisions, activation rules and non-goals apply to this delivery. Check V26-4249, V26-4250, V26-4252, V26-4253, V26-4332 for overlapping ownership and producer readiness. Use the [hardening acceptance table](plan.md#dependencies-on-workflow-hardening) to decide readiness feature by feature. A missing prerequisite holds its dependent action. It never turns an unknown into a pass.

### Membership and admission

Require current program membership, credentials and permissions independently of a member's control grant. Consume hardening's status, approval, publisher and notification facts. Give each affected member an authorized private link back only on a paired surface. Keep shared links read-only. Apply the [visual and authority decisions](plan.md#one-decision-across-two-surfaces). Show blockers, age, unresolved releases and missing coverage first. Avoid claims about missing data.

Verify [membership and capacity](plan.md#scenarios-that-must-distinguish-success-from-failure) with real and stale members on two seats, a changed plan, one outside wait and one late arrival. Changing a revision or the member set before confirmation gives zero effects. Disconnect during application. Reconcile individual requests without repeating an accepted effect or acting on an excluded member. Verify opt-in future defaults never silently extend a batch. Use actual admission records to enforce one shared limit across participants, independent of display counters. If any writer can bypass the ledger, do not accept the limit. Model partial reservations, concurrent attempts, cancellations, retries, consultations, unavailable authority and the warning thresholds. Reject any unsupported hard monetary cap. Count existing-session messages separately from actual new launches.

### Activation evidence

| Slice | Producer | Example and required result |
| --- | --- | --- |
| Scoped effects and recovery | Operator decisions lead | One accepted member decision survives retry and membership drift blocks a stale batch. |
| Membership and waiting | Hardening leads for lifecycle, reviewed work, stops and forge and tracker | Exercise V26-4332 with a missing member, one member closed on another seat, an external wait, a stale publisher and an unconfirmed merge. Suppress actions on stale data. |
| Limits | Program controls lead | Two active deliveries and a retry share one final slot. No admission when one seat cannot reach the writer. |

For each row the member lead records the tested integration commit, exact installed package digest, host, surface, example record, outcome and owner. All installed results are pending at the planning cut. Use the previous deliverable's actual interface and the [program proof table](plan.md#dependencies-on-workflow-hardening) at integration and again in the isolated adopter. Record Codex and Claude Code support separately, with the installed lead command, private browser and permitted hosted projection as applicable. Hold unverified effects and label unavailable information. Invalidate the affected evidence on binding, producer, authority, host or schema change. Use the existing producer once it lands. Check overlap in [the coordination thread](https://github.com/kwam1na/agent-skills/issues/743) before editing any files named there.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4349, V26-4350 | `skills/delivery-views/`, `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_program_view.py`, `tests/test_program_state.py`, `tests/test_delivery_views_page.py`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/`, `skills/compound-delivery-kernel/`, `tests/test_machine.py`, `tests/test_run_delivery_supervisor.py` and `tests/test_run_delivery.py` |

## Stories

### V26-4349. Prioritize program decisions and preview scoped changes

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/delivery-views/`, `skills/run-delivery/`, `skills/orchestrate-work/`, `tests/test_program_view.py`, `tests/test_program_state.py`, `tests/test_delivery_views_page.py`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Extend the hub with one decision per affected outcome, trustworthy membership and age, and private batch previews for defaults, pause and limits. Explain excluded members and partial effects. Stale, unknown or changed membership cannot be silently included. A member grant cannot authorize program changes. Each member result is recoverable exactly once.

Use two active deliveries, a peer, a stale member and an outside wait. Change the revision and membership independently, interrupt fan-out, recover only outstanding work and follow an authorized member link. Verify in `test_program_view`, `test_program_state`, `test_delivery_views_page`, `test_run_delivery_hosted`, `test_delivery_views_hosted_projection` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4350. Enforce shared launch limits and reconcile uncertain work

Lane 1, tier 1, after V26-4349. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/delivery-views/`, `skills/compound-delivery-kernel/`, `tests/test_machine.py`, `tests/test_program_state.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py`, `tests/test_delivery_views_page.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Make launch counts and concurrent capacity enforceable through one authoritative ledger, including retries and consultations. Provide threshold warnings, clear holds and honest monitoring-only coverage. A last-slot race admits one eligible launch. Unavailable authority holds new covered work. Missing meters never produce a monetary promise or an invented balance.

Exercise a 20-launch allowance, concurrent claims, lost acknowledgement, retries, consultations, non-launch recovery, a detached authority and an exhausted allowance on both private paths. Verify in `test_machine`, `test_program_state`, `test_run_delivery_supervisor`, `test_run_delivery`, `test_delivery_views_page` and the installed product. Preserve executable regression evidence for each decision boundary.

## Shared resources and sensors

One lane owns the shared catalog, inventory, profiles and generated provenance updates. Use the provenance writer. Extend existing tests. The member owns affected assertion pins and fixture inventory. Characterize existing behavior first and prove each added scenario can fail for its intended reason. Use an isolated worktree, private Python and Node dependencies, separate temporary stores, cache, ports, sessions and review checkouts. Serialize live account access with the program lead until reconciliation. Refresh any checks selected by the merge base after a move. Run changed modules, registry, provenance, profile and installed archive checks. Where a page changes, test the browser and hosted projection, actual screenshots, both themes, 375 and 1280 px, keyboard, focus and reduced motion. Use the [program evidence table](plan.md#evidence-and-test-ownership) for release and migration checks, including the exact suite before tagging.

## Out of scope

Changing another program's producer, broadening existing grants, unapproved providers, external pilot charges, public controls, unrelated changes or treating an unverified host as available.

## Finish line

- The hub shows who needs to act.
- Shared limits hold across deliveries.
- The installed delivery retains inherited behavior and each permitted path meets its evidence requirements.

## Approval handoffs

The operator authorized implementation and delivery at program alignment on December 20. Require unbounded plan review and bounded implementation review, each with independent correctness and adversarial testing. Check the coordination thread before integration and release. Escalate scope or authority changes. Follow the program's adoption and release rules.
