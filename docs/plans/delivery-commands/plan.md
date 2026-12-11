---
title: Run a delivery's commands without stopping to work around them - Plan
type: feat
date: 2026-12-08
topic: delivery-commands
reviewSlug: delivery-commands
execution: code
status: approved
approved: 2026-12-08
---

# Run a delivery's commands without stopping to work around them - Plan

## Goal

A lead and its lanes run a delivery's mechanical steps (setup, base sync, review rounds, checks, hand-off, acceptance
and close) as commands, and no step makes them stop, hand-edit a record or type a workaround. Each backlog item below
records one place where a recent delivery did stop. This program delivers all of them, as eight epics, each its own
delivery.

The operator asked for this on 2026-12-08. This plan is the program plan: it names the epics, what each holds and the
order they can run in. Each epic gets its own plan in this folder, in the delivery format, before it is delivered.

## Where the items came from

On 2026-12-08 the tracker's backlog for this project held 110 items. 47 of them change a `run-delivery` command or the
step around it. Each was read in full, with its relations, against main at `dfc43cb`.

- 40 are delivered here as written or merged with a duplicate.
- 4 are duplicates folded into another item: V26-3511 into V26-3609, V26-3526 and V26-3529 into V26-3839, and V26-3642
  into V26-3804.
- 3 are left out: see Out of scope.
- 1 item outside the 47 is added: V26-3687, which V26-3688 says to land with it.

What the reading found that the items don't say:

- **Half done.** V26-3639's "leave untracked files alone" half shipped with V26-3841; its "any checkout at the base's
  tip" half is open. V26-3647's guards already run in `lead-push`; running the setup checks when a push touches gates,
  the binding or `prepare` is open. V26-3430's brief half shipped in v3.2.0; letting `reduce` skip a closed finding is
  open. Each story below is the open half only.
- **Filed three times.** V26-3839, V26-3526 and V26-3529 are one refusal in `lead-sync` ("merged commit is not
  reachable from the prepared base") met in three deliveries, with three proposed repairs.
- **Filed twice.** V26-3609 and V26-3511 ask for the same prepare and reduce commands for the integration review.
  V26-3950 is the first half of V26-3842.
- **Contradicting.** V26-3804 refuses a delivery whose headline is only its key. V26-3642 warns and goes on.
- **Children of closed epics.** V26-3860, V26-3671, V26-3674 and V26-3677 are open under epics that are Done. They move
  under this program's epics.

## Epics

| # | Epic | Scope | Depends on |
| --- | --- | --- | --- |
| 1 | [V26-4111](setup-start.md): Start a delivery from where the work is | `lead-setup --integration` starts from any checkout at the base's tip, from a named ref with open pull requests merged in, or stacked on another epic's unmerged candidate. Its untracked-file check reads quoted paths, and a test proves where it stages the binding. Items: V26-3860, V26-3639, V26-3840, V26-4061, V26-3475, V26-4129. | none |
| 2 | [V26-4112](setup-content.md): Refuse an under-described delivery at setup | Setup requires a headline and drafts the outcome, stops on a story without the ticket template's sections, and the plan's aligned review names the tracker's ticketing skill. `lead-push` publishes setup commits before `lead-init` and runs the setup checks when a push touches them. `lead-plan change` amends a decision. Items: V26-3804 with V26-3642, V26-3688, V26-3687, V26-3579, V26-3647, V26-3433. | 1 |
| 3 | [V26-4113](base-moves.md): Move a base without losing reviewed work | `lead-sync` moves a base whose stories were squash-merged, and a prepared move can be abandoned. A lane brings a reviewed story onto a new base without reworking the merge, a region is granted at the lane's fork point, and the lead moves a running delivery onto its own integration base. Items: V26-3839 with V26-3526 and V26-3529, V26-3949, V26-3951, V26-3629. | 1 |
| 4 | [V26-4114](review-rounds.md): Run every review round through commands | The integration review's rounds are prepared and reduced by commands, a lens's final message is saved to its result path by a command, and the brief and `reduce` say how to carry a deferred or closed finding. The lead grants a story's solution note at assignment and one round past the bound. Items: V26-3609 with V26-3511, V26-3677, V26-3430, V26-3981, V26-3984, V26-3813. | none |
| 5 | [V26-4115](check-selection.md): Select the checks a change needs, and hand off what ran | The reader map covers the journal-shape test, the lead's and the lane's proposals name the checks that read a change, and lens checkouts are prepared for them. `--checks` is explained where it is refused, kept on a requeue, and a lane hands off a gate the lead accepted as blocked. Items: V26-3674, V26-3983, V26-4063, V26-3671, V26-3950, V26-3980, V26-3435, V26-3592, V26-4130. | none |
| 6 | [V26-4116](check-failures.md): Say what a failed check found, and whose failure it is | A failed check records what it found in a shape any repository's runner can fill, and `lead-suite` names its failing check. The lead routes a candidate past a check the base itself fails, and a base re-run of a check the base doesn't have stops the candidate, not the base. Items: V26-3556, V26-3982, V26-3842, V26-3948, V26-4131, V26-4138, V26-4139, V26-4156. | 5 |
| 7 | [V26-4117](lane-checks.md): Give lanes the checks they improvise today | A lane formats through the delivery, not a git hook. It proves its specs kill named mutants with a command. The lane ruling allows a lane to run as a subagent when the host can't start sessions, and the guide says how such a lane runs an in-app check that needs a sign-in. Items: V26-3652, V26-4062, V26-4064. | 5 |
| 8 | [V26-4118](close-and-wait.md): Close a delivery cleanly, and keep the lead's wait heard | The close never waits on tracker posts and leaves no checkout, branch or duplicate follow-up behind, and a blocker on a subject that isn't a ticket is posted to the epic. The lead's wait keeps listening across wakes, and a wake nobody reads holds the lead's stop. Items: V26-3806, V26-3762, V26-3437, V26-3615, V26-3646. | none |

Each epic is filed in the tracker, with its items as sub-issues. None has its plan file yet, so each row is a Proposed
line on the hub until its plan is written.

## Why these epics

Each epic is one part of a delivery's life, so its stories share commands and a lead reads one part of the tool to
deliver it. Nearly every story edits `skills/run-delivery/scripts/run_delivery.py`, so the split also keeps two epics
out of the same functions:

| # | Functions and files it mostly changes |
| --- | --- |
| 1 | `integration_checkout`, `setup_head` |
| 2 | `draft_delivery`, `lead_push`, `lead_plan`, `plan-review reduce` |
| 3 | `lead_sync`, `lead-authorize-base-merge`, `skills/orchestrate-work/scripts/region_ownership.py`, `merge_queue.py` |
| 4 | `review_prepare`, `review_reduce`, `lead_integrate`, `lead_assign` |
| 5 | `check_ids`, the selection proposal, `requeue`, `handoff`, `.agents/orchestration.json` |
| 6 | `lead_suite`, `merge_queue.py`'s base re-run, `journal-kinds.json`, the delivery views |
| 7 | a new `format` command and its declaration in `.agents/run-delivery.json`, a new mutant command, `skills/orchestrate-work/SKILL.md` |
| 8 | `lead_close`, `lead_cleanup`, `followups_step`, `tracker_publisher.py`, `lead_wait`, `lead_may_stop` |

The dependencies are the ones the code forces:

- **2 after 1.** Both change setup. Epic 1 changes what commit setup starts from; epic 2 changes what setup drafts and
  refuses, and reads the plan from the start epic 1 settles.
- **3 after 1.** Moving a running delivery onto an integration base (V26-3629) uses the same start rules, and its
  ask-at-setup step sits in the function epic 1 rewrites.
- **6 after 5.** V26-3842's declaration of a known base failure builds on a requeue that keeps its checks (V26-3950).
- **7 after 5.** V26-3652's own text says formatting is to be reworked as a check in the model epic 5 completes, and
  its hand-off refusal joins the one V26-3980 changes.

Epics 1, 4, 5 and 8 depend on nothing. Epics 3 and 4 touch neighbouring rules (a story brought onto a new base, and a
round granted past the bound) but in different functions.

## Decisions recorded here

The operator ruled on these on 2026-12-08, and on the eight epics and their order. Each epic's own plan is written
against them.

1. **A headline that is only the key is refused, not warned about.** V26-3804 is the later item and says "never falling
   back". V26-3642's warning is kept for a missing outcome only, and its `outcome` drafting and `config.md` text are
   delivered.
2. **A squash-merged story is recognised by the commit the queue recorded landing.** The queue records `landedSha` per
   merged item (V26-3839). For a record made before that, `lead-sync` accepts a change request the forge shows merged
   into the base (V26-3526). V26-3529's constraints hold for both: reviewed identity stays exact, and a missing outcome
   is still refused. The command to abandon a prepared move comes from V26-3526.
3. **The integration review's commands are `lead-integrate review-prepare` and `lead-integrate review-reduce`,**
   V26-3609's names, since `lead-integrate` now exists. V26-3511's tracker post on the epic, guide text, refusal from a
   lane checkout and end-to-end row are added to it.
4. **One failure shape.** V26-3556's runner-neutral shape is settled first, and V26-3982's `lead-suite` summary is
   written in it. No second format.
5. **Each item's own either-or is settled in its epic's plan,** not here: V26-3984 (name the note at assignment, or
   treat a new note as the lane's), V26-3437 (post to the epic, or refuse up front), V26-3646 (three options),
   V26-3983 (drop the id, or refuse with the reason), V26-3951 (anchor the claim, or accept it at the check), V26-3435
   (derive the proposal, or say it in the guide) and V26-3629's command name.
6. **Merged duplicates are closed as duplicates** of the item that carries them, when their epic's tickets are filed.

## Out of scope

- **V26-3428 and V26-2348.** The checks epic absorbed both, and V26-3673 exists to close them. What V26-3428 asked for
  beyond what shipped (a `cost: cheap` field, a ceiling, guards inside `review-prepare` and `lead-accept`) was left out
  by that epic's decision and is not reopened here. V26-2348 is the harness runtime's gate, not `run-delivery`'s.
- **V26-3349.** Its own text holds it until reviewer failures prove common enough to pay for it.
- **Backlog items beside these that the program doesn't take:** the stop hook (V26-3635, V26-4032), a lane working on
  an unstarted story (V26-4031), waking the lead for load (V26-3952), and reusing checks across a moved base
  (V26-3812). Each is its own outcome. V26-3812's plan, when written, may change how epic 5's proposals find readers;
  epic 5 uses the reader map as it stands.
- Other backlog items about the live and hosted views, releases, the harness runtime's scoped checks and test
  steadiness. The view changes the items above name in their own acceptance criteria, and the releases the Releases
  section describes, are in scope.

## Finish line

The program is complete when all eight epics are on main and a release carrying them is applied to this repository's
own generation. For each epic, its own plan's finish line holds, and every item its row names is Done or closed as a
duplicate.

## Order

Dependencies allow four epics at once. Shared files and one machine do not: every epic edits `run_delivery.py` and
refreshes `provenance.lock.json`, and each delivery's full suite takes the machine's budget. Two epics at a time:

| Wave | Epics | Why now |
| --- | --- | --- |
| 1 | 5 and 1 | Epic 5 opens with the missing reader entry (V26-3674), which every later epic's checks rely on. Epic 1 unblocks 2 and 3. |
| 2 | 4 and 2 | Epic 4 holds two of the Medium items. Epic 2 follows epic 1 in the same functions. |
| 3 | 6 and 3 | Epic 6 holds the only High item (V26-3982). Both change a record's shape. |
| 4 | 8 and 7 | Neither is waited on. |

An epic cut while another is unmerged names its base in a `Cut from` column, added to the Epics table then.

## Releases

Each epic's plan says whether it changes a record's shape. As written, five do:

- epic 2: the tracker snapshot gains a story's sections and the epic's outcome
- epic 3: `landedSha` on a merged item, a journal kind for a delivery moved to another base, and a forge operation
- epic 4: a journal kind for a round granted past the bound
- epic 6: the failure shape, a journal kind for an excused check, and a state field for known failures
- epic 8: two facts on a recorded decision, for a finding carried into a merged story

Epics 1, 5 and 7 change none. One release per wave carries the wave's epics. Wave 1 is an ordinary release. Waves 2, 3
and 4 each hold a shape change, so each goes out as a release candidate first, is applied here, and is promoted on the
same commit.

## Sensors

Each epic's plan names its own. For every epic:

- `.venv/bin/python scripts/validate-registry.py` and `.venv/bin/python scripts/update-provenance.py --check`
- the test modules its stories name, then `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json` on the integration candidate
- the suite stays inside `tests/suite-budget.json`: an epic that adds tests makes its own or others cheaper in the same
  change

## Corrections since approval

Writing the epic plans on 2026-12-08 corrected three things in this plan, none of them a ruling: which epics change a
record's shape (Releases), and epic 6's wording for a check the base doesn't have.

On 2026-12-09 the operator added three items after a load-sensitive test stopped V26-3983 in epic 5's queue and its
re-queue ran every check again. V26-4129 makes the two load-sensitive supervisor tests wait for what they assert, in
epic 1, on the lane that owns their module; until it lands, both are declared flakes, so a failure costs one retry, not a
stop. V26-4130 keeps a stopped run's passed checks when the lead re-queues the candidate at the same head, in epic 5
after V26-3950. V26-4131 retries and re-runs only a check's failing tests where the binding says how to run named tests,
in epic 6, since it needs V26-3556's failure shape.

The operator ruled on 2026-12-08 that subagent lanes are allowed: "When working over remote control, this app doesn't
allow starting sessions which is why we allow subagents so deliveries can happen." The standing lane ruling says a lane
is never a subagent, and a host that can't start sessions starts no lane. Epic 7 amends it, narrowly: a lane runs as a
subagent only when the host can't start or message sessions.

On 2026-12-09 the operator added V26-4156 to epic 6, beside V26-4138, after epic 4's close-out showed the merge queue's
`serve` refusing to run while the lead's integration suite held its checkout under the work folder.

## Approval handoffs

1. The operator ruled on the decisions above and on the eight epics and their order on 2026-12-08.
2. This plan's review aligned in two rounds, and the operator approved it on 2026-12-08.
3. Each epic is filed in the tracker with its stories moved under it, and its plan is written, reviewed and approved
   in this folder before its delivery is set up.

## Risks

- **One file.** `run_delivery.py` is 20,465 lines and nearly every story edits it. Within an epic, stories that share
  a function run in one lane, in order. Across epics, the second of a wave takes the first's merge at its own
  integration step, where the target is merged into the candidate and reviewed (`lead-integrate merged`). Until epic
  3's release is applied here, no epic runs `lead-sync --merge` on a base that holds a squash-merged story, because
  that command refuses such a base today (V26-3839).
- **Stale line numbers.** Several items cite lines that have moved. Each epic's plan re-reads the code at its own base.
- **Size.** Seven stories need a design of their own: V26-4061, V26-3629, V26-3609, V26-3592, V26-3556, V26-3652 and
  V26-3762. Each epic's plan settles its design before its lanes start.
