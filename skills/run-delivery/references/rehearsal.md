# Compare work before starting

Ask the lead “What would run with project settings, and what changes if I ask for Thorough checks?”
The lead can answer without a new delivery, a grant, a model call or a message to another service.
Everything here is private and advisory. Closing the comparison discards the draft.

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
with the lead even when the lead has a working wake. For actual work, return to the existing authorized
setup or assignment path and recheck every live condition. This command has no accept or start operation.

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
