---
title: Choose models for delivery work - Plan
type: feat
date: 2026-12-19
topic: model-selection
reviewSlug: model-selection
execution: code
status: approved
approved: 2026-12-19
---

# Choose models for delivery work - Plan

## Outcome

A lead can explain why a routine report filter and an offline reconciliation change get different levels of reasoning. The first follows an established pattern with deterministic checks. The second can lose or duplicate sales across several systems. A reviewer can ask for visual capability independently of reasoning strength. An operator can see which choices the host honored and whether they helped.

Start by observing ordinary work. Pilot explicit selection on fresh, independently verifiable assignments. Keep the existing host defaults for an adopter who does nothing. Keep every current gate, ownership boundary, review obligation and approval throughout.

This is a program plan. Its four epics share the integration branch `integrate/model-selection`. Each gets a delivery plan in this folder with its stories, lane assignments and acceptance criteria before execution. The execution posture is **characterization-first**. Capture today's inherited behavior on the same inputs before introducing each new choice.

## Evidence and constraints

At `a95095ff`, 52 of 60 committed `docs/plans/**/*.review.json` records contain round histories. They contain 211 rounds, including 159 after round one, with a median of 3.5 and a maximum of 14. Two reviews ended without alignment. The other eight files lack histories. These counts establish a baseline for studying review effort. They cannot attribute a round to a model or distinguish newly introduced faults from missed findings.

- `skills/obtain-review/SKILL.md` and both brief templates ask for class in prose. A reviewer statement is self-report. `agent_skills/validate.py` keeps model names out of persona charters. Preserve both contracts.
- `skills/run-delivery/SKILL.md` starts a session per lane and returns later stories to it. A lead or a solo executor may already be running when planning starts. A workflow stage does not imply a new model call.
- `agent_skills/hosts/` projects skills. The host owns native dispatch. The neutral capability contract and the November 16 solution on provider vocabulary put concrete model names and native effort settings outside portable policy. The November 11 solution on standing rules puts decisions in the actual dispatch instructions.
- Run events are optional and their grammar is closed. Plan review also works without a delivery. Keep policy decisions independent of run availability. No knowledge properties are configured here.

## Epics

| # | Epic | Scope | Depends on |
| --- | --- | --- | --- |
| 1 | [V26-4285](observe.md): Observe model use | Record inherited assignments and unknowns, expose a local inspection command and establish the baseline. | none |
| 2 | [V26-4288](select.md): Select models for reviewers and explorers | Resolve portable requirements and pilot native selection for review lenses and read-only exploration on both existing hosts. | 1 |
| 3 | [V26-4291](adapt.md): Adapt model requirements and request focused help | Extend allocation to planning, execution and persistent lanes, with bounded consultation and explicit handoffs. | 2 |
| 4 | [V26-4294](evaluate.md): Compare model outcomes and display decisions | Add operator views and evaluate the pilot against inherited dispatch before recommending any changes to defaults. | 2 and 3 |

The first usable milestone is epics 1 and 2. Freeze the evaluation protocol before the first pilot dispatch. Collect pilot data while building epic 3. Epic 4 owns the comparison and the final display.

## 1. Observe model use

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

## 2. Select models for fresh assignments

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
- In `tests/test_run_delivery.py`, use a synchronization barrier during reduction of qualified A, after its eligibility check and before consumption. Attempt to supersede A with unqualified B carrying a different verdict at that point. Assert a serial outcome. Either A alone commits before supersession, or replacement wins and reduction waits for B's own qualification. The journal, consumed digest and verdict must agree. Unqualified B must never count. Confirm the competing writer reached the barrier and release both paths without relying on sleeps.

**Done when** fixture tests cover each decision above and an installed pilot demonstrates a real authorized override, an inherited or unsupported control, and a refusal with no lower launch. For each host and surface publish a capability matrix with dated evidence, including unsupported and unverified cells. Require actual host exercises before claiming support. A missing host remains an explicit qualification gap. No extra agent is created solely to select a model.

## 3. Adapt work and request help

Extend the resolver to the remaining table roles. Planning records the task's observable risks and required tools. Raise the floor to Advanced for a new contract, an unresolved design choice, cross-system state, weak verification or material data, security or financial consequences. Require Frontier for a disputed cross-system invariant with material consequences. A single applicable trigger suffices. Lead and lane can raise a requirement with a reason. Lowering one requires explicit replanning by the authorized owner. Review verification retains its existing floor.

At a fresh native lane launch take the highest floor and union of required capabilities for assigned work. Keep the lane session. Use existing `lane-start` and return rules for each story's own checkout, branch, ownership, leases and evidence. Test A, then B, then a return to A in one session with distinct story paths and valid ownership at each step. Evaluate new assignments before work. An existing operator session, solo executor or lane that cannot meet a requirement receives a recommendation in observe mode. In select mode pause affected work and give the operator the required pairing and native restart or reassignment options under existing ownership rules. Never claim a mid-session switch. Advice cannot satisfy a hard executor floor. If a host cannot both select a model and preserve mandatory isolation, isolation wins and the dispatcher reports the limitation.

A lane can request one focused, read-only consultation for an unresolved design decision, conflicting conclusions or two unsuccessful repairs against the same failing obligation. Count distinct completed repair attempts on that obligation within the story, across resumes. Exclude infrastructure failures, permission waits and reruns of unchanged work. Bind the request to that story, obligation and candidate, deduplicate pending requests and keep the one-consultation limit per obligation across candidate changes. Use the next higher class, at least Advanced, or route to the lead if none qualifies. No recursive consultation. Return the decision, supporting evidence and checks to the owner. Discard stale advice after a candidate change. On timeout, failure, further disagreement or exhaustion, hand off to the lead or operator. The consultant never edits, accepts, closes a finding or becomes a reviewer for that work. Reviewers stay isolated.

**Done when** the report filter stays Standard, reconciliation rises to Advanced, a disputed financial invariant goes to Frontier, and two failed repairs yield exactly one consultation even after a restart.

Under Economy vary the Standard edit one risk at a time. For each risk alone, the ordinary control and the disputed material cross-system case, assert both the computed floor and the actual eligible launch. In `test_run_delivery.py`, isolate the repair trigger. Assert zero consultations after one failure, an unchanged rerun and a different obligation's failure, then exactly one on the second distinct failure of the original obligation across resume. Change the candidate while waiting, return the old advice and assert discard, no second launch and a handoff on exhaustion. A missing credential yields no consultation. Prove continuity on a returned story, a newly assigned higher floor, a host with only subagents and a solo executor. Show which transitions the tool enforces and which depend on the host agent following its instructions.

## 4. Compare outcomes and show decisions

Show class and source beside the assignment in local runs and the delivery line map. Expand to see reason, requested and observed effort, substitution, consultation and outcome. Preserve unknown values and stable layout on refresh. Label data local to one clone and show incomplete coverage on shared deliveries. Provide the same information through local inspection. Keep the new local model data out of hosted and archived projections, including public run summaries. Test the boundary with sentinel values. Hosted model reporting would require a separately approved disclosure policy.

Before the pilot freeze a paired evaluation set of at least twelve immutable cases, four each for exploration, plan review and implementation review, including seeded high-consequence misses, clean controls and verification deltas. Keep expected answers outside agent context. Compare inherited and selected dispatch in isolated copies on identical inputs, charters, checks and tools. Alternate order and have a separate adjudicator blind to the arm score correct facts, missed obligations, false positives and invalid closures. Give the adjudicator scoring copies stripped of model self-reports, launch metadata and arm identifiers. Retain originals separately. Use offline fixtures for regression tests. Obtain explicit authorization and a spend or attempt ceiling before paid comparisons. Keep experimental outputs out of real review records.

For live work compare matched role, risk, host and policy cohorts over the same declared observation window. Report counts, missingness, unresolved or abandoned work, late findings, repeat repairs, rounds to alignment, elapsed time and metered cost per accepted outcome including retries and consultation. Count each metered attempt once, keep currencies separate, exclude incomparable or partially metered totals from savings claims and show their coverage. Use wall time for parallel work. Report defects found after acceptance within a fixed 14-day follow-up, flag immature cohorts and retain only consented aggregate results beyond local expiry. Never infer causation from the historical round counts.

**Done when** an operator can reproduce a comparison, spot a model substitution and locate an unsuccessful escalation. A recommendation to broaden selection requires complete paired cases, no additional missed obligations, false positives or invalid closures, no missed seeded high-consequence defect, and lower median elapsed time or fully measured cost in the affected cohort without a measured regression in the other. Missing data, mixed quality or insufficient evidence yields an explicit inconclusive result.

Prove the decision with an offline case of equal quality and equal elapsed time. Give the inherited arm a cost of 10 units and the selected arm 4 for execution, 2 for retry and 1 for consultation, including a duplicate retry receipt. Assert totals of 10 and 7, full coverage and a favorable cost comparison. Remove only the consultation meter. Require two of three selected attempts metered, no savings claim and an inconclusive verdict. A small pilot supports further testing only. No automatic default change.

## Ownership and sensors

| Epic | Exclusive changes and affected assertions |
| --- | --- |
| 1 | Kernel helper, observation instructions and local fixtures. Characterize `tests/test_run_event_acceptance.py`, `test_run_event_emission_corpus.py`, `test_workflow_observation.py`, `test_runless_reviews.py` and `test_release_integration.py` including archive member lists. Pin unchanged event kinds and legacy reads. |
| 2 | Extend the helper, policy schema and adopter docs, review preparation, generated prompts and exploration instructions. Cover the integration fixture in `test_run_delivery.py`, `test_core_boundary.py`, `test_registry.py`, `test_round_brief_template_corpus.py`, `test_review_orchestration.py`, `test_review_bound_corpus.py`, `test_run_delivery_plan_review.py` and `test_run_delivery_lens_request.py`. Pin neutral charters and literal lens sets. |
| 3 | Update planning, diagnosis, execution, orchestration, learning and lane instructions, the handoff commands and trusted work state. Cover `test_lane_ruling_corpus.py`, `test_lead_assign_owns.py`, `test_run_delivery.py` and `test_run_delivery_review_wait.py`. Exercise duplicate, interrupted and resumed attempts. |
| 4 | Delivery views, local rendering, evaluation fixtures and adopter report. Cover `test_delivery_views_render.py`, `test_delivery_views_page.py`, `test_delivery_views_hosted_projection.py`, `test_delivery_views_snapshots.py` and installed viewer boundaries. Check narrow and wide pages with old and new records. |

Test names above live under `tests/`. The epics land in order. Each epic owns its additions to the shared helper and command files only after the preceding merge. Its integration owner updates `catalog.json`, every affected profile and the writer-generated provenance lock in the same change. Recheck file inventories, counts, command help, profile closures, release size and literal pins against the current base. New test modules require the check catalogue in `.agents/orchestration.json` and `tests/test_own_deliveries.py`. Use existing fixtures where possible. Keep the suite budget unchanged.

Use private worktrees, environments, temporary stores, dynamic ports, browser contexts and caches for each lane and lens. No shared database. The pilot lead serializes live comparisons on each account and releases the slot after confirmed completion or reconciliation. Each lens gets its own clean candidate. Refresh merge-base-dependent ownership and check selection after any base movement. Run the relevant focused tests above plus registry validation and provenance check after private bootstrap. Exercise the packaged helper in clean installs across all selecting profiles and both projections. Before tagging, run the full budgeted macOS Python 3.11 suite with four workers under repository release rules.

## Finish line and approvals

- This planning request ends with a committed program plan, unbounded correctness and adversarial testing review, recorded dispositions and a handoff for human approval. Only the operator may end a nonconverging review. An agent verdict confers no implementation approval.
- Program acceptance requires the four demonstrations above, an installed adopter exercising the supported paths, published limitations for both hosts, a reproducible evaluation with an honest verdict and a rollback rehearsal. Distinguish tested dispatch from self-report. Missing required live proof stays open.
- Plan approval authorizes the agreed direction only. Obtain execution, paid pilot, release and adopter rollout authority separately. Requalify host pairings when a model, effort surface or binding changes. For record or runtime changes use a candidate in one adopter before final promotion on the same commit. Disable selection for new work to roll back. Drain active pinned work or explicitly stop and replan it before switching generations. Preserve local history subject to retention.
- Exclude new hosts, direct inference APIs, automatic spending, modifying an active model behind the operator's back, cross-provider routing, weakening gates, automatic policy tuning, hosted disclosure and changes to historical evidence. No tracker, implementation, release or deployment is part of this planning request.
