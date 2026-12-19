---
title: Select models for reviewers and explorers - Plan
type: feat
date: 2026-12-19
topic: model-selection-select
reviewSlug: model-selection-select
execution: code
status: proposed
---

# Select models for reviewers and explorers - Plan

## Goal

Deliver step 2 of the [approved program](plan.md) on `integrate/model-selection`. Start after the preceding epic lands. The program's evidence boundaries, exclusions, approvals and acceptance criteria apply throughout.

## Scope

Add a deterministic resolver beside the helper and a versioned, optional adopter document at `.agents/model-policy.json`. Keep portable role rules and host-specific binding tables separate in the document. Each host table lists approved combinations of model, optional native effort, explicit portable effort (low, medium, high or unknown, including a mapped native default), class, supported capabilities and eligible launch surfaces in preference order. The adopter owns these assessments. Ship examples for Codex and Claude Code outside the charters. No embedded price list, network discovery requirement or new provider client.

| Class in increasing order | Balanced preference | Minimum for ordinary work |
| --- | --- | --- |
| Fast | Read-only lookup, classification, evidence collection | Fast |
| Standard | Bounded edits, tests, repairs, learning extraction | Standard |
| Advanced | Causal diagnosis, integration, correctness and specialist review, learning adjudication | Advanced |
| Frontier | Lead, planning, decomposition, adversarial assessment and disputed design | Advanced |

Class describes a qualified combination. Two efforts on one model may qualify for different classes. Effort preference is independently expressed as low, medium or high, defaulting respectively to low, medium, high and high down the table. Required capabilities such as visual inspection or tool use filter candidates before class ranking. A higher class cannot supply a missing capability. Mechanical checks remain commands.

1. Missing policy or mode off preserves inherited dispatch. Observe mode records only. A malformed enabled document, duplicate keys, ambiguous mappings, unsupported versions or unknown roles produce a specific configuration error before affected selection. A doctor check and a read-only explanation show the failing field and remedy. Never execute content from the document.
2. In select mode apply host and operator permissions first. An adopter opts into policy lookup by registering a trusted source in operator-controlled local configuration outside the candidate. Use the trusted installed generation. For standalone review, even at a clean candidate HEAD, load a pre-candidate snapshot or the exact operator-designated trusted commit from that source. The same rule applies to work started before a candidate exists. Without registration keep today's inherited path. Verified absence at the trusted revision means inherited dispatch. An unreadable registered source, missing required snapshot or invalid policy blocks selection. Test candidate edits and deletion of the policy before first preparation against a known active policy, verified absence and inaccessible revision.

   Pin the validated policy and bindings by digest for the work, including resumed lanes and subsequent rounds. Pass the trusted snapshot to dispatchers outside that checkout. Refuse a missing or mismatched snapshot on resume until restored or explicitly replanned. Recheck live availability and permission at each launch. Revocation always wins. An explicit user model pin narrows the allowed choices. Surface a conflict with a floor for decision.
3. Compute the highest applicable minimum. Balanced targets the table preference raised to that floor. Economy targets the floor. Maximum quality targets the highest eligible class. Default to Balanced when selection is enabled. Filter by known availability, allowed tools, context isolation, supported model and effort pairs and any operator ceiling. Prefer the target, then the nearest higher class within the ceiling, then the nearest lower eligible class down to the floor only with explicit substitution permission. Within class prefer the requested portable effort, then other known efforts in binding order, then unknown in binding order. Unknown never satisfies an exact effort requirement. Test two Advanced pairings with different native tokens, the mapped high one listed second, and an unknown default listed first. No eligible choice means a named handoff for required work, or a recorded skip for optional exploration. Unknown availability is unqualified. A known, pinned inherited pairing may qualify only when the host confirms it for that surface.
4. Produce the exact dispatch request beside the brief. The calling agent uses permitted native controls. Separate model support from effort support, fresh from inherited context, and native session from subagent capabilities. A prompt cannot switch a model. When effort cannot be set, qualify only an explicitly mapped default-effort combination. Distinguish accepted arguments from confirmed execution. If the host reports a conflicting pairing, set aside the affected output pending qualification or fresh dispatch. Unknown execution remains unknown. A policy demanding confirmed execution holds unconfirmed work for an operator decision. Missing telemetry alone never gates work. Use the live host response for this decision.
5. A known refusal before launch may try one different eligible binding with a linked attempt. An uncertain launch must be reconciled before another launch. No silent retry of work with effects.

Pilot only fresh explorers and review lenses. Cover standalone `obtain-review`, `plan-review prepare`, story `review-prepare` and `lead-integrate review-prepare`. Explain the choice to the dispatcher outside the verbatim charter. Use identical rules for generated and manual briefs. Keep the original assessment class as the verification floor for each lens through restarts, reopenings and grace rounds. Keep it across amendments to the same review. Persist this floor with the trusted work snapshot independently of observation. For a review already open at adoption, finish under its original behavior. Do not alter the selected lenses, clean checkouts, isolation, carry-forward, closure authority, round accounting, evidence schema or independence status. A different family proves no independence. When a later round resumes a reviewer, recheck the same pairing, floor, isolation, live permissions and capabilities before sending the brief. Resume that reviewer only if eligible, otherwise hand off. Test a revocation on resume, a successful resume and a target move with integration restart in `tests/test_run_delivery.py`.

### When a reviewer result can count

In select mode, the dispatching agent must qualify each completed review attempt from the final native response before the caller can use its result. Store that disposition in the trusted preparation state, separate from optional observations. For manual acquisition the caller keeps the same binding and checks before accepting evidence, by convention. Preserve helper-free manual review for adopters without selection.

- Direct writes and save commands stage bytes in an attempt-specific location. Neither qualifies them. The actual dispatcher, including a lead acting for a lane, records the disposition against the subject, round, candidate tree, lens, preparation identity, policy digest, attempt and result digest. Wait and every reducer require a matching positive disposition on the bytes consumed before reporting readiness, journalling or applying a verdict. An unknown pairing is eligible only after a completed response under a policy allowing unconfirmed execution.
- Interruption leaves the result pending until the dispatcher reconciles with the host. A conflict or missing required confirmation keeps the result ineligible. Preserve failed attempts and follow existing review retry and restart authority. Replacements use new attempt identities and paths. Invalidate prior qualification on supersession or restart even for identical bytes. Make the authoritative check and consumption indivisible with respect to replacement. Never reset the round bound.
- Exercise a lead dispatching for a lane, a standalone plan and integration. For direct and saved results, withhold the final host response. Assert no ready state or verdict before qualification, on interruption, after a delayed conflict, on missing required confirmation, on a changed digest and after a stale late write. Prove a valid replacement counts exactly once even with observation unavailable. Check the manual acceptance rule with a scripted host transcript.
- In `tests/test_run_delivery.py`, use a synchronization barrier during reduction of qualified A, after its eligibility check and before consumption. Attempt to supersede A with unqualified B carrying a different verdict at that point. Assert a serial outcome. Either A alone commits before supersession, or replacement wins and reduction waits for B's own qualification. The journal, consumed digest and verdict must agree. Unqualified B must never count. Confirm the competing writer reached the barrier and release both paths without relying on sleeps. Repeat this barrier test with identical result bytes and distinct attempts. Observe committed attempt identity alongside its digest. A must commit before supersession or, if supersession wins, B must await its own qualification, then count exactly once.

**Done when** fixture tests cover each decision above and an installed pilot demonstrates a real authorized override, an inherited or unsupported control, and a refusal with no lower launch. For each host and surface publish a capability matrix with dated evidence, including unsupported and unverified cells. Require actual host exercises before claiming support. A missing host remains an explicit qualification gap. No extra agent is created solely to select a model.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4289, V26-4290 | `skills/compound-delivery-kernel/`, `docs/`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_workflow_observation.py`, `skills/obtain-review/`, `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/execute-work/`, `skills/plan-work/`, `skills/diagnose-work/`, `tests/test_run_delivery.py`, `tests/test_run_delivery_lens_request.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_review_orchestration.py`, `tests/test_round_brief_template_corpus.py`, `tests/test_review_bound_corpus.py`, `catalog.json`, `profiles/` and `provenance.lock.json` |

## Stories

### V26-4289. Resolve trusted model policies and explain supported host choices

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/compound-delivery-kernel/`, `docs/`, `tests/test_core_boundary.py`, `tests/test_registry.py`, `tests/test_workflow_observation.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Rank approved pairings deterministically, enforce minimums and capabilities, and pin trusted configuration across resumes. Include tests with passing controls, failure injection and regression cases for this part of the scope.

### V26-4290. Qualify reviewer results before consumption and pilot native selection

Lane 1, tier 1, after V26-4289. Characterization-first. Files: `skills/obtain-review/`, `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/execute-work/`, `skills/plan-work/`, `skills/diagnose-work/`, `tests/test_run_delivery.py`, `tests/test_run_delivery_lens_request.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_review_orchestration.py`, `tests/test_round_brief_template_corpus.py`, `tests/test_review_bound_corpus.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Before any pilot dispatch the lead records and verifies the [frozen protocol](pilot/protocol.md), cases and scoring key at commit `5ffc3637745a5f9684c972fb4f9db931ad817eaf` against the manifest there. Hold the pilot on absence, mismatch or fewer than twelve cases with four in each role. Keep answers outside agent context and carry that same reference into step 4 for comparison.

Exercise manual, plan, story and integration review plus explorers. Prevent replacement races and qualify both host surfaces honestly. Prove the integrated behavior through the installed archive and check every related scope example.

## Shared resources and sensors

One lane serializes generated profile and provenance changes. Use private environments, temporary git common directories and separate dynamic ports per lens. The lead serializes live account exercises through confirmed completion. Each story owns the affected catalog, profile inventories and provenance entries and uses the provenance writer. Extend existing modules. Run test_core_boundary, test_run_delivery_plan_review, test_run_delivery and every affected module in full, registry and provenance checks, and the installed product smoke tests. Refresh ownership and diff-based selection on base movement. The program's sensor table assigns additional literal and inventory pins. Run the full budgeted suite before tagging.

## Out of scope

Other program steps, changes to existing review authority, new providers, hosted disclosure and automatic changes to defaults.

## Finish line

- Rank approved pairings deterministically, enforce minimums and capabilities, and pin trusted configuration across resumes.
- Exercise manual, plan, story and integration review plus explorers. Prevent replacement races and qualify both host surfaces honestly.
- Both stories land with aligned correctness and testing review and their required checks at the accepted candidates.
- The integration branch preserves the preceding work and the program's compatibility boundaries.

## Approval handoffs

The operator approved the program and end-to-end integration delivery on 2026-12-19. Apply existing release qualification and the program's separate paid-pilot limits. Plan review runs without a round bound. Agent alignment and operator approval are recorded separately.
