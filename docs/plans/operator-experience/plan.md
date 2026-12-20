---
title: Operator experience for autonomous delivery - Plan
type: feat
date: 2026-12-20
topic: operator-experience
reviewSlug: operator-experience
execution: code
status: proposed
---

# Operator experience for autonomous delivery - Plan

## Goal

A new operator can describe a delivery in conversation, understand the proposed work before it starts, leave it running and return only when their judgement is needed. They can resolve a routine decision in a private dashboard or talk through the same decision with the lead. Both show what actually happened. Someone following a shared link can understand progress without acquiring any authority.

The operator chose conversation for intent and a dashboard for routine control. This proposal sets the scope for six separate deliveries. It builds on [model selection](../model-selection/plan.md) and consumes [workflow hardening](../workflow-hardening/plan.md). Neither upstream program gains work, changes order or waits on this one. The first useful release lets an operator preview a strategy and discover unsupported choices without launching anything.

## What the operator experiences

Consider a request to add customer credit. The operator asks for balanced intelligence, guided execution and thorough checks. The lead shows the same proposal that the private dashboard opens. A filter follows the standard implementation path. Changes to balances require at least Advanced reasoning because money is at stake. The preview names the extra checks, what needs consent and whether the current host can honor the plan. It says when cost is unknown.

If an eligible reviewer becomes unavailable, the operator sees one request.

> **Choose how to finish the credit review**
> The approved reviewer is unavailable. The ledger change cannot merge. The other two assignments can continue.
> **Recommended** · Start a fresh review with an eligible stronger model. The existing review stays on record. Additional cost is unknown.
> **Other choices** · Wait for the reviewer, or discuss a revised plan with the lead.

Only offer that recommendation when a fresh review is allowed and a verified alternative exists. If the operator chooses to wait in chat while the page is open, the page shows the answer and who gave it. If policy requires the same reviewer, explain the constraint and offer only recovery or explicit replanning. The operator can always find the decision again from the affected outcome.

## Epics

| # | Epic | Scope | Depends on | Group |
| --- | --- | --- | --- | --- |
| 1 | Choose a delivery strategy | Turn plain language and saved preferences into one explainable proposal under repository rules. | none | Before work starts |
| 2 | Preview work and readiness | Show the work, limits, required approvals and consequences of a change before committing to it. | 1 | Before work starts |
| 3 | See who is doing what and why | Explain assignments, progress, interruptions and resource coverage in private, with safe shared progress. | 1 | While work runs |
| 4 | Resolve decisions and recover work | Let authorized operators act in conversation or the dashboard with one decision history and safe recovery. | 2, 3 | While work runs |
| 5 | Steer several deliveries together | Prioritize decisions on the program hub and preview scoped changes across eligible members. | 4 | Across deliveries |
| 6 | Learn from completed work | Explain outcomes, rework, time and measured resource use, including the limits of comparison. | 3 | Across deliveries |

Numbers above describe internal order only. External prerequisites below apply even if the hub shows no internal blocker. These are proposed lines. At ticketing, link each real epic key to its plan in this folder and verify the hub resolves six members. Never insert hardening keys as members. Each epic gets its own reviewed delivery plan, tracker criteria, file claims and release evidence before execution.

## How the six deliveries work

### 1. Choose a delivery strategy

The strategy chooser offers **Use repository settings** and shows the effective choices. A first-time adopter can keep inherited behavior. A repository maintainer can publish named combinations in trusted, versioned configuration. The operator can adjust one axis for a proposed delivery without editing a file. Show the source and reason for every constrained choice. An ambiguous request stays a draft until clarified.

| Choice | Meaning |
| --- | --- |
| Intelligence | Economy targets the required minimum, Balanced the role target and Quality the strongest eligible class. Reuse the resolver's exact effort, capability, availability and confirmation checks. |
| Autonomy | Supervised asks at strategy acceptance, before each new assignment and before integration. Guided asks at strategy acceptance, exceptions and integration. Autonomous proceeds within explicit grants and stops at required decisions. All three preserve mandatory checkpoints. |
| Assurance | Standard uses repository requirements. Thorough adds a recorded independent check of the highest-risk change. Critical adds an independent adversarial assessment and a human decision on the evidence before integration. Show the actual additional work and who can perform it. |

Critical includes Thorough. Reuse an existing check only if it already covers the same obligation on the same candidate with the required independence. Extra assessments use existing approved roles and evidence mechanisms. Never change a required lens set or count advice as an approval. Missing capacity for a requested obligation blocks that proposal.

Apply mandatory repository and host restrictions first. Within those bounds use an explicit delivery choice over a program default over a repository preference. Intersect permissions and limits, accumulate mandatory checks and take the highest applicable risk floor. Explain conflicts before asking the operator to revise them. No preset grants spending, merge, deployment or sign-in authority. A request from a candidate checkout cannot register a policy. Where model selection is off or only observing, label recommendations accordingly and preserve inherited execution.

**Done when** equivalent chat and dashboard inputs resolve identically, a financial task still raises the minimum under Economy, an invalid trusted policy stops selection and an untouched adopter behaves as before.

### 2. Preview work and readiness

Provide a read-only rehearsal in conversation and a matching private preview. Lead with the intended outcome, the first decision and what can start. Expand to show stories, dependency order, concurrent lanes, model classes by role, risk exceptions, additional checks, sign-offs, authority, resource limits and unknowns. Show an unavailable model separately from an unverified host capability or a missing installation. Show estimates only with source, range and coverage.

Changing one choice shows a before-and-after comparison, including unaffected active work. Keep the draft private and discardable. Preview alone creates no execution pin, assignment, ticket, external write or model call. Before controls ship, direct the operator to the existing authorized start path and label the preview advisory. Once epic 4 ships, accepting one current proposal records its scope and the approved strategy revision. Revalidate the plan, candidate where applicable, host, policy, authority, availability and costs before starting. Material differences require a fresh preview. A strategy acceptance cannot satisfy a separate approval.

Readiness includes how the operator will learn of a decision with the page closed. Confirm the route can reach that operator before recommending unattended operation. Surface failed or absent coverage and the manual monitoring alternative.

**Done when** a first-time operator can identify what will run and what is blocked, compare two choices and back out without side effects. An old preview cannot start changed work.

### 3. See who is doing what and why

Use the existing Runs, Now, Who, What's left and What happened views. Keep Now focused on decisions. Expand an assignment in Who to see role, requested and selected class, actual host confirmation for model and effort separately, risk reasons, consultations, attempts and next step. Show scope and last confirmed time. Distinguish missing, pending, refused, conflicting and unconfirmed evidence. Only a host report can confirm execution. Identify coverage limited to this clone.

Each finish line names an outcome, outstanding evidence, who can supply it and what clears it. For example, **Verify credit balances** can show “Two checks passed. Finance still needs to confirm the opening balance.” Reuse [the finish-line ticket](https://linear.app/v26-technologies/issue/V26-4298) as the single owner of label generation and legacy fallback. If still open at planning, coordinate its delivery once as a prerequisite to this slice. Preserve stored IDs, counts and verdicts. Include [shared identity coverage](https://linear.app/v26-technologies/issue/V26-4331) before relying on mixed tracker and collaboration identifiers.

Show active lanes, elapsed and waiting time, retries, consultations, metered tokens and measured spend separately. Display the numerator and denominator for each meter. A subscription, a missing meter and a measured zero are different. Preserve private detail on the originating machine. The shared page uses only approved public facts, including a safe reason for waiting. Never derive a public explanation from private prompts or receipts.

**Done when** an operator can explain a raised minimum, a missing confirmation and the next unmet outcome from one delivery. Private information stays absent from every public and archived representation.

### 4. Resolve decisions and recover work

Deliver the smallest complete interaction first. Answer one existing operator question through either surface and show the recorded outcome in both. Then add controls in order of impact. The dashboard submits a scoped request to the trusted lead. The lead remains the actor and the host controls actual session operations.

| Scope | Controls and limits |
| --- | --- |
| Assignment | Wait, request specialist advice, raise a minimum, or request restart, reassignment or cancellation. Show affected ownership, review continuity and evidence before confirmation. |
| Delivery | Pause or resume new assignments, limit concurrency within available capacity, request more assurance and hold or release integration subject to all existing checks. |
| Program, in epic 5 | Apply a future default, pause new deliveries or set a shared resource limit after reviewing the affected members. |

Pause closes admission for the named scope, leaving in-flight work visible. It cannot undo a merge, cancel an issued host call or release a claim prematurely. Cancellation requires acknowledgement and reconciliation of work, files, effects and ownership before reassignment. Preserve pinned policy and raised requirements on retries, active lanes and review continuations. A material change outside the pin needs an authorized stop and replan with a new work identity and an explicit disposition of previous evidence. Never swap a running model silently.

**Done when** a notified operator can resolve the credit example, another lane can continue, and both surfaces show the same outcome. Reject unauthorized actions. Recover accepted work exactly once when the effect can be established. Otherwise show the hold and the evidence still needed.

### When a decision takes effect

Epic 4 owns the following enforcement and proof. Before this delivery ships, the strategy is advisory and conveys no new authority.

- **Dispatch matches the preview.** Pin the revalidated effective strategy under trusted authority for that delivery. All new assignments and fresh review preparations in scope, including integration review, derive their permitted choices from that immutable snapshot. Preserve existing review pins. Recheck current permissions, capability and availability on each launch. Resolve conflicts by holding the affected work. Never edit global registration to enact a single override. In an installed exercise under `test_workflow_observation` and `test_run_delivery`, start concurrent Economy and Quality deliveries with two eligible pairings for the same role. Check the actual native arguments for each executor and later reviewer, including after restart. Choose fixtures where the arguments must differ. Confirm an existing review is unchanged, revocation holds and a third delivery inherits the unchanged registration.
- **Every start checks consent.** Apply autonomy, holds and capacity at the common admission point before recording an assignment and again before dispatch. Cover initial setup, direct assignment, a queued release when a blocker merges, reassignment and new work in an existing lane. Consents are scoped to one assignment revision. In `test_run_delivery` withhold first-story consent under Supervised. In `test_run_delivery_supervisor` pause before the blocker lands. Each path shows zero assignments and launches until every condition clears, then exactly one of each. Pause between assignment and dispatch must prevent launch until resume without duplicating the assignment.
- **Protect the actual merge.** For direct delivery, check every merge into the target. For an integration branch, retain all story gates and check the final promotion into the target separately. Enforce holds, autonomy consent and assurance evidence before the lead authorizes the relevant merge. Recording a merge after the fact is insufficient. Bind approval to exact candidate and target. If either moves, require current evidence and fresh applicable decisions. If the merge path cannot enforce the check, withhold automated promotion and report the limitation. In `test_merge_queue` and `test_run_delivery` exercise both paths. Omit each required check and human decision in turn, then change the candidate and target independently. Observe zero merge requests until all obligations are satisfied and exactly one authorized merge on the valid path. Independent direct forge actions outside the workflow remain outside its control.
- **Preserve who answered.** Extend the existing answer record with a dashboard origin, the authenticated respondent and a reference to the decision, separate from the lead applying it. Keep historical session and messaging records readable. Every non-session origin must respect `sessionOnly`, including answers forwarded by the lead. In `test_run_delivery_questions` and `test_run_delivery_messaging`, verify both surfaces show a routine dashboard answer truthfully, a restricted answer via dashboard, message or relay has no effect, and only a direct permitted session can resolve it.
- **Reach the absent operator.** Epic 2 shows which verified host or configured messaging route can reach the operator, or which program watcher and notifier are active. Identify missing or failed coverage and how to monitor manually. A lead wake alone cannot promise unattended delivery. In 4 exercise a standalone delivery with the dashboard closed. In 5 repeat for a program. Make a required reviewer unavailable and observe one actionable notice at the authorized test recipient with a safe path back. Disable the route, then simulate a failed send. Keep the unresolved request visible and show missing or failed coverage without claiming receipt. Use the upstream notification path and its retry rules. Never add a parallel notifier.

### 5. Steer several deliveries together

Extend the existing hub. Put **Needs you** first, group outside waits by party and show lead housekeeping only when escalated under the hardening rules. Give one link back to each current decision. Keep freshness and membership health distinct from work status. If members are missing, stale or disagree, name the coverage gap and suppress affected totals, all-clear claims and unsafe actions.

Preview each program change as a list of eligible, excluded, already running and unreachable members. Confirm against that exact membership and revision. A changed set requires another preview. Record individual results, partial application and recovery per member. Never silently include later members in an approved batch. A saved default can apply to future deliveries only when explicitly chosen as such. Unreachable seats cannot accept a change by implication.

Offer warnings at 75% and 90% of an opted-in allowance and hold new covered work at 100%. Start with enforceable launch counts and concurrent slots. Include retries and consultations. Count each actual launch once, reserve before dispatch, reconcile unknown outcomes and release unused reservations only on evidence. At the last slot, simultaneous requests must admit at most one. Share a hard limit only where one authoritative ledger can serialize all participating launches. If that authority is unreachable, hold new covered launches. Monetary or token caps require a trustworthy upper bound and complete accounting before admission. Otherwise show monitoring only and refuse a requested hard cap. Never convert missing usage into remaining credit.

**Done when** a changed decision appears once on the hub, a stale member cannot be acted on, and a partial pause or limit can be explained and recovered without repeating an accepted action.

### 6. Learn from completed work

Give the operator a private retrospective with accepted outcomes, time to acceptance, review rounds, repairs, escalation, wait reasons and measured consumption. Separate elapsed time from summed parallel effort. Count unique attempts across retries and consultations. Retain the verdict of a failed check even if an unrelated failure was waived. Distinguish merged, released, applied and independently verified.

Reuse the existing comparison protocol. Show sample size, comparable cohorts, follow-up maturity, excluded attempts and missing meters. Allow the operator to draft a new strategy from an observation. Never auto-tune defaults. Respect existing receipt expiry and deletion. If history is incomplete, say which conclusions are unavailable.

**Done when** a synthetic replay of the pilot's published evidence gaps yields an inconclusive verdict, a fully metered synthetic comparison reproduces its known result, and removing one required meter removes the savings claim. These checks need no private pilot files. A single delivery can close and report independently of a program hub.

## Dependencies on workflow hardening

At the December 20 planning cut, `main` is `2538da75`. The installed Linear release is v4.13.0. The model engine is merged in [PR 735](https://github.com/kwam1na/agent-skills/pull/735) and absent from that installation. The first hardening wave landed. The second has separate integration branches for reviewed work and forge/tracker handling. Treat branch work as provisional. The [suite time follow-up](https://linear.app/v26-technologies/issue/V26-4302) remains separate even though the first suite epic closed.

The hardening lead owns each producer below. The operator experience lead owns its consumer test and the decision to enable that feature. Each linked plan names the source obligations. The wave is a scheduling hint. Use the actual capability in the intended installation to decide readiness.

| Producer and wave | Consumer and dependency | Proof required before enabling it |
| --- | --- | --- |
| [Suite reliability](../workflow-hardening/suite-budget.md) · 1 · [V26-4174](https://linear.app/v26-technologies/issue/V26-4174) | All releases use its timing and isolation rules. The remaining speed project is not a blanket prerequisite. | Keep the suite budget unchanged, identify load-sensitive additions and report wall time separately from test results. |
| [Queue verdicts](../workflow-hardening/queue-verdicts.md) · 1 · [V26-4248](https://linear.app/v26-technologies/issue/V26-4248) | 3, 4 and 6 consume failed, deferred, excused and environmental outcomes. | Replay a failed candidate, a genuine base failure, a known unrelated failure and an unverified deferral. Preserve the recorded verdict and its consequences. |
| [Review and ownership](../workflow-hardening/reviewed-work.md) · 2 · [V26-4250](https://linear.app/v26-technologies/issue/V26-4250) | 2 uses live assignment order. 3 shows ownership. 4 requires it for changing work. 5 reuses those controls. | Queue a blocked assignment, move its base, change its grant and resume from a peer. Reject stale changes, preserve only eligible review evidence and prevent duplicate work. |
| [Forge and tracker](../workflow-hardening/forge-tracker.md) · 2 · [V26-4252](https://linear.app/v26-technologies/issue/V26-4252) | 2–5 use existing external snapshots and confirmed outcomes. 6 needs them for external status. | Parked deliveries share reads. A rate limit shows uncertainty. A refused write names the field. An accepted but unconfirmed merge is reconciled before retry. No dashboard polling of providers. |
| [Stops and freshness](../workflow-hardening/push-stops.md) · 3 · [V26-4249](https://linear.app/v26-technologies/issue/V26-4249) | 3 needs current attention. 4 needs reliable wakes. 5 consumes the digest and age rules. 6 needs honest terminal publication. | Lose the listener and publisher, recover after a long pause, escalate overdue work once and withdraw stale requests. No second notification loop. |
| [Check evidence](../workflow-hardening/check-evidence.md) · 3 · [V26-4251](https://linear.app/v26-technologies/issue/V26-4251) | 2 previews coverage. 3, 4 and 6 explain, recover and summarize checks. | Show selected versus executed checks, partial runs, a timeout and an unavailable log. Never claim a full pass from a subset. |
| [Program lifecycle](../workflow-hardening/program-lifecycle.md) · 4 · [V26-4253](https://linear.app/v26-technologies/issue/V26-4253) | 4 needs binding sign-offs for holds. 5 needs membership, waits and release readiness. 6 can show confirmed release status when available. | A pending merge approval prevents merging. A release wait survives close. A peer's archived delivery stays closed. Preview links become delivery links. Reconcile actual members as covered by [V26-4332](https://linear.app/v26-technologies/issue/V26-4332) before bulk actions. |
| [Plan and docs](../workflow-hardening/plans-docs.md) · 4 · [V26-4254](https://linear.app/v26-technologies/issue/V26-4254) | 2 needs stable criteria and saved setup decisions for full plan import. 3 needs meaningful outcome labels. 6 needs close-out documentation facts. | Render a fresh plan and a legacy plan with missing labels. Keep the setup decision across restart. A placeholder cannot masquerade as completed documentation. |

**External readiness rule.** At each member plan, record the necessary producer changes, tested commit, package digest, host and surface, example record, expected result and owner. Verify again at integration and in the first installed adopter. A source fixture permits development. An applied release or a combined candidate containing both sides, with the named scenario passing, permits that deployment's feature. A tracker state, version string or successful build alone is insufficient. Invalidate affected results on upstream, binding, host or schema change. When a dependency slips, continue independent work, show the unavailable feature and its owner, and keep its finish line open. Never duplicate upstream logic to unblock a demo.

## Delivery order and first adopter

1. **Start now.** Characterize the inherited workflow and last released product. Plan epic 1 against the trusted resolver and exercise it with fixtures. Prove model selection from a verified package on each supported surface before advertising that choice. An adopter retaining v4.13.0 can still use its current workflows.
2. **Rehearse and observe.** After 1, develop 2 and 3 in parallel. Start with local proposals and private facts. Release these slices independently of the later waves. Clearly label unavailable inputs. Keep the full epic open until its dependent slices pass. The first milestone is a conversation and a read-only dashboard showing the same rehearsal on a clean install.
3. **Permit intervention.** After 2 and 3, deliver 4 in stages. Enable question handling before higher-impact operations. Do not expose a control until its owning workflow enforces the same rule across chat, CLI and dashboard. Start the delivery-level report in 6 after 3, independently of 4.
4. **Coordinate adoption.** After 4 and verified membership, deliver 5. Exercise one program with two simultaneous deliveries, a second seat, one stale member and one outside wait. At program acceptance verify that the hub links back to each available private retrospective under the same access checks. Aggregated cross-program comparisons are outside this program. Rehearse upgrade, revocation and recovery in an isolated adopter, then pilot in one consenting repository before recommending broader adoption.

Epic dependencies in the table are for the first useful slice. Complete dependent slices before closing their respective epic. Use this program's own integration branches from current main, with no direct dependence on a moving hardening branch. Schedule shared files with the hardening leads before opening lanes. Reserve at most the free portion of the hardening plan's two simultaneous epic slots on the same machine. If both are occupied, keep implementation off that machine until a slot is free. Count the slot through integration and release it on close or an explicit handover.

## One decision across two surfaces

**Private access.** Epic 1 supplies the typed strategy and read-only explanation. Epic 2 owns the private dashboard entry and identity boundary. Epics 3 and 6 can deliver through existing private local inspection independently. They require the paired entry before surfacing details in the new dashboard. Epic 4 introduces the first write. Start on the operator's machine with a separate loopback service in a trusted checkout. Use an explicit local pairing approved by the operator in the trusted session, short-lived origin-bound access, revocation and least privilege. Local network location, the model inspection link, the publishing credential and hosted URLs confer no control. A viewer sees only authorized reads. Grant control per repository, delivery and action, with separate program authority. Never accept a grant from plan text, a lane, an agent relay or a checkout being reviewed.

Keep provider sign-in, secret entry and session-only approvals in the originating trusted session. Browser writes require the bound identity, origin and request forgery checks. Reject cross-origin writes, framing, stale access and replay. Render untrusted text as data. No arbitrary commands, file paths or scripts from the page. No credentials in URLs, snapshots, logs or exports. Ship no mutation endpoint on the shared service. Require a security review and negative tests before enabling any private action.

**One path.** A conversation resolves intent to the same named operation and consequence preview as the dashboard. An authenticated response records a request against the exact outstanding decision. Extend the existing question and answer workflow while retaining the roster and session restrictions. An authorized lead validates it and uses the owning workflow's operation. Chat, dashboard and configured messaging must converge on the same resolution. Preserve existing restricted operations and previous approvals. Every control has a conversation path. Provide an equivalent supported local command for each action.

**Concurrency and uncertainty.** Bind requests to the repository, member, decision, actor, revision, scope, payload and applicable plan, policy, ownership and candidate identities. Under the authoritative writer's lock recheck grants, freshness and all preconditions, then accept one answer and persist its operation identity before attempting effects. Replays return the stored result. A changed request against the old revision loses, including one from another seat. Offline peers can inspect their last state with a timestamp but cannot settle a shared decision. If no single writer can decide, disable the action. Never use last arrival to resolve competing answers.

Distinguish requested, accepted, applied, refused, superseded and awaiting confirmation. Reconcile after restart against actual host, queue or forge facts before retry. If an external effect cannot be determined, hold it for an authorized decision. Store a minimal private audit record of actor, scope, reason, prior and new state, source revision, times and effect evidence. Preserve existing retention, redaction and writer-generation rules. Optional telemetry never supplies authority. An unavailable dashboard leaves the existing lead and operator paths usable.

**Presentation.** Reuse the existing delivery views' typography, spacing, status language and light and dark themes. Keep the primary question, consequence and next action visible before technical detail. Support keyboard-only use, stable focus on refresh, text alongside color, an announced outcome and no horizontal page scrolling at 375 and 1280 pixels. Never move focus or apply an action because new state arrived. In the installed browser exercise for `test_delivery_views_page`, use just the keyboard at both widths. Refresh during confirmation and verify focus remains on the same decision or moves to its resolution when it closes. A detached control must not submit.

## Evidence and test ownership

Execution is **characterization-first**. Freeze inherited dispatch, review, wait, public projection and old-record behavior before extending them. Use synthetic records and simulated failures first. Verify real host capabilities separately by installed version, surface and permitted controls. The [pilot](../../model-selection.md) did not establish savings, effort confirmation or live subagent and resume support. No knowledge library is configured here.

| Epic | Production responsibility | Required sensors and assertions |
| --- | --- | --- |
| 1 | Kernel policy, trusted registration, strategy explanation and adopting guidance | `test_workflow_observation`, `test_review_orchestration`, `test_core_boundary`, `test_registry`, `test_release_integration`. Pin role floors, effort, missing confirmation, exact inventory and off/observe parity. |
| 2 | Planning and setup inputs, readiness projection, private entry in run-delivery and delivery-views | `test_run_delivery_plan_preview`, `test_delivery_views_plan`, `test_run_delivery`, `test_lead_plan_changes`. Compare chat and page proposals, old plans, identity expiry and zero execution effects. |
| 3 | Local renderer, Runs and line map, outcome wording and public projection | `test_delivery_views_render`, `test_delivery_views_page`, `test_delivery_views_snapshots`, `test_delivery_views_hosted_projection`. Assert legacy fallbacks, mixed identities, permission loss during fetch and absence of private markers in raw outputs. |
| 4 | Trusted lead requests, decision journal, recovery and scoped controls | `test_run_delivery_questions`, `test_run_delivery_messaging`, `test_collab_scopes`, `test_collab_two_machines`, `test_merge_queue`, `test_run_delivery_supervisor`. Race two answers, revoke a grant, lose acknowledgement and resume a pinned reviewer. |
| 5 | Hub and member projections, program controls and admission ledger | `test_program_view`, `test_program_state`, `test_delivery_views_page`, `test_machine`, `test_run_delivery_hosted`. Pin attention arrays, stale rows, partial fan-out, threshold boundaries and duplicate reservations. |
| 6 | Kernel comparison, private delivery history and evidence guide | `test_workflow_observation`, `test_delivery_views_history`, `test_delivery_views_page`. Test missing meters, conflicting attempts, parallel waits, expired records and unequal follow-up windows. |

Sensor names above refer to modules under `tests/`. Each member owns the assertions it invalidates. Extend existing modules first. A new test module includes `.agents/orchestration.json` and `test_own_deliveries`. A new journal kind includes the registry, documentation, shape checks and literal vectors in `test_journal_kinds`, `test_journal_shape` and `tests/fixtures/journal-kinds/`. Preserve the closed run-event grammar. Verify profile membership and release inventory for any new shipped output. Each skill change includes catalog, affected profiles and writer-refreshed provenance. Recheck registry, provenance and changed readers against the refreshed base before integration.

One integration owner serializes shared changes to `run_delivery.py`, the view assets, profile lists and provenance. Use independent worktrees, private Python environments, local Node dependencies, separate temporary repositories, stores, dynamic ports, browser contexts and caches per lane and lens. Assign the release lead the exclusive full-suite slot until exit and cleanup. The pilot lead serializes live account exercises until confirmed completion or reconciliation. Read the repository's [hosted asset hook](../../solutions/integration-issues/hosted-viewer-hooks-the-line-map-by-exact-text-2026-11-20.md) and [snapshot compatibility](../../solutions/integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md) notes. For affected views include hosted build, type, browser and projection compatibility checks against old and new clients. Never require a viewer upgrade just to read an existing public record.

### Scenarios that must distinguish success from failure

Run each pair against the same starting facts except for the change named. Check the resulting records, operator wording and actual effects independently. Matching screens alone can reproduce the same mistake twice. The epic number names the test owner.

1. **Strategy.** In `test_review_orchestration` use a routine task with no mandatory stops. Supervised and Guided require strategy acceptance. Autonomous requires explicit delegation. After that, Supervised pauses before each assignment and integration, Guided at integration and Autonomous at neither. Inject a required sign-off and all three wait. Assert the baseline obligations, additional independent check and additional adversarial plus human review at their respective assurance levels. Critical holds on stale evidence, advice alone or missing capacity and proceeds with current independent evidence and the human decision. In `test_core_boundary` present the same valid configuration through trusted registration and only through a candidate. Only the former changes the recorded source and effective strategy. Refuse a wider limit requested by the delivery.
2. **Pairing.** In the installed browser exercise for `test_delivery_views_plan` use one current identity to read the permitted delivery, then change the delivery and repository separately. Deny both reads without exposing details. Repeat for actions in 4 and for another program in 5. A member grant cannot authorize a program action. Reject a viewer's write, forged origin, expired session and replay under another identity with zero effects.
3. **Actual execution.** In `test_delivery_views_render` request a model and effort, confirm just the model and show effort unconfirmed. Add its report and update only that field. A conflicting report stays visibly conflicting. Refresh after revocation with an old response in flight. No private text can reappear.
4. **Handoff and recovery.** In `test_run_delivery_plan_preview` accept a current proposal, check its exact revision and scope, show any required separate approval still outstanding, then satisfy it and observe one authorized start. A change only to host or cost requires a fresh preview and no start. In `test_run_delivery_supervisor` interrupt after acceptance and separately after effect but before acknowledgement. Replay on both surfaces. Reconcile one proven effect under the original identity, hold without retry on uncertainty and observe zero effects on prior revocation. In `test_collab_two_machines` deny replacement before cancellation acknowledgement and again before reconciliation. Retain the claim and let the other lane run. Admit just one successor once all four reconciliation checks pass.
5. **Membership and capacity.** In `test_program_state` preview two members, add a healthy third or change only the revision and confirm. Expect no effects. Confirm the updated set, lose one member mid-operation and recover just its outstanding work. In `test_machine` with an instrumented dispatcher, lose acknowledgement at the last slot. Hold a retry and a consultation while the result is unknown or the ledger unavailable. Reconcile one confirmed launch exactly once. A proven non-launch admits one replacement. Compare ledger totals with actual launches. With a 20-launch allowance verify the first warnings on launches 15 and 18, the hold after 20 and no false warning when an unused reservation is released.
6. **Recommendation.** In `test_delivery_views_history` show a conclusive result favoring another strategy. Resolve a new delivery after viewing and again after saving a draft. Both retain the old default. An authorized change affects only a later delivery.

## Out of scope

A remote administration service, additional hosts or messaging providers, cross-provider routing, automatic spending or strategy changes, replacing the queue or tracker, editing historical evidence, relaxing approval rules and promising a subscription balance or unverified savings. This planning request makes no implementation, release, deployment, tracker mutation or adopter change.

## Finish line

- **Choose safely.** Two operators unfamiliar with the tooling each use a clean adopter to preview the credit example, identify the raised minimum, next approval and missing measurement, and abandon a draft unaided.
- **Recover once.** With the dashboard closed, each operator receives one actionable notice and resolves a routine exception through a different surface. Verify the failed and unconfigured routes explicitly. A concurrent second response has no additional effect. Both can find the outcome and explain which work continued.
- **Share safely.** A recipient of the hosted link understands progress and who needs to act. Private receipts, grants and controls remain inaccessible. A stale or revoked client cannot act.
- **Manage together.** The hub accounts for every planned and running delivery, names gaps, separates merge and release waits, and reconciles a partially applied change. Concurrent launches respect the declared limit.
- **Learn honestly.** An operator can distinguish measured, missing and waived evidence and see why an inconclusive comparison cannot change defaults.
- **Adopt reversibly.** All six outcomes pass their scenarios on supported installed paths, with compatibility and rollback evidence. Record actual results and restrictions in the adopter guide. Unsupported paths remain explicit. Stop expansion for a duplicate effect, unauthorized action, private disclosure or unaccounted launch. Disable new controls, preserve active pins and pending decisions, reconcile effects and drain work before switching generations.

## Approval handoffs

This program needs operator approval of the proposed scope, local-first access boundary, preset behavior and dependencies. Plan review is unbounded until correctness and adversarial testing align or the operator ends it. Surface stalled rounds. Agent alignment grants no execution authority.

After approval, confirm tracking and delivery authority, assign each epic an owner and create the six linked member plans. Recheck hardening evidence before scheduling. Each delivery has its own bounded implementation review. Obtain explicit authority for live pilots, paid calls, publication and rollout. Follow repository batch release rules, including the budgeted macOS Python 3.11 suite with four workers. A runtime or record change goes through an installed candidate before final promotion on the same commit. Verify final artifacts independently and follow the [writer upgrade procedure](../../solutions/integration-issues/upgrade-the-lead-before-writing-a-shared-record-2026-11-13.md) before resuming writes.
