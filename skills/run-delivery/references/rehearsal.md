# Compare work before starting

Ask the lead “What would run with project settings, and what changes if I ask for Thorough checks?”
The lead can answer without a new delivery, a grant, a model call or a message to another service.
Everything here is private and advisory. Closing the comparison discards the draft.

Use the same installed command in Codex and Claude Code. From the originating trusted project root,
choose the committed plan and pass the host as `codex` or `claude-code`.

```sh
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

For several subjects the lead can supply a private snapshot when those observations exist.
Under the Git common directory, use the same owner-only `delivery-strategy` directory and a regular
owner-only `DELIVERY.rehearsal.json` file. That snapshot takes precedence over the single-subject file.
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
