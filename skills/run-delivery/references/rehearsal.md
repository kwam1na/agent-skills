# Compare work before starting

Ask the lead “What would run with project settings, and what changes if I ask for Thorough checks?”
The lead can answer without a new delivery, a grant, a model call or a message to another service.
The comparison is private and advisory. Closing it discards the draft.

From the trusted project root, choose the committed plan and pass the host for the current session.

```sh example
# This example uses Codex. For Claude Code, replace --host codex with --host claude-code.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/rehearse.py --plan docs/plans/customer-credit.md --host codex --project
```

Replace `--project` with `--assurance thorough` for the second reading. The operator need only name the
change. Keep all mandatory limits. Omitting preferences keeps inherited project and program settings.
Use `--project` to ignore program preferences while keeping program restrictions. For existing work use
`--delivery KEY` in the lead checkout instead of `--plan PATH`. Active assignments keep their choices.
The reader checks the ordinary lead and separate delivery folders. If the record is missing, redirected,
custom or in both places, have the lead verify the live order and authority before relying on them.
If the installed command is absent, tell the operator the feature is unavailable on that installation.
Continue the existing authorized workflow.

- Set `--intelligence` to `economy`, `balanced` or `quality`. These target the required minimum, the role target
  or the strongest eligible class. A floor is a lower bound. Confirm model and effort on the actual host.
- Set `--autonomy` to `supervised`, `guided` or `autonomous`. Supervised adds a decision at each assignment.
  Guided asks for strategy acceptance and integration. Autonomous needs explicit delegation. Keep every
  mandatory checkpoint and the plan's own approvals. A preview never answers one.
- Set `--assurance` to `standard`, `thorough` or `critical`. Thorough adds an independent review of the
  highest-risk change. Critical also adds an independent adversarial assessment and a human decision on
  current evidence. Preserve the workflow's required reviewers. Advice cannot satisfy a check.
- Use `--preset NAME` for a registered combination or `--concurrency N` for a narrower limit.
  For ambiguous intent use `--ambiguous` and clarify the outcome in conversation.
- The lead can add `--risk SHOP-12=financial` to show why recording credit requires at least Advanced.
  Add another flag for each additional risk. Omitting a risk cannot remove a trusted requirement.
  A new risk invalidates earlier approvals and authority for the changed task. A missing observation
  leaves other risks, capacity and actual model availability unverified.

Read the first decision and the work that could start after a fresh check. Review the changed approvals,
checks, lane order and any unverified roles. If operator reachability is missing, monitor **Needs you**
with the lead even when the lead has a working wake. For existing work, keep its authorized workflow.

## Approve a starting proposal

Ask the lead to compare a new delivery with your choices. Confirm who can run the
work and whether the host can actually apply the proposed model and effort. If the
host lacks a [trusted driver](#connect-the-host-driver), keep the preview as a draft.
The installed commands provide the checks and the handoff to that driver. They do
not include a native agent service.

Start in the original trusted lead checkout, after committing the delivery setup
and before `lead-init`. Use the normal record location, a registered select policy
and current [private observations](#private-inputs-for-the-originating-lead). Keep shared records,
custom record locations and unverified pairings advisory.
A higher assurance level needs current independent evidence at integration.
Verify the conditional receiver and approval readers below before enrolling.
Without them the lead must handle integration manually.
Off and observe keep their existing behavior.

Verify the executor and both independent reviewer pairings for each story.
Choose one autonomy setting across the delivery. The session limit includes
waiting lanes and reviewers. A limit of three leaves one execution slot and
reserves two for the required pair. Additional required lenses need additional
slots. A separate specialist can start only with spare capacity. When two
reviews compete, the first reserves its whole set until those sessions end.

```sh example
# Use the host in your actual session. Run one of these comparisons.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/rehearse.py --delivery SHOP-10 --starting --host codex --intelligence quality --autonomy supervised
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/rehearse.py --delivery SHOP-10 --starting --host claude-code --intelligence economy --autonomy guided
```

1. To prepare observations privately, add `--json` and use the returned `source`.
   Compare again after the lead supplies current facts. Verify the stories, lanes,
   host, pairings, limits, known costs, holds and remaining approvals.
2. Repeat the exact comparison without `--json` and add `--accept REVISION` using its
   **Approval revision**. In the original interactive terminal, review the scope and
   type `approve` yourself. Return leaves it unapproved. Never paste a relayed answer.
   This approves the strategy alone. A new delivery keeps its own choices even
   when other deliveries use the same registered policy.
3. Run `lead-init`. A held story stays unassigned. Under Supervised, approve
   each requested assignment in the same trusted checkout, then repeat
   `lead-assign` or let the supervisor release its queued assignment. Guided
   still stops for exceptions. Autonomous needs a current explicit delegation.
   Keep all mandatory checkpoints and integration decisions.

If initialization stops before the first record is complete, repeat `lead-init`
in the original checkout. It verifies the original seed and any initial write.
Keep an existing or changed record intact for reconciliation. If a waiting lane
starts after you approve a new launch, repeat consent for the actual session
before sending a message.

```sh example
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/admission.py consent --delivery SHOP-10 --lane lane-1 --subject SHOP-12
# For an empty lane only, a separate decision permits the waiting session.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/admission.py consent --delivery SHOP-10 --lane lane-2 --waiting
```

For an expired observation or a verified base advancement, ask the driver for the
current source with `admission.py scope --delivery KEY`. Add `--integration` in the
registered lead checkout for the final review after every story has settled.
The command reads the current target from the configured Git remote. Refresh
the snapshot's source identity, exact subject scopes and grants for this reading.
Repeat assignment for a changed scope. A changed plan, cost, policy, operator or
pairing requires a fresh proposal. Keep the original pin and pending work intact.
Store the owner-only approval and operation ledger under the common Git directory
in `delivery-strategy/approved`, alongside the original `model-selection` work
snapshots and markers. Never publish them, replace them with a draft or remove
them to bypass a hold.

## Connect the host driver

The adopter supplies a trusted Python driver in the originating installation.
Import `admission` from that installation's `skills/run-delivery/scripts` directory.
Use the private receiver only when the actual host supports the selected native
controls, isolated context, accurate receipts and session identity. A prompt
cannot change a host's model or effort. See `skills/compound-delivery-kernel/references/model-policy.md`
for the bounded host evidence. Neither host's configured name proves control
or confirmation on a particular surface.

```python example
# On Codex use the verified Codex receiver and live["host"] == "codex".
# On Claude Code use the verified Claude Code receiver and live["host"] == "claude-code".
# The driver supplies current host facts and its own trusted receiver.
# Include every outstanding assignment to this lane on its first launch.
receipt = admission.dispatch_lane(delivery, lane, ["SHOP-12", "SHOP-13"], live, receiver)
# An already running lane gets one message in its original session.
# For a separately authorized empty lane pass [] and waiting=True.
```

- Call from the original lead checkout. Supply kernel launch facts with
  `role="executor"`. For continuation include the host-confirmed `inherited`
  pair unless already confirmed for that session. A blocked request raises
  `admission.Held`. Follow its instructions without issuing a native call.
- Your `receiver(request)` receives the exact `operation`, `delivery`, `work`,
  `subjects`, `host`, `surface`, `action` and `arguments`. A lane also carries
  `lane`, `waiting` and the approved `assignments` with their revisions, notes,
  file grants and base. Deliver only those instructions and the lane brief.
  For `start` apply exactly the provided native arguments once. For `message`
  send only to `session` with empty arguments. Never launch again or charge
  another launch for a message. Record private observations separately.
- After the host accepts, return `{"status":"received","operation":"…","session":"…"}`
  with the same operation and the actual session identifier. Add `confirmed`
  with `model` and `effort` only when independently reported by the host.
  A receipt acknowledges delivery. It cannot qualify a result. If the lane tried
  `lane-start` before that receipt, retry that command in the same session after
  confirmation. Uncertain replies keep the slot and block redispatch. For an
  idle ended session call `release_idle(delivery, latest_operation, inspect)`.
  The trusted status reader must verify the operation and session and return
  those values with `status="ended"` and an independent `evidence` reference.
- For story and integration reviewers call
  `dispatch_review(meta, preparation, lens, live, receiver)` with the prepared
  metadata path and identifiers. Omit the role. Use `resume=True` for the same
  reviewer. Give that reviewer the returned request's `prompt` verbatim.
  Keep the unique `attempt` and `result` path. Qualify the final native response
  with the printed `review-model qualify` command after checking the exact file.
  For a completed response without a valid result, qualify with `--invalid-result`.
  Resume the same confirmed reviewer with `resume=True, replace=attempt` for
  a fresh result path. Keep the previous bytes. After a preparation restart,
  resume the reviewer with the new preparation and omit `replace`. A conflicting
  final model or effort still holds the review. Reconcile it with the lead.
  If storage failed before reservation, restore the original files and repeat
  the exact driver request. Only an intact record showing no reservation lets
  the driver finish that attempt. A missing host reply always requires
  reconciliation before further work.
- From the owning story checkout use
  `dispatch_advice(delivery, story, obligation, data, receiver)` with the
  consultation fields in the skill guide. The approved specialist must be
  stronger and read-only. Respect `readOnly` at the host. Return its final
  answer through the same API. Advice leaves approval with the owner.

## Change or recover approved work

Use the original lead terminal. Check the named task and what continues before
confirming. Omit the subject to pause a delivery. Add `--serve` to pair a private
tab for just that change. Check its code yourself. Use `allow CODE` for reading
or `answer CODE` for this one control. Use `revoke` to close access.

```sh example
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/controls.py pause --delivery SHOP-10 --subject SHOP-12 --serve
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/controls.py show --delivery SHOP-10 --subject SHOP-12
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/controls.py limit --delivery SHOP-10 --slots 3
```

- Use `pause` and `resume` for new assignments and starts. Running sessions
  keep their claims. A lower limit never evicts work. Restore it only within
  the approved ceiling. Use `hold` and `release` for integration alone.
- Raise review with `thorough` or `critical`. The latter adds adversarial and
  human review to the independent assessment. Use `advice` on a story to ask
  its executor to use the read-only consultation above. It never counts as review.
- Request `cancel`, `restart` or `reassign` on one issued assignment. These
  requests block new work. Have the host stop that session and verify the
  work, files, external effects and ownership before clearing its claim.
  Shared sessions or queued work require separate reconciliation with the lead.
  After a confirmed stop, use the original assignment command on the same lane
  for restart or the new lane for reassignment. Confirm its new revision.
  For a different model, stop and replan under a new delivery identity.
  Record which evidence still applies and which reviews must be repeated.
- After a lost reply use `show` and the trusted reader below. A confirmed
  temporary failure with no effect permits one more attempt. Use `retry` on
  that story for fresh consent unless Autonomous delegation still applies.
  Keep the original assignment and note until the retry has been resolved.
  Dispatch through the same driver. An unknown outcome never permits retry.

Import `controls` from the installed scripts beside `admission`. Use an independent
status reader. Each reader receives a query and returns the exact query as
`identity` with a verified `evidence` reference. Never derive proof from a receipt
on the page. Keep the original operation id at the receiver.

- Call `controls.reconcile(delivery, subject, inspect)` after the host confirms
  a stop. Check every operation in `attempts` for the named session, including
  its initial launch and subsequent messages. The reader must verify `acknowledged`, `work`, `files`, `effects`,
  `ownership` and `claimCleared` separately and return true for each.
- Call `controls.settle_dispatch(delivery, operation, inspect)` for an uncertain
  assignment. Return the received host receipt with the original envelope as
  `request`. For a proven temporary failure return `status="temporary"` with
  `fenced` and `noEffect` true only after preventing a late original call.

### Conditional integration

Use the adopter's trusted in-process receiver. Do not load it from the
candidate. No receiver ships here. The ordinary queue commands cannot make
the conditional guarantee for enrolled work. Keep automatic integration off
until the installed writer can also verify merge waits and confirm that the
approval journal matches the delivery file. Complete mandatory start approvals
before accepting a fresh preview.

```python example
from pathlib import Path
import controls
import merge_queue

runner = merge_queue.Runner(Path.cwd(), record, remote=remote, base=base, conditional=receiver)
results = runner.run_command("run", [story])
# Only after all stories settle and the integration review and suite pass:
controls.promote(delivery, receiver)
```

The driver supplies `conditional_heads = True` only where it can atomically
verify both refs. For `move`, `ready`, `merge` and separately `promote`,
`inspect(request)` returns the same `request`, a Unix seconds `expiresAt`,
and independent current `authority`, `checks` and `review` verdicts. Include
`facts` by story with the exact requested scopes, fresh operator grants,
assessment records and applicable integration and human decisions from the
strategy resolver. Retain its registered delivery identifier. Use the current
assurance level. A waiver counts only within its approved scope.

In `apply(request, evidence_digest, authorize)` wait for any rate limit first.
Verify the report digest, current permissions and refs at the receiving boundary.
Call `authorize()` exactly once immediately before committing the conditional
transaction. Stop on refusal. Use its returned operation id for deduplication.
For a move compare the handed branch and base before installing the checked
candidate. For later actions compare the candidate and base. Return `operation`,
`status="applied"` and `evidence` only after independent confirmation.
Use `controls.reconcile_forge(delivery, operation, inspect)` on a lost reply.
Return `status="applied"` or, only for a fenced non-effect, `status="absent"`
and `fenced=True`. Recheck all evidence before any new attempt.

If the branch moved or the draft became ready before a later refusal, run
`runner.run_command("run", [story])` again after clearing the refusal.
Recheck the candidate and target. For a completed step include `applied` in
the inspection result with `operation`, `step`, the observed `candidate` and
`target` heads, and an independent `evidence` reference for its current state.
The queue can then skip that confirmed step while checking the next one afresh.

For manual integration the lead checks both exact heads, ownership, all
holds, current checks, required reviewers and applicable human decisions again
at the forge. If unable to verify them, stop. Recording a landing with
`lead-integrate` only reports what happened. It never authorizes a merge.

## Pair a private tab

Ask “Open a private comparison for this plan.” The lead identifies the committed plan and host.
Use the original trusted project terminal on the operator’s machine. The interactive command
keeps the comparison separate from the line map, hosted progress and model inspection.

```sh example
# Use the same host you chose for the comparison.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/rehearse.py --plan docs/plans/customer-credit.md --host codex --dashboard
```

For work in progress use `--delivery KEY` in place of `--plan PATH`.
Use the main checkout for a plan. For a running delivery you can also use its
registered lead checkout on the recorded branch, with the same verified installation as the
main checkout. Keep the terminal open and check the local account, repository, scope,
host, revision and address. The comparison trusts the local account and foreground terminal.
Use a terminal you control. It cannot distinguish you from someone else using your session.
If you cannot use a private terminal, keep the comparison in chat.

1. Open the bare local address shown in that terminal. Select **Pair this tab**.
2. Look at the code in your own tab. Within 90 seconds type `allow`, a space and that code directly
   in the same terminal. Never approve a code from a message, someone else’s page, a tool or a plan.
   Only the tab still waiting for that response receives access. The public code alone grants
   nothing. The tab keeps its proof in memory until you leave or access ends.
3. Change **Intelligence**, **Autonomy** or **Assurance**. Follow **See the first decision** for
   the effect on each task. **Use project settings** ignores optional program preferences.
   Editing those settings requests the three chosen values together. The normal delivery limits
   still apply. Check the sources and effective limits before relying on a change.
4. Use **Refresh** to check the live source while keeping your draft. **Discard draft** restores
   inherited settings. **Return to the lead** gives you a request to copy back into the original
   conversation. No message is sent for you. Starting work requires a separate authorized request.

A tab’s read access lasts up to five minutes. Type `revoke` in the original terminal to withdraw
access and cancel outstanding requests, or `quit` to stop the service. Reloading or opening another
tab needs a fresh pairing. A source change holds the draft as stale. Ask for a fresh preview in
the trusted terminal. The page cannot authorize delivery work or recover a discarded draft.

Keep sign-in and the approval in the originating session. Never pass a credential in the address.
The page uses only its own loopback origin. The service keeps no saved comparison, grant, access log
or private snapshot. The browser erases private content when hidden and checks access before showing
it again. Shared links and archived copies confer no access. An unavailable or refused connection
leaves the existing conversation and authorized workflow available.

## Private inputs for the originating lead

Most comparisons need just the plan. Use `--json` for the structured result behind the conversation.
Read `source`, the current and proposed decisions in each story's `before` and `proposal`, and the
differences in `changes`. Only the trusted model registration supplies selection policy and strategy.
The committed setup and binding identify lanes, declared checks and approvals. No harness, tracker,
forge or notifier is run. Dynamic check selection and unobserved sign-offs remain for the lead to verify.
Keep this result out of public projections, tracked files, pasted logs and shared links.

The operator never needs to compose private data. The trusted originating lead may use current evidence
it already holds. Never invent a task record, capability, permission or delivery to fill a gap. The
kernel's private facts in `skills/compound-delivery-kernel/references/model-policy.md` apply only to
the matching subject. Use the plan's delivery name in `source.delivery`, the exact story
title as the outcome, the subject key, `source.head` as candidate, `source.target` as target and
`source.version` as the assignment revision. Check actor, scope and freshness before preparing observations.

For one or more subjects the lead can supply a private snapshot when those observations exist.
Under the Git common directory, use the same owner-only `delivery-strategy` directory and a regular
owner-only `DELIVERY.rehearsal.json` file. A standalone strategy file lacks the exact proposal
identity and observation time. It stays available to the strategy command only. Without a
current snapshot the rehearsal shows what still needs to be verified.
The reader never creates, changes or publishes either. Use a trusted session on the originating machine.

- Set `version` to 1, `source` to the command's `source.identity`, `actor` to the intended operator's
  opaque identifier and `observedAt` to the actual observation time in Unix seconds. Use only current
  observations. They expire after five minutes or at an earlier `expiresAt`. A changed checkout,
  registration, delivery revision, installation or selected host requires a new reading.
- Map each observed subject in `subjects` to its own kernel facts. Omit unknown subjects. Use only
  pre-existing grants on their original scope. Include `signIn` as `verified` or `required` only when
  confirmed. `installation` can mark a `missing` or `unknown` installation. Never include a credential.
- A `meter` can report `unavailable` or a measured nonnegative `value`, three-letter currency `unit`
  and `full` or `partial` coverage in `coverage`. For an estimate use `estimate` with the exact comparison's
  `revision`, a short `source`, ordered `range` of two nonnegative numbers, currency `unit` and explicit
  `coverage`. Attach it to that same reading. A different proposal requires a new estimate.
- For registered messaging, `source.route` identifies the exact setup. A verified `notification` needs
  that `route`, the intended roster member in `recipient`, a current `observedAt`, `result` of `reached`,
  `independent` true and an opaque `record` referring to independent confirmation for that recipient.
  A successful process exit proves none of this. Report a failed send as `failed`, a missing listener
  as `no-listener` or a lead wake alone as `leadWake` true on the snapshot. Never send a test message
  during rehearsal.

## Program changes

Choose one trusted main checkout for the program. In its private terminal run the
following installed command first.

```sh
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/program_controls.py shop identify
```

Record the printed `writerId` in the trusted program registration. Only that checkout and
account can enroll. A clone has a different identity even at the same commit. Other seats
must reach the enrolled writer. Shared records without a common admission writer remain unavailable. A hosted
report never grants access. The hub distinguishes a reviewed plan from permission to start.

At the operator-registered commit, `.agents/program-controls.json` maps each program name to
`writerId`, `plan` (repository-relative plan path), `members` (delivery keys mapped to their exact plan paths)
and `actions` (a list drawn from `pause`, `resume`, `limit`, `inspect` and `default`). Author the roster
independently of discovery. Keep the account, approval, receipts and checkout location private.
At that commit in the main checkout, run the following installed command with a program name
and `enroll`. Read the entire roster and permitted actions before confirming. Registration lasts
one hour. Repeat `enroll` to renew it. Use `revoke` there to withdraw it. A new enrollment
after withdrawal needs fresh member permissions and a new default. A different owner or
registered roster cannot inherit the old program’s permissions, defaults or unfinished changes.
Reconcile earlier work before changing the registration.

```sh
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/program_controls.py shop enroll
```

In each approved lead checkout, replace `enroll` with `permit --member KEY --allow pause`.
Repeat `--allow` for additional permitted delivery actions. This permission expires after five
minutes. Repeat the same `permit` in the member terminal after renewing the program to
extend the original permissions. Then run `--recover` at the original writer to check
outstanding effects. A changed action list or withdrawal needs a new preview. Use `withdraw --member KEY` to remove it sooner. Return to the main checkout and replace
`enroll` with the proposed action. By itself it prints a preview. Add `--serve` to pair a tab
for the displayed action, or `--confirm` to check and approve in the original terminal.

- `pause` holds new starts and leaves work in progress alone. Use `resume` to lift that hold.
- `limit --slots N` narrows each eligible delivery within its approved capacity. It gives no
  shared capacity guarantee.
- `default --intelligence balanced` proposes a preference only for listed future deliveries.
  Explicit choices take precedence. Existing approvals keep their settings.

For a **shared launch allowance**, choose it before approving any participant. Add
`budget` and `inspect` to the registered actions and a `budget` object with two
positive integers, `launches` and `concurrent`. For example, choose 20 launches
and four simultaneous sessions. Read the limits at approval. Grant both actions in
each original member terminal. Renew permissions before expiry. A withdrawal or
missing writer holds even messages. Renewing never resets spend.

The trusted host must call `program_controls.enroll_driver(name, receiver)` after
initialization and before any dispatch. Its read-only `receiver.coverage(identity)`
must independently verify every pinned participant and return that exact `identity`,
a stable `driver` revision, `exclusive` true and the ordered `routes` list
`executor`, `review`, `retry`, `consultation`, `recovery`, `message`. Verify
that each route can reach the same writer, cannot bypass it, starts at most one
session per reservation and never substitutes a launch for a message. The check
runs under the writer lock and must never call the writer. Refuse enrollment if
any seat or alternate route cannot provide that guarantee. A separate repository,
an old approval, missing membership evidence or an unsupported host cannot join.

Check `inspect` in the terminal or its paired tab. At 75% and 90% review the
remaining launches before issuing more work. At 100% only existing sessions
can continue. Completion frees concurrent capacity. A retry or consultation
that starts a session spends another launch. Messages spend none. Keep
unconfirmed starts reserved across restart. Use the trusted host status reader
with `controls.settle_dispatch` to confirm receipt or prove fenced absence
before reuse. If a member reservation persisted but the shared write failed,
prove fenced absence for the exact operation, then repeat `enroll_driver` with
the original receiver to reattach its evidence. Restore missing evidence from
the original writer. Never clear a ledger to retry.

If the specialist was staged but never reserved, repeat the identical owner
request after capacity returns. After a proven fenced absence, name the absent
review attempt in `replace`, or repeat the identical specialist request with
its absent `attempt` in `data`. The writer checks authorization again and
issues a fresh identity. A closed member can renew only accounting and
inspection together to keep its spend visible to active siblings. Money and
tokens remain monitoring only.

Until the installed membership reader verifies every link, record and publisher, the preview
lists gaps and confirmation stays unavailable. Repair the roster or ask the lead to refresh the
missing report. A changed selection needs a new preview. If confirmation was interrupted, use
the same action and value with `--recover` in the original terminal. Read each result. Accepted
means the request was saved. Confirmed means the writer has a receipt. An unknown result requires
a receipt check before any retry. A member whose permission or identity changed stays held.
If a held member can no longer match the original revision, repeat the same command with
`--retire-held` instead of `--recover`. Confirm at the registered writer. This closes only
unapplied requests and keeps confirmed effects, including pauses. An unknown outcome without
its original receipt blocks retirement. Restore the original writer and check that receipt.
After withdrawal, enroll again with the same registration to retire outstanding work. A fresh
enrollment cannot retry old requests. Renew member permissions and preview `resume` separately
to lift confirmed pauses.


To review decisions privately, enable `inspect` separately in both the program and the member
permission. Use `inspect --serve` in the main checkout, then pair with `allow CODE`. Question
references lead back to the member terminal. They never authorize an answer. To open one
member’s installed retrospective, add `--history KEY`. Pair one program tab first. Follow the
member’s history link and use `history KEY CODE` in the terminal for its separate read-only
pairing. Keep the original terminal open. Use `revoke` there to end both. If unavailable, check
the history reader in the member’s originating installation.
