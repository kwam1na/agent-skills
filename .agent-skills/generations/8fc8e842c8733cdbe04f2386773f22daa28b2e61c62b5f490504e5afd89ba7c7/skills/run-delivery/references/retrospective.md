# Review a completed delivery

From the originating project root use the verified installation. Choose a delivery you can inspect.
This works without a program, hosted service, active lead or study. To read a retained record,
add `--archive PATH` with the directory containing its state and journal or its enclosing archive.
Use `--json` for the private report in your own terminal. Keep that output off shared channels.

```sh example
history_tool=.agent-skills/current/skills/run-delivery/scripts/retrospective.py
python3 -I -B "$history_tool" SHOP-10
python3 -I -B "$history_tool" SHOP-10 --dashboard
```

The page reads one delivery for five minutes. Open the bare local address, choose **Pair this tab**
and type `allow` and the code from your own tab in the same terminal within 90 seconds. Never enter
a code someone sent you. Never approve a tab for the operator. Use `revoke` to withdraw access or
`quit` to stop the reader. Reloading requires a new pairing. The page has no write endpoint. It
rechecks access and the evidence revision before showing a result. If it becomes unavailable, check
the installation, selected record and private storage in the original checkout.

## Read the result

Acceptance is the last confirmed finish line. Its clock starts at record creation. The sum of
assignment-to-merge intervals can exceed elapsed time. Overlapping waits count once. A hold can
precede assignment. A missing endpoint or incompatible clocks can leave a duration unknown. If
rounds were only reported by a lane, the count can be known while the duration remains unknown.

Check results belong to the candidate that ran them. One check record can cover many tests.
Repeated failures retain separate journal numbers. The queue's copy of a failure counts once.
Failures, waivers and over-budget suites stay visible. Expand the other groups to inspect passed checks, reused
results, lane evidence and gaps. A waived failure remains a failure. A later
decision is listed by journal number so you can look it up without copying its text. Decisions alone
never establish a waiver. Confirm a release against the relevant landed commit. Delivery closure
and a published page establish neither a release nor installation nor independent verification.
When the producer has no confirmation, ask the release owner for the missing evidence.

Only local attempt receipts contribute to measured use. Partial meters, subscriptions, measured zeros
and missing observations differ. A closed delivery excludes later attempts and consultations even
if its name is reused. An unreadable start or close leaves local use unavailable. Check the journal
and the archive's closure record before interpreting those totals. Disputed amounts stay out.
The observer expires completed attempts
after 30 days on its next write. History also filters expired evidence on read and checks the private
store again on refresh. Use the kernel's `model_observation.py purge SUBJECT` only to remove that
subject's private observations deliberately. This includes pending attempts.

## Compare one study

Use the kernel’s Compare locally protocol in `$compound-delivery-kernel/references/model-policy.md`.
Supply its verified frozen directory and either the anonymous scores list or one owner-private study
in a private directory. Keep studies outside the worktree, with directory mode 700 and file mode 600.
The pilot alone is always inconclusive. A live study uses the protocol's fields and independent roster
with one exception. Omit every outcome's `receipts` field. The reader joins the original attempt IDs
to current receipts in this clone. Never copy meter values or approvals into the study.

Set the cohort and outcome `policy` fields to the digest of the registered model policy under test.
Record delivery and story on the observations. Include each retry via `previous` and each consultation
via the owner's assignment ID in `parent`. Keep owner and consultant on the same story and outcome.
Only confirmed execution matching the observed role, host, policy and pairing can support a change.
Only fields observed by the study cutoff count. A late cost leaves timely confirmations intact.
An attributable full cost still counts if the model or effort is unconfirmed. Either gap leaves the
comparison inconclusive. An omitted or misplaced retry or consultation hides the affected price per acceptance
until the roster includes it.
An incomplete or mixed-currency sample cannot establish savings. A fully metered sample below the
predeclared minimum can show an observed difference only.

```sh example
# Set STUDY and FROZEN to your private file and verified protocol directory.
python3 -I -B "$history_tool" SHOP-10 --study "$STUDY" --frozen "$FROZEN"
```

Only the operator responsible for the registered policy may vouch for the study, in their own
foreground terminal. Independently check the roster against the actual starts, selected intelligence,
policy digest, matched windows, quality scores, follow-up and any excluded work. Leave it unaudited
if you cannot check them. The command cannot authenticate the human or judge the supplied scores.
Never have a lane attest on the operator's behalf. A trusted local account controls this store, just
as it controls policy registration.

After checking, repeat the same command with `--audit-study economy --revision REVISION`, replacing
the choice with the actual selected intelligence and the revision with the exact value just shown.
The private attestation covers that delivery start, installation, registered commit, frozen protocol, study and
contributing observations. A change invalidates it. To withdraw it, run the same command with
`--withdraw-audit --revision REVISION` using the current revision. No provider call is needed.

## Save a suggestion

Add `--dashboard` to the study command. When the evidence supports a different choice, select
**Draft** with its name. Check the displayed line and enter it in the same terminal. Choose
**Refresh history** to see the saved draft. Alternatively repeat the study command with
`--save-draft economy --revision REVISION` using its exact recommendation and current revision.
Reopen history to check the saved value if the reply was lost. Always refresh after a stale revision.
Use `--discard-draft --revision REVISION` to remove it. The draft and attestation are separate
owner-only files under `delivery-history` in the Git common directory. Neither contains scores,
amounts, prompts or receipts. Remove your original private inputs by their retention deadline.

A saved draft retains the proposed project preferences only. It can remain after evidence changes.
It is never an endorsement, dispatch setting or approval. Current and future work still use the
registered strategy. Only a separately authorized policy change can change what a new delivery inherits.
