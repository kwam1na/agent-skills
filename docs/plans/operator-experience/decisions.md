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

### Proof at the point of action

Start every test with a valid route and an exercisable action. Check exact effects in the receiving system as well as the writer's record. Count actual calls, including a relay to a running agent. Run denials by changing one fact at a time. Configure each case through supported trusted commands. Exercise legacy records and keep the inherited path usable with the private page stopped.

- **V26-4345.** In `test_run_delivery_questions`, `test_run_delivery_messaging` and `test_collab_two_machines`, resolve an ordinary question once from each eligible surface. Verify the real respondent, origin, applying lead and specific revision in both views. Race a dashboard answer against an opposite chat or messaging answer, with a barrier immediately before acceptance. Require one winner, the same receipt on exact replay, no mutation by the loser and no action from a disconnected peer. Change only `sessionOnly` and prove that even a lead cannot relay a response. Resolve in the originating session. Close the page and exercise one safe test recipient on a configured route, then disable that route and separately fail the send. Distinguish receipt, failed send and missing coverage. Verify visible manual recovery and no second notifier.
- **Browser safety.** In `test_delivery_views_plan` and `test_delivery_views_page` pair read and action sessions separately. Run the valid action, then refuse the viewer, a copied request, a wrong repository, delivery or decision, changed payload, a framed or cross-origin submission, expired credentials and an old control after refresh. Revoke between preview and confirmation. Observe zero writes on refusal. Test for credential and private answer markers in errors, logs, shared bytes, archived pages, push text and history. Preserve the safe reason and next action on screen. Verify independent security review on the installed candidate before enabling a write.
- **V26-4346.** Run the program's exact dispatch and consent pairs, including fresh review, queued promotion, a reused lane, resumed work and the acceptance-to-start gap. Use the same candidate with changed cost only, then changed host only. Require a fresh proposal and no start. A confirmed strategy cannot satisfy a separate approval. Check the policy source and dispatch arguments after restart. Existing pins survive later unrelated configuration changes. An invalidated grant holds new work without mutating the old pin.
- **V26-4347.** Test each delivery and assignment control from the local command and paired page against a real workflow record. Pause, narrow capacity and hold integration independently. Assert unaffected lanes keep working. Verify a requested specialist assessment cannot satisfy a required independent review. Exercise every required assurance obligation and human approval independently. Refuse a silent model change and show a revised proposal and prior evidence disposition before restarting. In `test_collab_two_machines` withhold cancellation acknowledgement and then each reconciliation fact separately. Keep the old claim and deny a successor until all are present. In `test_merge_queue` count actual merge requests and defeat each stale candidate, target and sign-off on the direct path and final promotion. Test missing enforcement separately. A journal entry after the effect never substitutes for admission.
- **All effects.** In `test_run_delivery_supervisor` isolate persistence failure before acceptance, termination after acceptance and failure after an external effect with its acknowledgement lost. Reopen on both surfaces. Prove zero effects before durable authorization, one confirmed effect with no replay, no retry while uncertain and exactly one authorized attempt after proof of absence and renewed validation. Check the displayed status, actor, scope, timestamps and remaining reason against independent facts. Revoke before dispatch and observe no effect. Never count a notification as confirmation of the requested operation.

### What can go wrong while a request is in flight

- **A reply changes hands.** In `test_run_delivery_messaging`, fix a valid roster reply. Change only `--by`, `--choice` or `--text` on `lead-answer --message`, one at a time. Neither substitution nor a lead filling in a withheld answer can resolve the question or trigger an effect. Apply the original once. Preserve the legacy delivery path. In `test_collab_two_machines`, revoke the grant through the trusted path after validation and before writer admission. The question stays open and both counts remain zero. Run the same schedule with an intact grant for one acceptance and one effect.
- **A pairing grants less than the operator can do.** In `test_delivery_views_plan` give the same operator two current pairings for the same repository and delivery. One permits only pause, the other permits cancellation. Prove pause works. Use each pairing's fresh credentials to submit the same valid cancellation. Require zero acceptances and calls for the first pairing and one of each for the second. In `test_delivery_views_hosted_projection` and `test_delivery_views_snapshots` seed public progress and a private answer together. Require the answer in the authorized receipt and the progress alone in both shared and archived outputs.
- **A launch escapes the limit.** In `test_run_delivery` fill the only slot with a second, unassigned lane waiting. Observe zero new native calls through setup's actual `--lane-launch` boundary. Free capacity, allow one launch, then authorize its story and count one message and no relaunch. In `test_review_orchestration` verify an actual restart outside the pin gets a new work identity. Preserve the old pin and refuse a late result against the new obligation. Check a permitted continuation retains the pin and eligible evidence.
- **A retry outruns consent.** In `test_run_delivery_supervisor` induce a confirmed temporary failure of an accepted assignment. Keep that same Guided assignment pending with zero retries. Give fresh consent for its current revision and observe one accepted decision and exactly one retry at the receiver. Replay the answer and require no further call. Autonomous gets exactly one retry with delegation. Withdraw delegation or withhold a mandatory checkpoint separately for zero retries. Count decisions and receiver calls independently.
- **A second caller arrives.** In the same supervisor tests, block the receiver after the first call and before acknowledgement. Retry the identical authorized operation through the live writer with fresh transport credentials. Require one durable acceptance and one call throughout, then release the acknowledgement and check both surfaces show the original receipt. Separately race two recoveries after both see proof of absence. Require exclusive admission at the authoritative writer before dispatch. Hold the second caller through uncertainty, count one receiver call and verify a shared result.
- **A receipt belongs to another action.** After acknowledgement loss supply only another operation's authentic confirmation for the same candidate. Both surfaces stay unconfirmed with no retry. Supply the original operation's confirmation and verify a single settlement under its identity without another receiver call.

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
| 1 | 1 | V26-4345, V26-4346, V26-4347 | `skills/run-delivery/`, `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_orchestration_state.py`, `tests/test_delivery_views_plan.py`, `tests/test_delivery_views_render.py`, `tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_machine.py`, `tests/test_run_delivery_questions.py`, `tests/test_run_delivery_messaging.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_collab_scopes.py`, `tests/test_collab_two_machines.py`, `tests/test_delivery_views_page.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/`, `skills/compound-delivery-kernel/`, `skills/obtain-review/`, `skills/execute-work/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery.py`, `tests/test_workflow_observation.py`, `tests/test_review_orchestration.py` and `tests/test_merge_queue.py` |

## Stories

### V26-4345. Resolve a question once from conversation or a paired dashboard

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_orchestration_state.py`, `tests/test_delivery_views_plan.py`, `tests/test_delivery_views_render.py`, `tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_questions.py`, `tests/test_run_delivery_messaging.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_collab_scopes.py`, `tests/test_collab_two_machines.py`, `tests/test_delivery_views_page.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Use one trusted lead decision path with the authenticated answer origin, scoped authority, visible effect and restart reconciliation. Support a closed page and existing notification routes. A valid response changes only the selected decision. A forged, stale, restricted or replayed response cannot act. A second seat cannot duplicate the effect.

Race opposite replies, check direct session-only questions, expired pairing, changed authority, a failed notifier, a lost response and an interrupted restart. Exercise real browser and local command paths. Verify in `test_run_delivery_questions`, `test_run_delivery_messaging`, `test_run_delivery_supervisor`, `test_collab_scopes`, `test_collab_two_machines`, `test_delivery_views_page` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4346. Enforce the approved strategy at admission and review

Lane 1, tier 1, after V26-4345. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/compound-delivery-kernel/`, `skills/obtain-review/`, `skills/execute-work/`, `skills/delivery-views/`, `tests/test_run_delivery_pr_review.py`, `tests/test_orchestration_state.py`, `tests/test_delivery_views_page.py`, `tests/delivery_views_page/`, `tests/test_machine.py`, `tests/test_merge_queue.py`, `tests/test_collab_two_machines.py`, `tests/test_collab_scopes.py`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_workflow_observation.py`, `tests/test_review_orchestration.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

Bind approved proposals to explicit execution scope. Honor the delivery strategy for every new assignment, automatic release, review and restart without mutating registration or pinned work. A changed host, price, revision or policy holds affected work. An existing lane receives only a message. A new launch must match the approved and permitted pairing.

Compare simultaneous Economy and Quality deliveries through later review and restart. Withhold first consent, pause before a blocker lands and change a revision before dispatch. Verify actual launches and messages separately. Verify in `test_run_delivery_plan_preview`, `test_run_delivery`, `test_run_delivery_supervisor`, `test_workflow_observation`, `test_review_orchestration` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4347. Recover work and guard every integration decision

Lane 1, tier 1, after V26-4346. Characterization-first. Files: `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/compound-delivery-kernel/`, `skills/delivery-views/`, `tests/test_delivery_views_plan.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_orchestration_state.py`, `tests/test_machine.py`, `tests/test_workflow_observation.py`, `tests/test_run_delivery_questions.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py`, `tests/test_collab_two_machines.py`, `tests/test_collab_scopes.py`, `tests/test_delivery_views_page.py`, `tests/test_review_orchestration.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/`.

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
