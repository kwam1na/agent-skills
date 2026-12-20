---
title: Preview work and readiness - Plan
type: feat
date: 2026-12-20
topic: operator-experience-preview
reviewSlug: operator-experience-preview
execution: code
status: proposed
---

# Preview work and readiness - Plan

## Goal

A new operator can compare two proposals in chat and in a paired private page, identify the first blocker and walk away without starting anything.

## Scope

Deliver epic 2 of the [approved program](plan.md) on `integrate/operator-preview`. Start after V26-4334. Its exact scenarios, constraints, testing assignments, visual decisions, activation rules and non-goals apply to this delivery. Check V26-4250, V26-4252, V26-4251, V26-4254 for overlapping ownership and producer readiness. Use the [hardening acceptance table](plan.md#dependencies-on-workflow-hardening) to decide readiness feature by feature. A missing prerequisite holds its dependent action. It never turns an unknown into a pass.

### Read-only boundary

Use the strategy delivery's trusted resolver for the proposal. Keep coordination independent. The lead can present the structured proposal, compare a draft against repository settings and discard it. A preflight must not activate a model, create a ticket or assignment, pin a policy, change a runtime grant or start a delivery. Pairing creates only ephemeral access state. Feed the installed browser and command the same fixtures and compare both with an independent expected record. Verify zero dispatches, external writes and changed pins with spies and filesystem evidence.

The private entry lives separately from every existing public endpoint. Require a deliberate approval from an authenticated trusted session, short-lived identity and exact origin, narrow repository and proposal or live delivery scope, loopback binding, no permission from a URL or IP, and revocation. Keep secrets out of history, referrers, errors, caches, shared and archived files. Pin Host as well as Origin and secure the frame and content policies. Reject unpaired and redirected clients. Test a current identity and vary only the repository, delivery, origin, expiry or grant. Fetch during revocation and prove no detail reappears. No control mutation on this entry at this step.

### Visual rehearsal

Build an original comparison on the existing delivery design. Include one clear proposed outcome followed by the changed obligations and an expandable roster. Follow the [visual and access decisions](plan.md#one-decision-across-two-surfaces) in both themes and screen widths. Show the first decision, fixed rules, actual extra work and unavailable dependencies without raw IDs. Keep an operator's edited draft stable during refresh and make staleness explicit. The lead's path is always available. Show cost or notification uncertainty without claiming a route works. Verify with a first-time operator and keyboard only.

### Paired validation cases

Use the frozen CLI and lead expectations from the strategy delivery in `test_delivery_views_plan`. Compare the installed private page against those exact fields and the independent expectations. Vary one choice at a time and compare the effective result with the previewed obligations, including an unaffected active assignment. In `test_run_delivery_plan_preview` capture policy, actor, coverage, costs, host surfaces and approval boundaries as explicit facts. Vary each independently, including an ambiguous request, an untrusted source and an unsupported posture. Require no dispatch, consent, decision, grant, model call or remote mutation from rehearsal, even when discarded or stale. Distinguish a verified notification route from a failed one, a missing one and a lead-only wake. Exercise missing installation, missing model, unknown capability, known zero, unavailable meter and an estimate without provenance.

On the installed loopback service use a fresh browser context for an authorized session, an unrelated one for denials and a second server as an untrusted origin. Deny issue, read and replay attempts with a missing or copied pairing request, expired challenge, revoked grant, forged origin, wrong Host, alternate scope, stale revision or nonlocal bind. Never allow a read from an approval URL. Compare a permitted refresh with a response arriving after revocation. Inspect actual response headers, history, DOM after navigation, shared projection and error logs for private sentinels. A clear local identity boundary must also block cross-site requests and framing. Inspect focus through live updates, no horizontal overflow, reduced motion, long localized labels and keyboard-only use on both themes and widths. Preserve the authorized start path but keep execution outside this delivery.

- In the installed `test_delivery_views_plan` case use two unstarted proposals in one repository. Scope pre-start reads to the trusted repository, proposal identity and revision without allocating a delivery. With a valid challenge, matching browser and the same requested scope, prove that neither an unanswered request nor a matching relay response grants access or reveals private data. Approve directly in the trusted session. Allow the first proposal's comparison. Deny a read of the second, a different revision and reuse for a later live delivery. Live access requires its own delivery grant.
- In `test_run_delivery_plan_preview` and the installed comparison, start from a working configured route and successful command exit. Require current independent reachability evidence bound to the intended operator and route. Change only the recipient in the evidence, then separately remove it, age it out or change the route. Each must show unverified coverage, manual monitoring and no unattended recommendation. Restore matching evidence for verified coverage. Assert zero sends throughout. Check the exact source, range and coverage of a valid estimate. Remove each separately. Withhold the estimate and identify what is missing.
- In `test_delivery_views_plan` and `test_delivery_views_page` delay an edited comparison that changes an obligation. Discard it while the grant stays valid, deliver that response and refresh. The pre-edit values and obligations remain. The draft stays absent and no execution effects occur. In the paired case keep the draft. Its choices survive refresh and a change in the source revision flags the draft stale. A response for the old revision cannot clear that warning. Use a candidate label with uniquely marked inert HTML. Check literal text and the absence of that element on first render and after changing the label on refresh.
- In `test_delivery_views_plan` and `test_delivery_views_snapshots` give a credential, private draft and safe public record distinct markers. Verify the expected private read and a populated public record. Inspect raw shared and archived output and both success and failure logs. Keep both private markers out of every sink. Plant one forbidden value in each sink independently to prove the assertion fails.

### Activation evidence

| Slice | Producer | Example and required result |
| --- | --- | --- |
| Strategy and decisions | Operator strategy producer | Freeze the proposal from a clean checkout, compare its scope, summary, reasons and exact assignments and limits against the command and lead. After the controls delivery, accept that revision or hold for material change. |
| Live order and external evidence | Hardening leads for reviewed work, forge and tracker, and check evidence | Show the changed order after regrant. Mark a partial, refused or rate-limited check incomplete. Compare fresh and legacy setup criteria against the plans and docs producer. |
| Notification readiness | Hardening stops lead and configured operator notifier | Show the verified route, then show an absent listener, failed delivery and no route without recommending unattended use. |

For each row the member lead records the tested integration commit, exact installed package digest, host, surface, example record, outcome and owner. All installed results are pending at the planning cut. Use the previous deliverable's actual interface and the [program proof table](plan.md#dependencies-on-workflow-hardening) at integration and again in the isolated adopter. Record Codex and Claude Code support separately, with the installed lead command, private browser and permitted hosted projection as applicable. Hold unverified effects and label unavailable information. Invalidate the affected evidence on binding, producer, authority, host or schema change. Use the existing producer once it lands. Check overlap in [the coordination thread](https://github.com/kwam1na/agent-skills/issues/743) before editing any files named there.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4339, V26-4340 | `skills/run-delivery/`, `skills/delivery-views/`, `skills/compound-delivery-kernel/`, `skills/plan-work/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_delivery_views_plan.py`, `tests/test_run_delivery.py`, `tests/test_lead_plan_changes.py`, `tests/test_workflow_observation.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `skills/orchestrate-work/`, `tests/test_delivery_views_page.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/delivery_views_page/`, `hosted/delivery-viewer/` and `tests/test_delivery_views_snapshots.py` |

## Stories

### V26-4339. Rehearse a delivery without starting any work

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/`, `skills/delivery-views/`, `skills/compound-delivery-kernel/`, `skills/plan-work/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_delivery_views_plan.py`, `tests/test_run_delivery.py`, `tests/test_lead_plan_changes.py`, `tests/test_workflow_observation.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Build one read-only proposal from trusted choices and delivery facts for both chat and the private page. Explain the impact of each changed choice, affected roles, approvals, checks, actual capability and unknowns. No rehearsal writes a ticket, pins execution or calls a model. Missing meters, sign-in, unsupported advice, unavailable inputs and an absent notification route remain distinct.

Compare an inherited and edited request, active work, legacy labels, partial coverage and a discard. Verify no execution effects even when a host cannot satisfy the request. Verify in `test_run_delivery_plan_preview`, `test_delivery_views_plan`, `test_run_delivery`, `test_lead_plan_changes`, `test_workflow_observation` and the installed product. Preserve executable regression evidence for each decision boundary.

### V26-4340. Pair a private local dashboard and compare strategies

Lane 1, tier 1, after V26-4339. Characterization-first. Files: `skills/run-delivery/`, `skills/delivery-views/`, `skills/orchestrate-work/`, `tests/test_run_delivery_plan_preview.py`, `tests/test_delivery_views_plan.py`, `tests/test_delivery_views_page.py`, `tests/test_run_delivery.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_core_boundary.py`, `tests/test_profile_inventory.py`, `tests/test_catalog.py`, `docs/`, `catalog.json`, `profiles/`, `provenance.lock.json`, `tests/delivery_views_page/`, `hosted/delivery-viewer/` and `tests/test_delivery_views_snapshots.py`.

Provide an explicitly paired read-only entry, accessible strategy controls, readiness and a before-and-after view. Retain the lead's authorized start path and a usable conversation route. Protect every private read with short-lived revocable access scoped to the right origin, repository and delivery. Shared or inspection links grant nothing. No secret appears in a URL, log or published data.

Change origin, repository, delivery and identity independently. Exercise keyboard navigation, refresh and revocation, both themes and both widths. Inspect actual local and shared responses. Verify in `test_run_delivery_plan_preview`, `test_delivery_views_plan`, `test_delivery_views_page`, `test_run_delivery`, `test_delivery_views_hosted_projection` and the installed product. Preserve executable regression evidence for each decision boundary.

## Shared resources and sensors

One lane owns the shared catalog, inventory, profiles and generated provenance updates. Use the provenance writer. Extend existing tests. The member owns affected assertion pins and fixture inventory. Characterize existing behavior first and prove each added scenario can fail for its intended reason. Use an isolated worktree, private Python and Node dependencies, separate temporary stores, cache, ports, sessions and review checkouts. Serialize live account access with the program lead until reconciliation. Refresh any checks selected by the merge base after a move. Run changed modules, registry, provenance, profile and installed archive checks. Where a page changes, test the browser and hosted projection, actual screenshots, both themes, 375 and 1280 px, keyboard, focus and reduced motion. Use the [program evidence table](plan.md#evidence-and-test-ownership) for release and migration checks, including the exact suite before tagging.

## Out of scope

Changing another program's producer, broadening existing grants, unapproved providers, external pilot charges, public controls, unrelated changes or treating an unverified host as available.

## Finish line

- Preview shows the consequences of each choice.
- A paired operator can compare and discard a draft.
- The installed delivery retains inherited behavior and each permitted path meets its evidence requirements.

## Approval handoffs

The operator authorized implementation and delivery at program alignment on December 20. Require unbounded plan review and bounded implementation review, each with independent correctness and adversarial testing. Check the coordination thread before integration and release. Escalate scope or authority changes. Follow the program's adoption and release rules.
