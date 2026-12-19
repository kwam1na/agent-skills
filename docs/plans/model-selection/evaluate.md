---
title: Compare model outcomes and display decisions - Plan
type: feat
date: 2026-12-19
topic: model-selection-evaluate
reviewSlug: model-selection-evaluate
execution: code
status: proposed
---

# Compare model outcomes and display decisions - Plan

## Goal

Deliver step 4 of the [approved program](plan.md) on `integrate/model-selection`. Start after the preceding epic lands. The program's evidence boundaries, exclusions, approvals and acceptance criteria apply throughout.

## Scope

Show class and source beside the assignment in local runs and the delivery line map. Expand to see reason, requested and observed effort, substitution, consultation and outcome. Preserve unknown values and stable layout on refresh. Label data local to one clone and show incomplete coverage on shared deliveries. Provide the same information through local inspection. Keep the new local model data out of hosted and archived projections, including public run summaries. Test the boundary with sentinel values. Hosted model reporting would require a separately approved disclosure policy.

Before the pilot freeze a paired evaluation set of at least twelve immutable cases, four each for exploration, plan review and implementation review, including seeded high-consequence misses, clean controls and verification deltas. Keep expected answers outside agent context. Compare inherited and selected dispatch in isolated copies on identical inputs, charters, checks and tools. Alternate order and have a separate adjudicator blind to the arm score correct facts, missed obligations, false positives and invalid closures. Give the adjudicator scoring copies stripped of model self-reports, launch metadata and arm identifiers. Retain originals separately. Use offline fixtures for regression tests. Obtain explicit authorization and a spend or attempt ceiling before paid comparisons. Keep experimental outputs out of real review records.

For live work compare matched role, risk, host and policy cohorts over the same declared observation window. Report counts, missingness, unresolved or abandoned work, late findings, repeat repairs, rounds to alignment, elapsed time and metered cost per accepted outcome including retries and consultation. Count each metered attempt once, keep currencies separate, exclude incomparable or partially metered totals from savings claims and show their coverage. Use wall time for parallel work. Report defects found after acceptance within a fixed 14-day follow-up, flag immature cohorts and retain only consented aggregate results beyond local expiry. Never infer causation from the historical round counts.

**Done when** an operator can reproduce a comparison, spot a model substitution and locate an unsuccessful escalation. A recommendation to broaden selection requires complete paired cases, no additional missed obligations, false positives or invalid closures, no missed seeded high-consequence defect, and lower median elapsed time or fully measured cost in the affected cohort without a measured regression in the other. Missing data, mixed quality or insufficient evidence yields an explicit inconclusive result.

Prove the decision with an offline case of equal quality and equal elapsed time. Give the inherited arm a cost of 10 units and the selected arm 4 for execution, 2 for retry and 1 for consultation, including a duplicate retry receipt. Assert totals of 10 and 7, full coverage and a favorable cost comparison. Remove only the consultation meter. Require two of three selected attempts metered, no savings claim and an inconclusive verdict. A small pilot supports further testing only. No automatic default change.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4295, V26-4296 | `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_page.py`, `tests/delivery_views_page/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `skills/compound-delivery-kernel/`, `docs/`, `tests/test_workflow_observation.py`, `tests/fixtures/model-selection/`, `catalog.json`, `profiles/` and `provenance.lock.json` |

## Stories

### V26-4295. Show local model choices in runs and delivery views

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_page.py`, `tests/delivery_views_page/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Render complete and incomplete records on narrow and wide pages. Exclude local data from hosted and archived outputs. Include tests with passing controls, failure injection and regression cases for this part of the scope.

### V26-4296. Compare paired outcomes and document adopter activation and rollback

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/compound-delivery-kernel/`, `docs/`, `tests/test_workflow_observation.py`, `tests/fixtures/model-selection/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Reproduce quality, cost and duration comparisons, including unknown meters. Document host limitations and rehearse rollback. Prove the integrated behavior through the installed archive and check every related scope example.

## Comparison acceptance checks

Use the frozen [protocol](pilot/protocol.md) and inputs from `5ffc3637745a5f9684c972fb4f9db931ad817eaf`. Report the inherited-first order for the high-consequence subset as a potential order effect.

- In `tests/test_workflow_observation.py`, start from a fully measured, complete offline cohort that earns a recommendation. Mark only the same seeded critical obligation missed in both arms. Assert the veto and its reason. Independently introduce an additional selected miss, false positive, invalid closure, missing pair and slower median despite a cost win. Each blocks broadening. Mixed or missing evidence yields an inconclusive result.
- Change only the selected host. Require unmatched coverage. Separately change only currency and require separate measured totals. Neither permits savings or broadening. Repeat for each other matching dimension and the observation window.
- In `tests/fixtures/model-selection/`, include distinctive self-report, launch and arm markers with a scoreable fact. Check the actual offline adjudicator input retains the fact and excludes all three markers. Originals must retain the markers. Neither dispatch input may include the scoring key or expected answer.

## Shared resources and sensors

One lane serializes generated profile and provenance changes. Use private environments, temporary git common directories and separate dynamic ports per lens. The lead serializes live account exercises through confirmed completion. Each story owns the affected catalog, profile inventories and provenance entries and uses the provenance writer. Extend existing modules. Run test_delivery_views_render, test_delivery_views_hosted_projection, test_delivery_views_page and every affected module in full, registry and provenance checks, and the installed product smoke tests. Refresh ownership and diff-based selection on base movement. The program's sensor table assigns additional literal and inventory pins. Run the full budgeted suite before tagging.

## Out of scope

Other program steps, changes to existing review authority, new providers, hosted disclosure and automatic changes to defaults.

## Finish line

- Render complete and incomplete records on narrow and wide pages. Exclude local data from hosted and archived outputs.
- Reproduce quality, cost and duration comparisons, including unknown meters. Document host limitations and rehearse rollback.
- Both stories land with aligned correctness and testing review and their required checks at the accepted candidates.
- The integration branch preserves the preceding work and the program's compatibility boundaries.

## Approval handoffs

The operator approved the program and end-to-end integration delivery on 2026-12-19. Apply existing release qualification and the program's separate paid-pilot limits. Plan review runs without a round bound. Agent alignment and operator approval are recorded separately.
