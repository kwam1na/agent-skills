---
title: Adapt model requirements and request focused help - Plan
type: feat
date: 2026-12-19
topic: model-selection-adapt
reviewSlug: model-selection-adapt
execution: code
status: proposed
---

# Adapt model requirements and request focused help - Plan

## Goal

Deliver step 3 of the [approved program](plan.md) on `integrate/model-selection`. Start after the preceding epic lands. The program's evidence boundaries, exclusions, approvals and acceptance criteria apply throughout.

## Scope

Extend the resolver to the remaining table roles. Planning records the task's observable risks and required tools. Raise the floor to Advanced for a new contract, an unresolved design choice, cross-system state, weak verification or material data, security or financial consequences. Require Frontier for a disputed cross-system invariant with material consequences. A single applicable trigger suffices. Lead and lane can raise a requirement with a reason. Lowering one requires explicit replanning by the authorized owner. Review verification retains its existing floor.

At a fresh native lane launch take the highest floor and union of required capabilities for assigned work. Keep the lane session. Use existing `lane-start` and return rules for each story's own checkout, branch, ownership, leases and evidence. Test A, then B, then a return to A in one session with distinct story paths and valid ownership at each step. Evaluate new assignments before work. An existing operator session, solo executor or lane that cannot meet a requirement receives a recommendation in observe mode. In select mode pause affected work and give the operator the required pairing and native restart or reassignment options under existing ownership rules. Never claim a mid-session switch. Advice cannot satisfy a hard executor floor. If a host cannot both select a model and preserve mandatory isolation, isolation wins and the dispatcher reports the limitation.

A lane can request one focused, read-only consultation for an unresolved design decision, conflicting conclusions or two unsuccessful repairs against the same failing obligation. Count distinct completed repair attempts on that obligation within the story, across resumes. Exclude infrastructure failures, permission waits and reruns of unchanged work. Bind the request to that story, obligation and candidate, deduplicate pending requests and keep the one-consultation limit per obligation across candidate changes. Use the next higher class, at least Advanced, or route to the lead if none qualifies. No recursive consultation. Return the decision, supporting evidence and checks to the owner. Discard stale advice after a candidate change. On timeout, failure, further disagreement or exhaustion, hand off to the lead or operator. The consultant never edits, accepts, closes a finding or becomes a reviewer for that work. Reviewers stay isolated.

**Done when** the report filter stays Standard, reconciliation rises to Advanced, a disputed financial invariant goes to Frontier, and two failed repairs yield exactly one consultation even after a restart.

Under Economy vary the Standard edit one risk at a time. For each risk alone, the ordinary control and the disputed material cross-system case, assert both the computed floor and the actual eligible launch. In `test_run_delivery.py`, isolate the repair trigger. Assert zero consultations after one failure, an unchanged rerun and a different obligation's failure, then exactly one on the second distinct failure of the original obligation across resume. Change the candidate while waiting, return the old advice and assert discard, no second launch and a handoff on exhaustion. A missing credential yields no consultation. Prove continuity on a returned story, a newly assigned higher floor, a host with only subagents and a solo executor. Show which transitions the tool enforces and which depend on the host agent following its instructions.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4292, V26-4293 | `skills/compound-delivery-kernel/`, `skills/plan-work/`, `skills/diagnose-work/`, `skills/compound-learning/`, `skills/execute-work/`, `skills/orchestrate-work/`, `tests/test_lane_ruling_corpus.py`, `tests/test_lead_assign_owns.py`, `skills/run-delivery/`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json` |

## Stories

### V26-4292. Classify assignment risk and preserve lane continuity

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `tests/test_run_delivery.py`, `skills/compound-delivery-kernel/`, `skills/plan-work/`, `skills/diagnose-work/`, `skills/compound-learning/`, `skills/execute-work/`, `skills/orchestrate-work/`, `tests/test_lane_ruling_corpus.py`, `tests/test_lead_assign_owns.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Exercise each isolated trigger, resumed sessions, A to B to A checkout ownership and hard-floor handoffs. Include tests with passing controls, failure injection and regression cases for this part of the scope.

### V26-4293. Route bounded consultations to stronger models

Lane 1, tier 1, after V26-4292. Characterization-first. Files: `skills/run-delivery/`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Deduplicate across restarts, discard stale advice, maintain authority and distinguish infrastructure failures from two failed repairs. Prove the integrated behavior through the installed archive and check every related scope example.

## Additional acceptance checks

The first story owns the lead launch and follow-up instructions before the second story uses the same files. In `test_run_delivery.py` require resolver checks at both boundaries, including a blocked lane started up front and later assigned work above its floor. Pause before that work begins.

- In Economy remove each Frontier prerequisite separately from the disputed material cross-system example, retaining an Advanced trigger. Assert an Advanced floor and launch each time.
- Preassign Standard A and Advanced B with different tools. Offer a preferred Advanced pairing lacking A's tool and a second covering both. Economy must launch the second. Remove it and require handoff without launch.
- Raise a Standard story to Advanced with a reason. Across resume with unchanged ordinary inputs, an unauthorized reduction leaves Economy at Advanced. Only an explicit owner replan can return it to Standard.
- For the second story in `test_run_delivery.py`, repeat the advice return with an unchanged candidate. Verify the owner receives the exact decision, evidence and checks from a qualified stronger pairing and retains authority.

## Shared resources and sensors

One lane serializes generated profile and provenance changes. Use private environments, temporary git common directories and separate dynamic ports per lens. The lead serializes live account exercises through confirmed completion. Each story owns the affected catalog, profile inventories and provenance entries and uses the provenance writer. Extend existing modules. Run test_run_delivery, test_lane_ruling_corpus, test_lead_assign_owns and every affected module in full, registry and provenance checks, and the installed product smoke tests. Refresh ownership and diff-based selection on base movement. The program's sensor table assigns additional literal and inventory pins. Run the full budgeted suite before tagging.

## Out of scope

Other program steps, changes to existing review authority, new providers, hosted disclosure and automatic changes to defaults.

## Finish line

- Exercise each isolated trigger, resumed sessions, A to B to A checkout ownership and hard-floor handoffs.
- Deduplicate across restarts, discard stale advice, maintain authority and distinguish infrastructure failures from two failed repairs.
- Both stories land with aligned correctness and testing review and their required checks at the accepted candidates.
- The integration branch preserves the preceding work and the program's compatibility boundaries.

## Approval handoffs

The operator approved the program and end-to-end integration delivery on 2026-12-19. Apply existing release qualification and the program's separate paid-pilot limits. Plan review runs without a round bound. Agent alignment and operator approval are recorded separately.
