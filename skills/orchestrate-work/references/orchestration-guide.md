# Orchestration Guide

The lead's reference for running an epic. Each section stands alone; the
skill links to each by name.

## Lead checklist

Work through these steps in order. Each step names the state it writes; write
it through the state tool, then render the views.

Note friction with `note-gap` when it happens, and class it as workflow, repo
or host. When you write a script to get behaviour the workflow or a tool should
provide, note a workflow gap with the script as its evidence before moving on.
One-off reads for understanding don't count; anything you'd need again does.
The close-out files repo gaps as follow-ups, writes workflow gaps beside the
archive, and lists every gap in the friction stub.

### Writing the state

- **Null is written with `--set`, never with a merge patch.** A merge patch
  that sets a field to null deletes it, so a required nullable field such as
  `meta.releasedHead`, a queue element's `syncedHead` or `meta.checking.now`
  then fails with `patch_invalid: missing ...`. Either leave the field out of
  the patch, or assign null by JSON Pointer:

  ```bash
  python3 -B <skill>/scripts/delivery_state.py --dir <state> patch --writer lead --version <n> --patch '{"meta": {"headline": "<headline>"}}'
  python3 -B <skill>/scripts/delivery_state.py --dir <state> patch --writer lead --version <n> --element 'lanes[id=<lane>]' --set '{"/waitingOn": null}'
  ```

  Write as `--writer runner` only before the repository has the runner (see
  below); while the runner is live, only it writes its own fields.

- **Ownership is enforced.** The lead adds each handed candidate to `queue[]`
  as `queued`, with `syncedHead` null and `checks` empty. Only the runner
  writes `stage`, `syncedHead`, `checks`, `checkSelection`, `stoppedRun`,
  `meta.baseHead`, `meta.releasedHead`, `meta.checking` and `meta.baseReruns`;
  a lead attempt is refused with `field_not_owned`. Only the `select` command
  writes a queue element's `leadSelection`. `stoppedRun` holds the checks a
  run passed before a failed check stopped it, each with its definition and
  its run's facts, and the handed head, base head and tree of that run: a lone
  candidate's own run, a batch culprit's failing prefix run, or, for each
  member a batch puts back, the whole batch's run. A re-queue at the same
  handed head, on the same base head and at the same tree runs only what
  didn't pass; a new hand-off, a base move or another tree runs every check,
  and a check whose definition or facts changed runs again.
- **Planned work and change requests are the lead's.** The optional
  `planned[]` list holds work under way but not yet handed to the queue,
  `{subject, title, lane, stage: planned|building|review, changeRequest?, runId?, trackerStarted?}`, selected
  as `planned[subject=<subject>]`; a queue or planned element's optional
  `changeRequest` names its change request. `reconcile` maintains both from
  snapshots. A record that kept these under `extensions` moves them onto
  these fields; no product tool writes `extensions`.
- **Each candidate names the run that built it.** A queue element's `runId`
  is the opaque id of that run in the adopter's delivery product, joining the
  record to the run's history. The lane sets it at hand-off with
  `handoff --run <id>`; it is null when the adopter records no runs. A
  planned element may carry the same optional `runId`, written by your patch;
  `reconcile` keeps it, and the hand-off carries it into the queue. Handing
  off the same subject again keeps the stored run unless another is named.
  `reportedRounds` is the fallback only when the journal holds no
  `review.round` entries for the subject.
- **Ticket titles and summaries come from the tracker.** The optional
  `tickets` map, `{<subject>: {title, summary?}}`, holds each ticket's own
  title and summary for work the record held when it was written; an entry
  stays once written. `reconcile` keeps it from tracker snapshots; the lead
  never writes it by hand.
- **One element, one version, per write.** Update queue and lane elements one
  at a time with `--element 'queue[subject=<subject>]'`. Each write needs the
  current `--version`, so read it again with `show` between writes; a stale
  version is refused and nothing is written.
- **Adding an element replaces its array.** `--element` selects an existing
  element only; an unknown one is refused with `selector_unmatched`. To add a
  queue or lane element, read the state with `show`, then write the whole
  array in a lead merge patch: every existing element copied exactly from
  that read, including the runner's fields, plus the new element. A copy that
  changes a runner-owned field is refused with `field_not_owned`.
- **Live state comes before the work.** While a candidate's checks run, the
  runner names every selected check in `meta.checking.now.steps` and in that
  queue element's `checks`, in run order. It marks a check `running` before
  the check starts and records its result when it ends, writing both places in
  one patch, so the checking panel and the queue row always agree. A check
  whose prerequisite failed reads `skipped`; one that never started reads
  `pending`. Whatever acts as the runner should write live state the same way:
  before the work starts, not after it.
- **A killed run's live state is cleared by the next one.** A runner killed
  outright cannot clear what it wrote. The operating system releases the
  queue lock when its holder dies, so the next run to take the lock knows
  that anything still `running`, mid-step or named by the checking panel is
  stale. Before doing anything else, it journals `candidate.stopped` with the
  reason `interrupted` for each such item, then stops the item, sets its
  `running` checks back to `pending`, and clears the panel. For an item killed
  while `merging`, the entry says to check the forge, since the merge may have
  landed. A run that still holds the lock is never reset: no other run can
  take the lock while it lives.
- **Deliveries that share a base share its merge slot.** Every delivery on a
  machine whose queue or lead merges into one base takes one lock for that
  base, at `<git-common-dir>/agent-skills/merge-slot/<base>.lock`, resolved
  to an absolute path, so every checkout and linked worktree of the
  repository names the same file. In the base's name `%` is written `%25` and
  then `/` is written `%2F`. Each queue command takes the slot before the
  delivery's own `queue.lock` and holds it until the command ends, however it
  ends; `serve` lets it go between turns. `lead-push`, `lead-sync` and
  `lead-upgrade-writer` take it the same way, so no delivery's merge or push
  moves the base under another's running check. A post-merge `fullHealth`
  run holds no slot.
- **Waiting for the slot.** A queue command that finds the slot held waits
  within the binding's `checkTimeoutSeconds`, its pid in a file in the
  slot's `waiting` folder, and removes the file when it takes the slot or
  gives up. Past the wait it attempts nothing, as with `queue_locked`: its
  candidate stays `queued`, nothing is journaled or stopped, and `serve`
  tries on a later turn. A lead command waits for its own `--wait-seconds`,
  or for `lead-upgrade-writer` the check timeout, and then refuses with
  `slot_held`, naming the delivery that holds it. A queue that has just
  merged waits one poll, and never more, when a live command waits, so the
  waiter goes first; a waiter's file whose pid is dead is removed by whoever
  reads it. Only the lock says whether the slot is held, and the operating
  system lets a dead holder's go; the holder file beside it, naming the
  holder's delivery, pid and start, is for display only.

### Before the repository has the runner

A repository may start recording an epic before it adopts the runner, or
seed the state for an epic already under way. Then whatever performs its
merges acts as the runner and writes the runner's fields as `--writer
runner`:

1. Write every lead-owned field in one lead patch, with each queue element as
   `queued`, `syncedHead` null and `checks` empty.
2. For each queue element, read the version, then write its `stage` (and its
   `syncedHead` when one exists) with `--writer runner --element
   'queue[subject=<subject>]'`.
3. Read the version, then write `meta.baseHead` as the runner; set
   `meta.checking` with `--set`.
4. Journal where the record starts (`--kind record.started`, with its `base` in
   `--data`), and validate.

### Journal entries

An entry is `{id, at, kind, lane, subject, data}`, with `because`, `answers`
and `occurredAt` when they apply. The state tool gives `id` and `at`; an entry's
instant is its `occurredAt` when it has one, and its `at` otherwise.

- **One registry describes every kind.** [The registry](journal-kinds.json),
  schema `journal-kinds/1`, lists each kind with its `data` fields, its links,
  whether it opens a thread, its altitude, tone and label, its `head` and
  `line` words, the words that `explain` it, and its tracker update. It is
  the only place a kind is described: the tools, the views and the tracker
  table below take each kind from there, and the skill's `journal_words.py`
  script turns an entry into its head and line from it.
- **Facts are typed; only a person's words are prose.** The prose fields are
  `text`, `why`, `detail`, `note`, `notes` and `title`, and nothing reads them
  to decide anything. Every other field is typed and checked: a commit is a
  full 40-character id, `base` is `{ref, head}` with both present,
  `changeRequest` is the forge's address for it, `checks` are catalogue ids,
  `reason` is one of the queue's stop codes, and `log` is a path that starts
  `logs/`. A field the registry marks optional may be left out; any other
  missing or unknown field is refused.
- **Links say what caused an entry and what it answers.** `because` and
  `answers` list earlier entries of the same journal by id; an id that does not
  exist, or is not earlier, is refused. `because` may be given on any entry, and
  a kind the registry marks as needing a cause is refused without one.
  `answers` is allowed only between these pairs:

  | An entry of this kind | may answer one of this kind |
  | --- | --- |
  | `lane.assigned` | `assignment.queued` |
  | `review.round` | `review.started` |
  | `lane.run.finished` | `lane.run.started` |
  | `candidate.handed` | `candidate.stopped` |
  | `handoff.requeued` | `candidate.stopped` |
  | `base.repaired` | `base.broken` |
  | `snapshot.retaken` | `snapshot.stale` |
  | `blocker.resolved` | `blocker.recorded` |
  | `blocker.resolved` | `deferral.breached` |
  | `lease.released` | `lease.granted` |
  | `story.unheld` | `story.held` |
  | `wait.cleared` | `wait.named` |
  | `assignment.withdrawn` | `assignment.queued` |
  | `seat.admitted` | `seat.requested` |
  | `partition.resumed` | `partition.held` |
  | `scope.declined` | `scope.requested` |
  | `feedback.resolved` | `feedback.raised` |

  `candidate.stopped`, `base.broken` and `blocker.recorded` open a thread, a
  stop only when it leaves the piece stopped, and the first entry answering the
  opening closes it.
- **A shared record's entries carry their origin.** On a record `plan-open`
  made shared, every entry also has `origin`, `{seat, seq, seen}`: the seat that
  wrote it, that seat's own seq, dense from 1, and the last seq of each other
  seat it had ingested. Ids stay local and dense from 1, and links still name
  local ids: a seat's partition carries them by origin, and the sync writer
  translates them as it ingests a peer's entry, once every entry its `seen`
  names is here. A field of an entry's data the registry types `entry`, such as
  a `question.answered`'s `question`, travels the same way. Beside its two
  files a partition carries the files its entries name, as `collab.py`'s
  `CARRIED_FILES` lists them: a `review-artifacts/` tree holding the
  artifact each of the seat's own `review.recorded` entries names. The sync
  writer keeps a peer's file before it appends the entry that names it, and
  never overwrites one. The skill page's "Shared records" says how seats, partitions
  and the sync loop work.
- **A person's decision says why.** `decision.recorded` needs `data.text` and
  `data.why`, and `blocker.recorded` needs `data.text`; none may be empty or
  only spaces. Give them with `--text` and `--why`. A decision may also say
  `decides`, the numbers of the plan decisions it acts on, `titles`, their
  titles in the same order, which hold it to them when the plan is renumbered,
  `outcome`, one of
  `settled`, `changed`, `not-met` and `widened`, and `by`, `lead` or `operator`.
  An entry with no `by` names no decider.
- **A kind may be left out of a lane's line.** `"laneLine": false` on a kind says that its entries tell nothing of how
  far the lane's story has got, so a view choosing the entry a lane's line shows passes over it. The flag has no other
  value: a kind without it takes the line, and so does a new one. It is set on every bookkeeping kind but
  `review.lens.returned` and `turn.joined`, which do say where a story is, and on `gap.noted`, `hook.held`,
  `peer.merged`, `message.received` and `message.sent`.
- **A lane's run is two entries, whatever it runs.** run-delivery's `gate` and `check` journal `lane.run.started`
  (`run`, `kind`, `head`, `total`, and `seat` on a shared record) and one `lane.run.finished` answering it, with every
  check's result. "A lane's run as it goes" says what happens between them.
- **A lane's run ends once.** A `lane.run.finished` is refused with `lane_run_closed`, and nothing is written, unless
  it answers a `lane.run.started` of the same subject and `run` that nothing has answered yet. The state tool reads
  that under the lock it appends under, so of several that find a killed run open, one closes it. Another lane's end is
  refused with `writer_not_owned`, and on a shared record another seat's with `lane_run_not_owned`; a run's own lane
  may end it after the story moved on.
- **A lens returns once to each start of a round.** A `review.lens.returned`
  whose subject, `round` and `lens` match one journaled since that subject's
  latest `review.started` is refused with `lens_return_duplicate`, and nothing
  is written. run-delivery's supervisor pass and `review-reduce` both journal a
  lens's return, whichever sees it first, and each reads that refusal as already
  journaled. A restart's new start takes each lens's return afresh.
- **Every kind has an altitude.** `headline` is what a stakeholder reads: what
  landed, each setback and each decision. `story` adds each step an engineer
  follows: rounds, hand-offs, checks. `bookkeeping` is the rest, and a
  bookkeeping kind is never a problem and never posts to the tracker.
- **A kind says whether it reaches a messaging channel.** Its `messaging` is null
  for every kind but four: `question.asked` starts a post of its own,
  `question.answered` replies under its question's post and amends it,
  `message.sent` replies where the entry its `inReplyTo` names landed, and
  `delivery.closed` replies under the delivery's home post and amends it. Where a
  repository configures a channel, run-delivery's messaging loop reads it as the
  tracker publisher reads `tracker`. A `message.received` is journalled, never
  posted.
- **A question names what it answers by id.** A `question.answered` names a
  `question.asked` that has no answer yet, and a `choice` only among the options
  it offered; a question offers 2 to 6 options whose ids differ compared without
  case. A `message.received` names only a `question.asked` it replies to, and a
  `message.sent` names the `message.received` or `question.asked` it replies to.
  The first private question reserves this delivery's questions and answers for
  the original lead writer. A private entry carries only public progress.
  Its options, the operator's words, identity and receipt stay beside the record
  in the original checkout. A paired dashboard can record one permitted answer.
  A peer can receive its progress without inheriting permission to answer.
- **A kind is added in the registry, and nowhere else.** Give it every member a
  kind has, with words that reach each of its bracketed parts and variants, and
  add vectors for them beside the registry's own test. Kinds beginning `x.` are
  reserved for an adopter's own registry and are refused here.

An entry in the older journal shape, without `data` or with that shape's
`summary`, is refused, and the refusal names the release that reads it. A record whose journal is empty is valid in either shape. A delivery open
under an older release closes there before this one is applied.

### Tracker updates

At each journal milestone the lead also posts one tracker update, with the
host's own tracker tools, mirroring the journal entry it accompanies: the
entry's head and line in the registry's words, under the kind's heading, where
the registry says it posts, holding what the kind's instruction says. Each
journal kind has exactly one row below, taken from the registry. An update is best-effort, like telemetry: one attempt,
never a gate. With no tracker tools, delivery proceeds and the lead notes the
gap in its close-out.

Where the repository runs run-delivery with its tracker publisher in the
binding, run-delivery's tracker publisher posts every update in this table,
once each, from its own ledger, and makes the moves its configuration names:
the lead posts none of them by hand. With `tracker.updates` set to `manual`,
the lead and the lanes make them instead, as the commands print them.

| Journal kind | Tracker update | Posts on | Under the heading |
| --- | --- | --- | --- |
| `record.started` | On the epic: the delivery started, naming its base and the head it started from. | the epic | Delivery started |
| `story.added` | On the epic: the piece the lead added to the plan, its title, and why. | the epic | Story added |
| `story.approved` | On the ticket: the plan this story is in was approved for delivery, naming the plan and its review record; the refine moves are made with it. | the ticket | Plan approved |
| `lane.assigned` | On the ticket: it moves to started, naming the lane and what it delivers, and saying when it was recorded late, for a story already running. | the ticket | Started |
| `review.round` | None: a lane posts each round on its own ticket, as its brief says, and the lead posts the integration review's rounds on the epic. | nowhere | - |
| `review.started` | None: a lane posts each round on its own ticket once it is reduced, and the round in flight shows in the record and the views. | nowhere | - |
| `review.lens.returned` | None: the verdict posts with the round's own update, and the reviewer's return shows in the record and the views. | nowhere | - |
| `review.recorded` | None: the lane already posted each captured round on its own ticket; the evidence shows in the record and the views. | nowhere | - |
| `review.carried` | On the ticket: the lead carried the review from the head it covered to the queued head, and why it still covers the piece. | the ticket | Review carried |
| `review.granted` | On the ticket: the lead granted one review round past the bound and its grace round, on its own judgement, for the delta from the reviewed head, with its reason, and the operator's answer when the grant follows one. | the ticket | Review round granted |
| `lane.run.started` | None: the run shows in the record and the views while it goes. | nowhere | - |
| `lane.run.finished` | None: the hand-off's own update names the checks the lane ran, and the run shows in the record and the views. | nowhere | - |
| `candidate.handed` | On the ticket: the hand-off checked as a claim and queued, with its change request, reviewed head and review rounds. | the ticket | Handed off and queued |
| `handoff.checked` | None: the acceptance posts with `handoff.accepted`, and the lead's notes show in the record and the views, which name each note. | nowhere | - |
| `handoff.accepted` | On the ticket: the lead accepted the hand-off, and the queue takes the piece, or it settled with no change. | the ticket | Accepted |
| `handoff.rejected` | On the ticket: the lead sent the hand-off back to its lane, and why. | the ticket | Hand-off rejected |
| `handoff.requeued` | On the ticket: the lead put the stopped piece back in the queue, at its head. | the ticket | Back in the queue |
| `check.selected` | None: the lead's selection and its reason show in the record and the views, which name each check it chose, and the checks it ran post with `candidate.merged` or `candidate.stopped`. | nowhere | - |
| `check.selection.cleared` | None: the provider selects the candidate's checks again, and the checks it ran post with `candidate.merged` or `candidate.stopped`. | nowhere | - |
| `selection.refused` | None: the stop posts with `candidate.stopped`, and the provider's words show in the record and the views. | nowhere | - |
| `check.started` | None: checking is transient, and its outcome posts with `candidate.merged` or `candidate.stopped`. | nowhere | - |
| `check.finished` | None: its outcome posts with `candidate.merged` or `candidate.stopped`. | nowhere | - |
| `check.failed` | None: its outcome posts with `candidate.stopped` once the failure is classified. | nowhere | - |
| `check.superseded` | None: the acceptance or the broken main line that ended the run posts on its own. | nowhere | - |
| `check.retried` | On the flake's tracking reference, or the epic, naming a subject that isn't a ticket of this delivery: one more retry, naming the candidate and the failing tests, as evidence for fixing the flake. | the ticket, or the epic | Check retried |
| `check.excused` | On the repair's tracking reference, or the epic, naming a subject that isn't a ticket of this delivery: a known failure on the main line, or a known flake, let work through, naming the candidate, the check and the tests, as evidence for the repair or the flake's ticket. | the ticket, or the epic | Check excused |
| `check.reused` | None: the candidate's work item already says it was handed off and is being checked; the reused check shows in the record and the views. | nowhere | - |
| `check.carried` | None: the candidate's work item already says it was handed off and is being checked; the carried checks and the base commits they were not run on show in the record and the views. | nowhere | - |
| `review.gate.carried` | None: the merge posts with candidate.merged; the carry shows in the record and the views. | nowhere | - |
| `candidate.merged` | On the ticket: the merge commit, the checks run, and any check reported but not awaited; the ticket moves to its review or completed state. | the ticket | Merged |
| `candidate.stopped` | On the ticket: the stop code and what happens next, whether returned to the lane, re-queued or pending a decision, and what each failed check's report found, with each failure's id and rerun command to copy. | the ticket | Stopped |
| `base.rerun.started` | None: the candidate's failure already reached the lead as `check.failed`, and the record and the views show the re-run in progress. | nowhere | - |
| `base.rerun.finished` | None: its verdict posts with `candidate.stopped`, or with `base.broken` when the base fails the check too. | nowhere | - |
| `base.rerun.stopped` | None: a stopped re-run has no verdict, the candidate is queued again and checked once more, and a second stop at the same heads posts with `candidate.stopped`. | nowhere | - |
| `base.broken` | On the epic: the stop code and its detail (the failing check, an unverified merge, a base that moved under a batch, or a batch that landed in part), and that the queue is stopped; `base.repaired` reopens it. | the epic | The delivery base is broken; the queue is stopped |
| `base.repaired` | On the epic: the fix that landed and the gap it closed. | the epic | The delivery base is repaired |
| `base.verified` | None: the post-merge `fullHealth` passed at the base head the named merge reached, and the result shows in the record and the views. | nowhere | - |
| `base.flaky` | None: the post-merge `fullHealth` failed only on known flakes, named tests a flake declaration names that the merges since its last pass don't touch, or its failing tests passed when re-run alone, so the base isn't broken; the flaky tests show in the record, the views and "Needs you". | nowhere | - |
| `base.unverified` | None: the post-merge `fullHealth` runner deferred the run with exit 75, so it reached no verdict; it breaks and repairs nothing, and runs again at the same head on the next pass. | nowhere | - |
| `base.moved` | On the epic, record the previous and published base heads and the default branch commit. | the epic | Delivery base updated |
| `base.switched` | On the epic, record the branch the delivery left, its new integration base, the base's first commit and why. | the epic | Delivery moved onto its integration base |
| `integration.merged` | None: the integration step shows in the record and the live view. | nowhere | - |
| `integration.suite` | None: the integration step shows in the record and the live view. | nowhere | - |
| `integration.suite.started` | None: the integration step shows in the record and the live view. | nowhere | - |
| `integration.requested` | None: the integration step shows in the record and the live view. | nowhere | - |
| `integration.landed` | None: the integration step shows in the record and the live view. | nowhere | - |
| `base.published` | None: the push shows in the record and the views; a base move posts with `base.moved`. | nowhere | - |
| `base.merge.authorized` | None: the lane runs the merge the lead authorized, and its hand-off posts with `candidate.handed`. | nowhere | - |
| `ownership.granted` | None: which lane may edit a file shows in the record and the views. | nowhere | - |
| `ownership.revoked` | None: which lane may edit a file shows in the record and the views. | nowhere | - |
| `ownership.released` | None: which lane may edit which lines shows in the record and the views. | nowhere | - |
| `ownership.carried` | None: which lane may edit which lines shows in the record and the views. | nowhere | - |
| `ownership.carved` | None: which lane may edit which lines shows in the record and the views. | nowhere | - |
| `ownership.claimed` | None: the delivery's claim on a path of the shared base shows in the record and the views, and a peer delivery's lead is warned of it. | nowhere | - |
| `plan.updated` | None: the plan chapter shows the rebuilt plan. | nowhere | - |
| `cleanup.done` | None: a landed piece's branch and checkout are gone, and its merge already posted with `candidate.merged`. | nowhere | - |
| `followup.filed` | None: the follow-up is its own ticket, and the decision that deferred its note posted with `decision.recorded`. | nowhere | - |
| `work.cleared` | None: the work belongs to another delivery, and its ticket is that delivery's to update. | nowhere | - |
| `snapshot.stale` | None: the last snapshot stands, and the views say how old it is. | nowhere | - |
| `snapshot.retaken` | None: the views read the fresh snapshot. | nowhere | - |
| `sibling.added` | None: the views show the sibling's stories once it is read. | nowhere | - |
| `sibling.removed` | None: the views stop showing the sibling. | nowhere | - |
| `sibling.mismatched` | None: the lead removes the sibling or fixes its link. | nowhere | - |
| `sibling.landed` | None: the views draw the sibling's story as landed. | nowhere | - |
| `evidence.published` | On the epic: where the recordings of the work running are, and what each shows. | the epic | Evidence published |
| `flake.declared` | On the epic: the check declared flaky, its known failure, the reference that tracks it, and the base head it applies to. | the epic | Flake declared |
| `fullhealth.skipped` | On the epic: the full run was skipped at the base head, under the delivery's posture, and why. | the epic | Full run skipped |
| `fullhealth.rerun` | None: the full run's verdict posts with `base.verified`, `base.flaky`, `base.broken` or `base.repaired`. | nowhere | - |
| `posture.changed` | On the epic: the posture it left and the one it took, what set it, and why. | the epic | Posture changed |
| `serving.held` | On the epic: the queue is held while its setup is fixed, and why. | the epic | Serving is held |
| `turn.joined` | None: the turn's candidates post as they land, and the join shows in the record and the views. | nowhere | - |
| `deferral.breached` | On the ticket: the deferred review note still open past its due point, with its follow-up. | the ticket | Deferred note still open |
| `blocker.recorded` | On the blocked ticket, or the epic when every ticket is blocked; on the epic, naming a subject that isn't a ticket of this delivery: the blocker, and whose answer or work unblocks it. | the ticket, or the epic | Blocked |
| `gap.noted` | None: a repo gap is filed as its own follow-up at close-out, and workflow and host gaps stay in the delivery's own reports. | nowhere | - |
| `blocker.resolved` | On the blocked ticket, or the epic, naming a subject that isn't a ticket of this delivery: what unblocked it, and why. | the ticket, or the epic | Blocker resolved |
| `decision.recorded` | On the ticket the decision concerns, or the epic, naming a subject that isn't a ticket of this delivery: what, why, and who decided, the operator or the lead. A deferred finding links its follow-up item. | the ticket, or the epic | Decision |
| `lease.granted` | On the ticket whose work needs the lease, or the epic, naming a subject that isn't a ticket of this delivery: the lease, its holder and when it will be released. | the ticket, or the epic | Lease granted |
| `lease.released` | On the same ticket, or the epic, naming a subject that isn't a ticket of this delivery: the lease is released. | the ticket, or the epic | Lease released |
| `story.held` | On the ticket: the lead's reason, in the lead's words. | the ticket | Waiting |
| `story.unheld` | On the ticket: the lead has cleared its reason, and the story is free to go on. | the ticket | Waiting |
| `wait.named` | On the ticket whose merge it concerns, or the epic, naming a subject that isn't a ticket of this delivery: the party it names, and the lead's words. | the ticket, or the epic | Waiting |
| `wait.cleared` | On the same ticket, or the epic, naming a subject that isn't a ticket of this delivery: the named party has answered. | the ticket, or the epic | Waiting |
| `assignment.queued` | On the ticket: the lane it will start on, and the story whose merge starts it. | the ticket | Waiting |
| `assignment.withdrawn` | On the ticket: the story no longer starts by itself when its blocker merges. | the ticket | Waiting |
| `release.started` | None: the release posts once it finishes. | nowhere | - |
| `release.finished` | On the epic: the release shipped, its commit and targets, and who approved it. | the epic | Released |
| `finish.met` | On the epic: the finish line and the evidence that met it. | the epic | Finish line met |
| `compounding.recorded` | On the epic: whether a learning was preserved and where, or why none was, or why the decision was skipped. | the epic | Compounding decided |
| `docs.recorded` | On the epic: which docs change and what carries them, or why no docs change. | the epic | Docs response decided |
| `hook.held` | None: a host hook held, or warned about, a lead's stop while no listener ran, and the entry shows in the record and the views. | nowhere | - |
| `peer.merged` | None: the supervisor journals a merge by another delivery on the base that changed a file one of this delivery's open stories names, and the entry shows in the record and the views. | nowhere | - |
| `target.settled` | None: the supervisor journals that the deliveries merging into the integration target went quiet once a merge landed there, and the entry shows in the record and the views. | nowhere | - |
| `program.claimed` | None: the delivery named its program plan with claim-program, as plan-open, lead-setup, lead-init or the supervisor's card step does, and the program's hub reconciles its Epics table with the claim; the entry shows in the record and the views. | nowhere | - |
| `record.shared` | None: the lead shared the running record with lead-share, its seat first with every scope; another machine joins with collab join, and the entry shows in the record and the views. | nowhere | - |
| `seat.requested` | None: a checkout joined a shared record's catch-up as a new seat; Needs you names it to the delivery holder, who admits it, and the entry shows in the record and the views. | nowhere | - |
| `seat.admitted` | None: the delivery holder admitted a seat to the shared record, and the entry shows in the record and the views. | nowhere | - |
| `seat.labeled` | None: a seat's label is display only, and the entry shows in the record and the views. | nowhere | - |
| `partition.held` | None: Needs you names a held peer partition on the machine that reads it, and the entry shows in the record and the views. | nowhere | - |
| `partition.resumed` | None: the partition held earlier is ingested again, and the entry shows in the record and the views. | nowhere | - |
| `scope.transferred` | None: a scope moved between seats of a shared record, and the entry shows in the record and the views. | nowhere | - |
| `scope.requested` | None: a request for a scope goes to its holder's session, and Needs you names it to that holder, who gives the scope or keeps it; the entry shows in the record and the views. | nowhere | - |
| `scope.declined` | None: the holder kept its scope, and the entry shows in the record and the views. | nowhere | - |
| `plan.endorsed` | None: endorsements show on the plan's own page and in the record. | nowhere | - |
| `plan.seen` | None: reading the plan is bookkeeping, and the entry shows in the record and the views. | nowhere | - |
| `plan.rekeyed` | None: the new keys show in the plan itself, and the entry shows in the record and the views. | nowhere | - |
| `deferral.held` | None: the close-out files the follow-up, and the entry shows in the record and the views. | nowhere | - |
| `feedback.raised` | None: feedback shows on the plan's own page and in the record. | nowhere | - |
| `feedback.resolved` | None: settled feedback shows on the plan's own page and in the record. | nowhere | - |
| `queue.stopped` | None: the queue's handover journals it just ahead of the transfer, and the entry shows in the record and the views. | nowhere | - |
| `question.asked` | None: a question reaches the operator in Needs you, and through the messaging channel where one is configured. | nowhere | - |
| `question.answered` | None: the answer clears its question in Needs you, and reaches the messaging channel where one is configured. | nowhere | - |
| `message.received` | None: a message wakes the lead, who records what it decided; the entry shows in the record and the views. | nowhere | - |
| `message.sent` | None: a reply goes to the messaging channel, and the entry shows in the record and the views. | nowhere | - |
| `delivery.closed` | On the epic: the close-out summary; the epic moves to its final state. | the epic | Delivery closed |
| `followup.opened` | None: a follow-up's record has no tracker parent; the follow-up's own item is updated by whoever runs it, and the record and the views show each step. | nowhere | - |
| `followup.reviewed` | None: a follow-up's record has no tracker parent; the follow-up's own item is updated by whoever runs it, and the record and the views show each step. | nowhere | - |
| `followup.merged` | None: a follow-up's record has no tracker parent; the follow-up's own item is updated by whoever runs it, and the record and the views show each step. | nowhere | - |
| `followup.stopped` | None: a follow-up's record has no tracker parent; the follow-up's own item is updated by whoever runs it, and the record and the views show each step. | nowhere | - |

The lead posts the updates in this table, including every cross-lane
decision. Lanes post on their own tickets at the points the lane brief names.

### 1. Plan

- Produce the plan with `$plan-work`: the outcome, scope, the contract
  decisions every unit is bound by, the units with their owned files and
  required scenarios, the dependency graph, and the observable finish lines.
- Have the plan reviewed before any lane starts, and keep its review
  evidence beside it.
- Initialise the state with the epic's headline, and record each finish line
  in `finish[]` with `met: false`.
- Give the delivery what its views need, before the first lane starts:
  - `meta.planFile` names the approved plan, so a line map with no plan chapter
    says so rather than rendering as if nothing were missing.
  - `plan.json` in the state directory is the plan chapter's one input, a
    delivery-plan/1 document. `run-delivery`'s `lead-init` writes it. Without
    `run-delivery`, write it from the approved plan and check it with the
    delivery-views `check-plan` command.
  - The binding's `state` member declares the line map as a renderer and names it
    in `liveHome`, and the live view starts with `--binding`, or the built-in page
    shows instead and says so.
  - Each lane keeps its review evidence. A brief written from the template below
    keeps its review step; a delivery run through `run-delivery` gets the same
    from `review-reduce` instead.

### 2. Decompose

- Through the tracker capability, create the epic and one ticket per unit,
  each ticket nested under the epic, carrying its unit's scope, required
  scenarios, sensors and dependencies.
- Open each ticket's Summary with what the work does, in a sentence or two;
  where it came from, such as "deferred from" another ticket, comes after.
  The views show that opening as the ticket's summary, from the tracker.
- Without a configured tracker, keep the tickets in the plan and report that
  no tracker operation was performed.
- Write the lane brief from the lane brief template below once, for every
  lane.

### 3. Assign

- Assign only tickets whose dependencies have merged, or that the plan says
  may start against an agreed contract.
- In the same step: send the assignment as one message, retitle the lane, add
  or update its element in `lanes[]` with `state: assigned`, and journal
  `lane.assigned`.
- Never leave a lane idle. When a lane hands off, assign it the next unblocked
  ticket or follow-up in the same step as recording the hand-off. When no
  unblocked work exists, record that; an idle lane while unblocked work
  exists is a lead defect, recorded as a decision.
- When two lanes must agree a shared contract, route the agreement through the
  lead, and record it as a decision.
- What a planned story waits on is derived, never stored: `waits` in the state
  tool reads the record and says it in one sentence from
  [the table of wait sentences](wait-words.json), which every view prints as it is. A story
  waits on each key in its planned entry's `after` that has not landed, and on
  an unlanded story of another lane whose whole-file grant covers a file both
  stories' `files` name. An idle lane, or one handed over, says what its next
  story waits on. Its wait on the plan's order or a file hold also names that
  story as `blocker`, with its lane (`onLane`), whether it is in the merge queue (`queued`), its
  phase in one word from the table, and the `files` a hold names, so a view can
  draw the lane's next story once with one mark per story it waits on. Each
  wait goes away when what frees it happens, with no action from anyone.
- An `after` key may name a story of a sibling delivery: another repository's
  delivery of the same epic, which the record reads (see Sibling deliveries).
  In a record with siblings, a key no story of its own holds raises a `sibling`
  wait, after `order` among the causes. While a same-epic sibling's last kept
  read holds the story unlanded, the story waits for it to land there, and the
  sentence says how far it has got, with no time. When the sibling isn't fresh,
  it says what is wrong and since when, from `lastAttemptAt`, in the views'
  words: "Couldn't be read since <at>", say. It never gives `readAt`, which can
  be hours older than the latest read. The wait goes when a fresh read shows the story `merged` or
  `settled`, which journals `sibling.landed`; that wakes `wait`, and no lead
  command is needed, even after the sibling's delivery has closed. A key that no
  story and no sibling holds is held too: it needs the lead, to add the sibling
  or fix the key, only when every same-epic sibling's `lastOutcome` is `read`,
  and otherwise says which sibling hasn't been read yet. In a record with no
  siblings such a key is ignored, as it always was. `next` counts a `sibling`
  wait as an open blocker, and, beside the tracker's `blockedBy`, offers the
  story only once both say the blocker is done.
- A lane whose work waits for another story to land says so with `focus --state waiting --waiting-on KEY`, which
  must name a story the record holds; a `waiting` state without one is refused. The tool keeps the state the row left
  as `waitingFrom`, across every write while it waits. When KEY lands, or settles with no change, the row returns to
  that state in the same write, whichever lane it belongs to, and `wait`'s event for the landing names it in `freed`.
  A stop of KEY returns only KEY's own lane, to its state with the stop's words, waiting on the lead; another lane
  waiting on it still waits. Any other write that takes a row out of `waiting` drops `waitingFrom` and a `waitingOn`
  still naming KEY. After an acceptance, the accepted lane's row is `idle`, waiting on the accepted story, until it
  lands.
- To start a story when its blocker merges, queue its assignment:
  `assignment.queued` with the `lane`, the lane row's `title`, the blocker as
  `after`, and any `note` and `grants`. The supervisor's `assignments` step,
  after `reconcile`, gives it once the blocker's `candidate.merged` is on the
  base, through the same writes as an assignment: its `lane.assigned` answers
  the queued entry and carries the merge commit as `base`, and the lane's
  message is kept among the lead's files as `assignments/<KEY>.md`. A merge
  the queue landed beside commits from outside it is found from the last of its
  `beside`. Until then the story waits `queued`, in place of its `order` wait on
  that blocker, so it is never free to start. The queued assignment ends at the
  story's `lane.assigned`, given or the lead's own, or at
  `assignment.withdrawn`, which answers it. A blocker stopped or put back in the
  queue leaves it waiting; one that leaves the delivery's stories, settles with
  no change, or whose
  tracker item the snapshot reads completed or canceled with no merged row,
  strands it, and "Needs you" lists it once, as `assignmentStranded`, until the
  story is assigned or the assignment withdrawn.
- For a reason only the lead knows, hold the story: `story.held` with the
  reason in `data.text`, answered by `story.unheld` when the lead clears it. A
  hold also ends when the story is assigned, and nothing more is journalled.
  When the hold waits on someone, name them in `data.on`, one line of at most
  120 characters: the program hub lists the story under that party, and the
  delivery views keep their words for the hold. A hold without `on` waits on
  no named party.
- For a party outside the delivery that a started story or the delivery
  itself waits on, record a named wait: `wait.named` with `on`, `text` and
  `holds`, `merge` with the story as its subject, or `release` with none,
  answered by `wait.cleared`. A merge wait leaves the story `queued` and the
  merge queue takes the rest (on a row the queue has already taken, it holds
  the merge only once the row is back in `queued`, and the command says so); a release wait holds no merge, and the close
  warns of it and keeps it. Neither pauses or reassigns a lane. Each standing
  wait is a `namedWait` item in "Needs you", the operator's, holding the
  close for a merge wait only. `merge_held(journal)` gives the set of
  subjects a standing merge wait holds; when an approval's wait names no
  story, it gives every subject the journal names, and
  `merge_holds_every(journal)` says every queued row is held, journal entry
  or not.
- A delivery that belongs to a program claims it in its record, journalled as
  `program.claimed`. Each supervisor pass's card step rebuilds the program's
  hub when it is over a minute old and behind the delivery's last entry, and
  when the hub reads this delivery's own line as `unlisted` or `unfound`, or
  draws no line for its claim, "Needs you" has a `programMembership` item for
  the lead, naming the program plan and why. It holds nothing, and clears when
  the line reads with neither mark.
- An approval that gates merges (`gates: merge`, with the `stories` it holds
  or none for every merge) has its own wait while it is waiting: `wait.named`
  with `holds: merge`, its `approval` id and its `stories`, on its `who` or
  else on `approval <id>`. `lead-init` journals one for each such approval,
  and `lead-plan approval` journals the wait or its clear in the command that
  commits the delivery file, after rebuilding `plan.json`. Only the approval
  clears its wait: `lead-wait-on --clear` refuses it, naming
  `lead-plan approval ID --state done`. `approvals_current(journal,
  directory)` says whether the record's approvals, as the `plan.json` in
  `directory` holds them, and their waits agree, through
  `approval_mismatches(journal, approvals, stories)`, which doctor's
  `approvals` row reads too; anything it
  can't read is False. Run again, `lead-plan approval` journals only what the
  record lacks, which repairs a wait whose journal write failed.
- A wait reaches "Needs you" only when someone must act: what it waits on is
  stopped, blocked on the lead, or in "Needs you" itself, whose item then says
  how many pieces wait on it; or nothing holds a planned story any more and its
  lane is idle, so it is free to start. Neither holds the close.
- On a shared record, "you" is the seat that holds the call. Each "Needs you"
  item names the scope whose call it is and the seat holding it, and is worded
  for the seat that wrote the list, for a reader with no seat, and by role, so
  no seat reads "you" for another seat's call (run-delivery's "Collaboration"
  says how).

### 4. Run the queue

With run-delivery's supervisor running, it keeps the queue's `serve` running,
reconciles the record each pass, and cleans up each merged story once its lane
has moved off it. The lead accepts each hand-off; the rest of this step is the
supervisor's.

- Lanes write their own hand-off, review rounds and focus through the state
  tool (the lane brief says how). Its `handoff` command moves a lane's planned
  work into `queue[]` at `queued`, with its head, change request, rounds and run,
  and any suite evidence the lane gives, sets the lane to `handed`, and
  journals `candidate.handed`; you do not. Only a hand-off writes evidence:
  a patch that changes `queue[i].evidence`, yours or the runner's, is refused.
  Journal a `review.round`, or queue a hand-off yourself, only for a lane
  that could not write to the record, with the times, verdicts and findings
  it gives, so its stop's stats are complete.
- Work whose criteria already hold on the base needs no change. The lane
  hands it off with `handoff --no-change --lane L --subject S --base-head SHA
  --evidence-text TEXT`: its planned element moves to `review` carrying
  `noChange`, the evidence and the base head it ran at, the lane is `handed`,
  and `candidate.handed` is journaled. It never enters `queue[]`. `handoff
  --accept <subject>` settles it: stage `settled`, `noChange.settledAt` set,
  and its lane idle when it holds nothing else. `--reject` sends it back to
  `building` without the evidence. A settled element stays in `planned`, is
  never removed, and counts as done: the close and every finish line count
  it, `next` treats it as a done blocker, reconcile leaves it as it is, and
  the views show it "closed, no change needed" with its evidence. Without
  `meta.handoffsNeedAcceptance` it settles at the hand-off. No base commit is
  made.
- Check each hand-off as a claim (the coordination protocol), a no-change one
  included. When you set
  the record's `meta.handoffsNeedAcceptance` to true, every hand-off waits as
  `pending` until you run `handoff --accept <subject>`, or
  `handoff --reject <subject> --reason <why>` to send it back to the lane's
  plan. Recording a merge also ends the wait, so both commands then refuse. A
  merge made outside the queue before you accepted says so in its journal entry
  and its reconcile report. `lead-accept` can still record your decisions on
  it, once, if it was handed off; work that never was has no claims to check.
  When `lead-accept` can't take it, journal your decision instead. Under the
  supervisor the merge holds the close and keeps its checkout until you do one
  or the other. Never hold approved work: an approved candidate enters the queue at
  once, not batched behind unrelated work or held for a convenient moment.
- When the binding sets `selection.lead`, you may choose a candidate's checks
  from its diff instead of the provider: run `select --subject <s> --binding
  <binding> --head <reviewed head> --checks <ids or json> --reason "<why>"`,
  after the hand-off and before the runner takes it. Under a binding with a
  catalogue, `--checks run-delivery,corpus-guards` names checks by id. See "Lead-selected checks"
  for when to, and what it costs. `select --subject <s> --clear` gives the
  choice back to the provider.
- Reassign the lane (step 3) once it has handed off: its `lanes[]` element
  moves to `assigned` with its next ticket. Leave it `handed` only when no
  unblocked work exists for it, and record that.
- Start the runner's `serve` once, and leave it running: it takes whatever is
  queued, in order, whenever the merge slot is free, as one batch when two or
  more wait and alone otherwise, retrying a declared flake once. Set
  `meta.hold` (`{reason, since}`) to pause it, as before a release, and clear
  it to resume. The hold takes effect at serve's next turn: a batch already
  being checked still lands, so release only once `meta.checking.now` is
  empty. Before starting `serve` on a record kept without it, check that no
  earlier stop left the base unconfirmed: an older stop that stopped the
  queue journaled no `base.broken`, so journal one, or set the hold, until
  the base is confirmed. A stop that stops the queue journals `base.broken`; `serve` takes
  nothing more until you confirm the base and journal `base.repaired`. A
  stopped candidate waits for its lane to hand it off again; under `serve`, so
  does one the runner refuses, such as one with a lead input the binding does
  not declare. A stop or refusal whose cause is the setup, such as a removed
  checkout, a binding made invalid on the base or a remote that does not
  answer, stops nothing: `serve` holds itself with the setup error as the
  hold's reason, journals `blocker.recorded`, and puts every candidate that
  turn stopped or refused back to `queued`, keeping its synced head and
  clearing its checks; the blocker entry names them. A stop's code cannot say
  whether the setup caused it, so a candidate whose check failed in that turn
  is checked again. Repair the setup, then clear `meta.hold`; the queue resumes
  in order, with no lane handing off again. A brief network failure holds
  serving the same way, so clear the hold once the remote answers. A
  candidate whose merge had begun when the setup broke stays stopped, and
  the blocker entry names it: check the forge before it is handed off again.
  A turn whose setup broke can still journal `candidate.stopped` for its
  candidates before they are put back.
- Leave the status line to the record: the views derive it from what is being
  checked, what landed last, which lanes are blocked and what is next. Set a
  status of your own with `headline --text`, only for what the record cannot
  say, such as a release in progress; it expires after the binding's
  `state.statusOverrideMaxAgeSeconds`, four hours by default, so it cannot go
  stale. The views mark it as set by the lead and say until when, so a manual
  line never passes for the derived one.
- Before the run, make sure the lead holds every lease a named lead input
  needs: its holder in `leases[]` must equal the name passed as `--lead`. Get
  it through the lease sequence in the coordination protocol (request,
  acknowledge, then record the lead as holder and journal `lease.granted`),
  never by overwriting another holder.
- Without `serve`, run the queue with the runner's `run` subcommand, in queue
  order. When two or more approved candidates wait and the checks are slow,
  run them with `batch` instead, in queue order: one check run covers them all
  (see "What a batch proves" in the binding guide).
- On a stop, read its code in the result document and act. Under `serve`, a
  stopped candidate runs again once its lane hands it off again, at a new
  head or the same one; without `serve`, name the candidate again to re-queue
  it. A re-queued candidate runs again, still pinned to its reviewed `head` or
  the runner's last `syncedHead`.
  A candidate returned to its lane takes priority over the lane's current
  assignment: set the lane's `focus` to the returned candidate, and say so in
  the message that returns it.

  | Code | What the lead does |
  | --- | --- |
  | `candidate_moved` | The lane pushed after hand-off, the queue ref moved off the synced head, or the candidate step never reported the synced head the merge moved the branch to. Check the new head as a fresh hand-off, write it as `head`, and re-queue. When the stop names `leftOnBranch`, the queue's synced commit is in the branch's history beneath the push: the lane decides whether to keep it. |
  | `candidate_unknown`, `candidate_unresolved` | Add the candidate to `queue[]`, or fix its reference, and re-queue. A `candidate_unresolved` stop carries the candidate command's exit code or timeout, the end of its stderr, and the end of its stdout, scrubbed (see step output below), and names the log that keeps its whole output. |
  | `already_merged` | Nothing to do; mark the lane `done` only if it was left `handed` (see the merge rule below). |
  | `source_conflict` | Return the candidate to its lane to resolve the listed paths. |
  | `lease_required` | Obtain the named lease through the lease sequence, record the lead (the `--lead` name) as holder, and re-queue. |
  | `lease_withdraw_failed` | Withdraw the lease material by hand, then re-queue. Nothing was pushed. |
  | `sync_step_failed` | A lead input, regenerator or post-sync step failed or timed out. Fix the step or its input, and re-queue. |
  | `unstable_regeneration` | The regenerators keep changing files. Fix the regenerator before re-queueing. |
  | `shared_output_irreproducible` | The candidate's shared outputs aren't what the binding's generators make of its own tree: a hand edit, a file no generator writes, or a deleted output. Return it to the lane to regenerate and commit the named paths, or revert the hand edit. |
  | `shared_output_generator_failed` | A `prepare` command, lead input, regenerator or `postSync` step failed or timed out while verifying the candidate's shared outputs. Fix the named step, then re-queue. |
  | `undeclared_change`, `unreviewed_change` | The sync produced changes the binding does not declare, or code the lenses did not review. Return it to the lane, or declare the path in the binding. |
  | `prepare_failed`, `dirty_checkout` | A checkout could not be prepared, or was not clean after preparing or checking. Fix `prepare` or the check that writes files. |
  | `no_checks`, `profile_unknown` | The selection was empty while files changed, or a check named an unknown profile. Fix the provider, `alwaysRun`, `fallback` or `profiles`. |
  | `selection_invalid` | Your check selection no longer fits the binding, or two batch members' selections run one check differently: its argv, cwd, prerequisites, timeout or environment, never its reasons or title. Select again, or clear it, and re-queue. |
  | `provider_refused` | Under `selection.refusalStops`, the provider exited non-zero, so no check ran and the candidate is held. Its words are in `checkSelection.detail` and in `selection.refused`. Select its checks for its reviewed head, then re-queue it. |
  | `check_failed` | Return the failing check's output to the lane. |
  | `base_broken` | Stop and follow the base-broken rules. |
  | `base_rerun_stopped` | The base re-run of the candidate's failing check was stopped twice at the same candidate and base heads, so its failure is neither the base's nor known to be its own. Find what stopped the re-run, then re-queue. |
  | `base_moved` | The base moved after the candidate was synced. `run` re-syncs and re-checks once, and on a second move puts the candidate back to `queued`, journaling `candidate.stopped` with `requeued`, so serve takes it again on a later turn with nothing for you to do; a standalone `check` or `merge` stops at once, and you re-queue. A move that carries at least one passed check (see "Carried over a base move") is re-synced without spending that one retry. |
  | `not_synced` | Run `sync` before `check` or `merge`. |
  | `push_refused`, `ready_refused`, `merge_refused` | The forge refused the push, the `ready` gate, or the merge. Read the output, resolve it, and re-queue. |
  | `forge_unavailable` | A forge step kept answering 75 for `forgeRetrySeconds`. Nothing to do: the candidate is back at `queued`, journaled `candidate.stopped` with `requeued` and the step's last words, the base is untouched, and serve takes it again on a later turn. See "A forge that answers 75". |
  | `merged_unverified` | Stop the queue and confirm the base by hand before anything else merges. |
  | `batch_tree_mismatch` | The base's tree is no longer the one the batch recorded, so something landed that the batch did not check. Stop the queue, confirm the base by hand, then batch the members that did not land again; they are back at `queued`. |
  | `binding_invalid` | Fix the binding on the base branch. |
  | `queue_locked` | Another runner holds the queue, or another delivery holds the base's merge slot past the wait, and the detail names it. Nothing was attempted. For the queue lock, wait for it or raise `--wait`, which bounds only that lock. A held slot is waited for within the binding's `checkTimeoutSeconds`, not `--wait`, and `serve` tries again on its own. |
  | `runner_error` | Read the result document and the runner's output; investigate before retrying. |

- When a candidate merges, move its ticket to its review or completed state
  through the tracker capability. Mark its lane `done` only when the lane was
  left `handed`, with nothing assigned at hand-off; a reassigned lane is
  already working its next ticket.

### 5. Publish

With run-delivery's supervisor running, it keeps the live view running and
renders, publishers included, after each of its own writes.

- Start the live view at the beginning of the delivery and open it for the
  operator in the same turn, unasked; it re-renders on every record write, so
  it is never stale. The lead opens the one view run-delivery's `lead-init`
  and `lead-run --resume` name as their next step, in the host's browser pane:
  the hosted view first, when hosted is enabled and has a URL, and the local
  live view's address otherwise. Lanes never open it.
- `render_state.py live --status-file PATH` re-reads a supervisor's status
  file on every page it serves: `pid`, `state` (`running` or `stopped`),
  `at`, and optionally `why`, `said` and `restart`. While it says `running`
  and its pid runs, the page shows no banner. Once it says `stopped`, the page
  says updates stopped, when, and for a reason it knows why, in a person's
  words; a file still marked `running` for a pid that no longer runs says
  updates stopped without warning. When the file gives a `restart` command,
  each adds that the lead restarts them, except after a stop for closing: the
  banner is for people, who never run the command, so it names neither the
  command nor the pid, nor the lead's own wording of the reason. An open page follows the file without a reload. Without
  the option the view renders as it always has.
- `render_state.py live --repo PATH` lists, on every built-in page it
  serves, the other deliveries registered on this record's base beside the
  repository's git common directory, each with its supervisor (live, stale
  once its pid no longer runs, or none), its lead checkout, and what its queue
  is checking and has queued, and who holds the base's merge slot and since
  when. A delivery alone on its base, with the slot free, shows no section.
  `doctor --delivery` lists the same, in its `deliveries on this base` and
  `merge slot` rows; a registry entry that can't be read is named there as
  unreadable and fails nothing. run-delivery registers each delivery in
  `<git-common-dir>/agent-skills/deliveries/`, one JSON file named for its
  key: lead-init with no pid
  when it starts no supervisor, each supervisor with its pid as it takes its
  lock, and lead-close removes it.
- `lead-own --claim PATTERN` claims whole files on the base, in the
  delivery's own record; a region or a line range is refused. A peer's
  `lead-assign` and `lead-accept` then warn of a story or candidate that
  touches a claimed file, naming the claim, the claiming delivery's stories on
  the file and their stages, and whether it is stale or has no supervisor,
  and refuse nothing. Each supervisor pass reads its peers' journals and
  journals `peer.merged`, once, for a peer's merge that changed a file one of
  this delivery's open stories names.
- The live view is sized for a handful of pages on this machine. Each open
  page holds one connection and one thread, and each update carries the
  whole record. A page that reconnects gets the whole current record at
  once, so it never needs the change log's history to catch up.
- After every runner result and every lead write, render the views with
  `render_state.py`. When the host stores the live document with its own
  tool, follow the publishing step.

### 6. Check the finish lines live

With run-delivery's supervisor running, the supervisor judges `finish.met` by
the record's covers and proofs: a line whose covered criteria have every proof
it names done is marked met and journalled once, and an entry the lead
journalled by hand is skipped. The supervisor marks a line met once: a line it
marked that the lead then unmarks stays unmarked. Only a finish line the record
can't prove is the lead's: a finish line the record can't prove holds the close
until the lead checks it as below, marks it met and journals it. A line whose
`covers` names no criteria and no proofs is the lead's: the supervisor never
marks it met, and it holds the close until the lead marks it. A line with no
`covers` key covers every criterion, and `doctor --delivery` warns of one.

- For each finish line, run the observable check the plan names, against the
  merged base, not against a lane's checkout.
- Mark the line met only on that evidence, with run-delivery's
  `lead-finish LINE --evidence TEXT|@FILE`. It sets the line's `met` and
  journals `finish.met` with the evidence and `by: lead` in one write, and
  refuses a line the record proves, a line already met and empty evidence. The
  supervisor's own marks carry `by: supervisor`. Without run-delivery, the
  state tool's `journal --kind finish.met --data '{"finish": "LINE",
  "evidence": "...", "by": "lead"}' --element 'finish[id=LINE]' --patch
  '{"met": true}' --version N` makes the same single write.

### 7. Release with approval

- Release only after step 6 has met the finish lines, and release exactly the
  `mergedHead` of the last successful `merge` result: the commit the runner
  verified as the queue's own merge. `meta.baseHead` names the same commit
  only while that merge is the runner's most recent result; a later sync or
  check rewrites it to whatever tip it observed, which may hold commits the
  queue did not merge. Never pass a local branch name, and confirm any other
  commit by hand before releasing it.
- Ask the operator to approve each release target that requires approval,
  naming that commit and the targets.
- Only after the operator approves in the conversation, run the runner's
  `release` subcommand with `--approved-by` recording who approved. The flag
  is a record of that approval, not a gate. A target that requires approval
  stops with `approval_required` without it; `ref_invalid` and
  `ref_not_on_base` refuse a ref that is not the base tip or an ancestor, and
  a failing target stops with `release_failed`.
- The runner journals `release.started` and `release.finished` and stops at
  the first failure of a target that stops on failure; read its result
  rather than journalling the release again.

### 8. Close out

With run-delivery's supervisor running, the lead does none of these by hand.
`fullHealth` is the post-merge tier, and under `gate` it doesn't wait for the
close: after each merge or batch, the supervisor runs it at the new base head in
a fresh checkout of that head, under the binding's `fullHealthTimeoutSeconds`.
It journals `base.verified` on a pass, `base.broken` on a failure and
`base.repaired` on the first pass after a failed run, each naming the merge the
run follows, and writes the result to the record. It runs `fullHealth` once per
base head, unless the base declares the `focused` posture: a failed head runs
again only on `lead-resolve full-health`, and the next run waits for another
merge. A `base.broken` it journals stops the queue as any other does, and its
`base.repaired` reopens it; a pass never repairs a break the queue found, which
the lead confirms. If the base turns `focused` while such a break stands, the
break holds nothing at the close, since no run comes to clear it, but it stays
listed in "Needs you" and serve still waits for `base.repaired`. A binding that
declares `fullHealthRerun` has a failed run re-checked once, in the checkout it
ran in, before it breaks the base: when the tests its output names pass alone,
and nothing in it is a failure the rerun cannot re-check, the run is flaky. It
journals `base.flaky`, naming the tests and the head, and no `base.broken`. A
failed run whose failures are all known flakes (see "Known flakes") is flaky
with no rerun: compared from the last head whose run passed or was flaky, else
from the base head the delivery started on, it journals `base.flaky` with
`flakes`, the references of the declarations that name them. Any other failure
goes to the rerun. A
flaky run is that head's result: it pauses nothing and holds nothing at the close,
and "Needs you" lists its tests without holding. It is not a pass either: it
repairs nothing, so a `base.broken` that still stands keeps serve paused, and the
first pass after it journals `base.repaired` when a `fullHealth` break still
stands, and `base.verified` when none does. A run whose runner defers, giving up
a slot it waited on, exits 75 and reaches no verdict: it journals
`base.unverified` once at that head, with the runner's last words, and breaks,
repairs and holds nothing by itself. The head reads as one with no run, so the
next pass runs it again there, and the close-out names it as not yet verified
until a verdict comes. The first verdict after it reads past it: a pass after a
failure journals `base.repaired`, and the merges it names reach back to the last
verdict. When the failed head is no longer the
base head, `lead-resolve full-health` says so and names what stands at the new
head: a run running there, a run due there, a `base.broken` that still awaits
`base.repaired`, or none of these. The run is a
child of its own, so the supervisor keeps passing beside it: it keeps `serve`
and the live view up and "Needs you" current, where the run holds the close
until it ends. One run at a time holds its lock, so two passes never start two
for one head, and a run that outlives a killed supervisor is adopted by the next
one rather than started again; `lead-close` stops it, and it records no result.
The close also waits on the compound-learning decision. Once nothing else holds
it, the supervisor writes the friction stub among the lead-side files, with
what "Needs you" showed without holding and every gap noted, and "Needs you"
names its path. It rewrites the stub's generated sections on each later pass and
keeps what the lead wrote under "What was hard". Until the lead edits that
section, the stub fills it from the record: a line starting `- (to confirm)`
for each queue stop, check or full run run again, refused tracker update, file
given and base break, then the placeholder. Note gaps as they happen. When the last story lands, write up the friction
stub, run `$compound-learning` and record its decision; a note it preserves
rides the integration change request and is reviewed with it. Then the close. The change request into the target waits on the decision: `lead-integrate requested` refuses without it, or without the note on its head. A lead who skips the integration review on a ruling still reviews the note, alone, with `lead-integrate review-prepare --round 1 --note --why <the ruling>`; once an integration round has run without the note, the next round reviews it. The lead records
the decision with run-delivery's `lead-compound --required --ref REF` or
`lead-compound --not-required --why TEXT`, which refuses while a story is still
open, and while "What was hard" still holds its placeholder or a line to
confirm, naming the note, writing the stub first when no pass has. "Nothing was
hard." is a write-up. `lead-close` says whether the note was written. A delivery reopened after a close needs a new decision. Once nothing holds
the close, the supervisor runs
`fullHealth` at the final head only when no run at that head has happened, as
in a delivery that merged nothing, then files a follow-up for each finding
still deferred at its story's last captured round, journals `delivery.closed`
without waiting for the tracker, which mirrors the record and never holds the
close, archives the record with the friction stub, writing the stub first if
no pass did, and aligns the operator's checkout when it is clean, in that order.
`closed.json` names the archived stub, and its `tracker` lists the journal
entries and follow-ups the tracker didn't have at the close, which run-delivery's
`tracker-retry --archive PATH` posts afterwards from the archive, once each. A deferred finding the lead carried
into a later story with `lead-decide --carries FINDING --into KEY` is filed only if that story doesn't merge; the
friction note lists one it carried into a story that merged, under "Carried, not filed". Once the archive is
written, the close removes the main checkout's review store for the delivery and the plan-review pointer its
adoption left, when the archive holds every file in them, and run-delivery's `lead-retire`, run last, removes each
checkout and branch the delivery's resource ledger lists once it is safe, naming what it leaves and the command that
removes it. A `delivery.closed` journalled by hand
with no decision holds before the archive. The lead's part is what holds the
close, which every lead command names from the supervisor's last pass, the
friction stub and the decision. The steps below are for a delivery without it.

The record marks how far a close got, in `meta.closing`, with two marks that
each name the `delivery.closed` journal entry they belong to. The `started`
mark goes into the record with that entry, whoever journals it through the state
tool, the supervisor or the lead by hand. The `finished` mark is written once
the close's archive has landed, by the supervisor's close-out or by
`lead-close`, in the live record and in the archived copy, whose views are
rendered again to show it. The archived friction note gains what the
close-out left to the operator after it. `closed.json` names the closing entry
too. A close that finished before decisions were recorded still reads as
closed with none; one stopped partway with no decision names `lead-compound`
first, or `lead-close --without-compounding WHY`, as what finishes it.

Only the latest close counts. New work after a close, a `lane.assigned`,
`candidate.handed` or `check.started` entry, reopens the delivery, and closing
it again journals a new `delivery.closed`. A mark or a `closed.json` naming an
earlier entry says nothing of the new close, which archives again. A delivery
`lead-close` closed stays closed to `lead-run` until a later `delivery.closed`
is journaled.

- **Finished:** both marks name the closing entry. The status line run-delivery's lead
  commands print, `doctor`'s supervisor row and the line map say the delivery
  is closed.
- **Stopped partway:** the `started` mark names the closing entry, no
  `finished` mark does, and no close is running. The status line and `doctor`'s
  supervisor row, as `wrong`, say the close stopped partway and name what
  finishes it, as the line map's "The close stopped partway" box does.
  `lead-run --resume` finishes it when the record meets the close condition: no
  planned story, nothing unmerged, every finish line met and no busy lane. A
  lane checkout that cleanup hasn't removed yet doesn't count, since the
  resumed supervisor's own pass removes it. Otherwise `lead-close` finishes it,
  since a resumed supervisor would hold on what is still open; `lead-close`
  doesn't wait for the tracker and lists the updates it still owes. A resumed
  supervisor finds the archive it already made once `closed.json` names the
  close, and archives afresh otherwise, leaving the earlier folder without the
  `finished` mark; `lead-close` always archives the record afresh. Marking a
  close finished again changes nothing.
- **Unmarked:** no `started` mark names the closing entry, as in a record from
  before the marks or a `delivery.closed` journaled by a tool that writes none.
  The close still runs and archives, writes no mark, and reads as closed from
  `closed.json` alone.

- Read `.agents/delivery-posture.json` at the tip of the delivery's base, fetched
  fresh: never a candidate's copy or your own checkout's. Under `focused`, no run
  starts, a failed run at that head holds nothing, nothing runs in its place, and
  the journal, the close-out summary and the plan chapter
  say the run was skipped under the posture, naming its source and reason. `gate`,
  no file, or a file that is malformed or unreadable is a gate.
- Unless the delivery's base declares the `focused` posture at its tip, run the binding's `fullHealth` once, on the final base, unless a run at that head already stands from a merge: in a fresh detached
  checkout of the final base tip, after the binding's `prepare` steps, with
  the binding's `environment` set and its placeholders filled in. Never run
  it in the operator's own checkout. Under `gate` it is the backstop for every
  lead-selected check set: anything a selection left out runs here. Under
  `focused` nothing is: a check a selection left out never runs.
- Confirm every line in `finish[]` is met, or record why it is not.
- Move every ticket, and the epic, to its final state through the tracker
  capability.
- Record every follow-up in `followups[]`, each with its tracker reference.
- Align the operator's checkout with the final base, and clean up every lane
  checkout the epic created.
- Note gaps as they happen. When the last story lands, write up the friction
  stub, run `$compound-learning` and record its decision; a note it preserves
  rides the integration change request and is reviewed with it. Then the close. The change request into the target waits on the decision: `lead-integrate requested` refuses without it, or without the note on its head. A lead who skips the integration review on a ruling still reviews the note, alone, with `lead-integrate review-prepare --round 1 --note --why <the ruling>`; once an integration round has run without the note, the next round reviews it. Record the decision as
  `compounding.recorded`, with run-delivery's `lead-compound` or by hand:
  `outcome` `required` with the note's `reference`, or `not-required` with
  `why`. run-delivery's `lead-compound` refuses while the friction stub's "What
  was hard" still holds its placeholder or a `- (to confirm)` prompt, and
  `lead-close` says whether the note was written. run-delivery's `lead-close`
  refuses while no decision stands since the delivery last reopened, and `lead-close --without-compounding WHY` records it
  as skipped, with the reason in the journal and in its summary.
- Record the docs response with the compounding decision, as `docs.recorded`,
  with run-delivery's `lead-docs` or by hand: `outcome` `required` with the
  `reference` that carries the docs, or `not-required` with `why`. It doesn't
  hold the close: "Needs you" shows a `docsResponse` item while none stands
  once the work is done.
- Journal `delivery.closed`, and render the views one last time.
- Mark the close finished with `delivery_state.py close-finished --entry <its
  journal id>`, and render again; a close left with only its `started` mark
  reads as stopped partway.

Every unit reached the delivery's base reviewed by two lenses, but the lead's own
integration work has had no reviewer. The delivery reaches the default branch in
three steps, with the supervisor or without it:

1. **Integrate.** Build the product-only change, with run-delivery's `ship`
   where the repository uses it. Merge the default branch into the delivery's
   base first when it moved, resolve its conflicts, and fix what the merged
   tree breaks. Run the lead's own full suite with run-delivery's
   `lead-suite --at <commit>`: it runs the binding's `fullHealth`, after its
   prepare steps, in a detached checkout of that commit under the binding's
   work folder, so nothing done in the lead's checkout while it runs reaches
   it, and appends its result to the flow log's `<delivery>.suite.jsonl`. Cite
   that line when marking the finish line that asks for the suite. On a
   delivery with an `integrationTarget`, whose record `lead-init` gives an
   integration step, it also journals the run as `integration.suite` at that
   commit: `passed`, `over-budget` when every test passed and a run held to
   the suite's own budget file with `--budget` went over it, `flaky` when its
   only failures are known flakes (see "Known flakes"), `failed`, or
   `unreadable` when its checkout or a prepare step failed first. A `flaky`
   run passes for the next step and exits 0, naming each flake and its
   reference on its suite line and in `integration.suite`'s `flakes`; name
   each and its ticket in the change request's Validation. Nothing reruns it.
   Any other failure holds the step until it is diagnosed, and `lead-suite`
   prints why each one holds. Before its
   checkout is made it journals the run's start as `integration.suite.started`,
   with the commit, when it began and how long the last finished run under the
   same budget took, so the live view shows the suite running; its finish, a
   later start, or a `failed` finish marked `stopped` when the run is stopped, supersedes it. Record each merge of the target
   into the integration with `lead-integrate merged --head <merge>`, adding
   `--conflict <path>` for each path whose conflict you resolved by hand.
2. **Review the integration.** Run `$review-work` with the delivery's lenses and
   round bound on the lead's own changes since the last unit merged: removing
   the delivery-only files, any merge of the default branch with its conflict
   resolutions, read as `git show --cc` and not as the whole incoming branch,
   and any fix the merged tree needed. A delivery whose integration changed
   nothing beyond removing the delivery-only files still runs it, on that
   removal. Findings are triaged as a lane's are, and each round is journaled
   under the delivery as `review.round`, with the delivery's key as its subject.
   Once every story is merged or settled, prepare each round in the lead's
   checkout with `lead-integrate review-prepare --round <n>`: it fetches the
   target, records its head with the round, gives each lens a private checkout
   at the clean HEAD prepared by the binding's prepare commands, and writes one
   brief per lens listing the lead's commits by id and each merge of the target
   as `git show --cc <merge>`. Round 1 reads from the record's `meta.baseHead`,
   or `--since <commit>`; a later round reads the delta from the previous
   candidate and carries each lens's open findings. A lens that returned its
   result without writing it has it saved with `lead-integrate review-save
   --round <n> --lens <lens>`, which checks it against the brief. Reduce it with
   `lead-integrate review-reduce --round <n>`: it checks each lens's result
   against its brief, reads the verdicts and counts from the results, journals
   the round and posts it on the epic. A round whose target moved since it was
   prepared is refused at reduce: merge the target in and prepare the round
   again with `--restart`. A grace round past the bound takes `--grace --why
   <reason>`, and `--answer <id>` names the operator's answer it follows.
3. **Merge to the default branch** only once that review is aligned, and the
   suite at its head passed, went over its budget, or was `flaky`. Record
   the change request into the target with `lead-integrate requested
   --change-request <address> --head <head>` when it opens, and again each time
   a fix moves its head, then its merge with `lead-integrate landed --head
   <the target's new head>`. `lead-integrate requested` refuses without the
   compound-learning decision, or without the note on its head, and names the
   round that reviews a note no integration round has. It also refuses while a
   check that passed sealed is owed a whole run (see "Sealed runs").

Where the lead closes by hand, take these steps before journaling
`delivery.closed`, so the review's rounds reach the archived record. Under the
supervisor, which archives the record once nothing holds the close, the rounds
land in the live record after the archive, and the lead's post of each round on
the epic is their durable trace.

### Follow-up change requests after a close

Work after a delivery closed, such as a round of refinements the operator asks
for, goes through run-delivery's `followup` rather than scripts of its own. It
takes existing change requests of this repository into a served base and gives
each a story's gates. `followup start KEY --of EPIC --base B --strategy
merge|squash`, naming each change request's address in merge order, opens a
small record of the follow-up's own, keyed by its tracker item, beside the lanes
and never in the closed delivery's record. `followup run KEY` then waits on each
change request in turn for its pipeline and every required review at its head,
waits again when it is pushed to, and merges it through the forge at that head.
It journals `followup.opened`, `followup.reviewed`, `followup.merged` and
`followup.stopped` as it goes. A blocking verdict, a failed pipeline or a merge
the forge refuses stops that change request, and the ones after it keep
waiting. It never pushes to a change request's branch, and it merges only this
repository's. When another repository's change request must land first, follow
that one up from its own repository, and name it here with `--after`.
run-delivery's commands table gives each flag.

### Reviewing an integration base for the default branch

Use the delivery's recorded `integrationTarget`. Fetch the remote target and
integration base, and create a separate integration-review branch from the
integration tip. Record that branch, and the checkout made for it, with
run-delivery's `lead-made` when they are made, so the close removes them once
they have landed. Merge the fetched target into it with normal Git ancestry.
Review each substantive conflict and its resolution. Resolve a provenance
conflict with the repository's digest writer.

Restore the target's standing binding and delivery posture from the fetched
target. Also restore its installed generation, receipt, host projections and
hook settings as a set. Include any other branch-specific settings in this
restore. Retain product source, tests, catalog, profiles, provenance, the final
plan and its review record, the delivery configuration, lane brief and lane
notes. The configuration's integration branch and target document where the
delivery ran. Keep local records, logs and temporary fixtures in the delivery
archive.

Run every test module both sides of the merge touch, whole, at the merged head:
`lead-integrate merged` and `check <delivery> --proposed` name them and print
the `check <delivery> <ids>` command that runs them.

Before integration review, compare the target-owned paths against the fetched
target. Confirm the standing binding and the target's exact archive digest in
the receipt. Run the repository's integration gates in that restored tree.
Then run the integration review above against the exact candidate, including
the merge and any resolutions. Note gaps as they happen. When the last story lands, write up the friction
stub, run `$compound-learning` and record its decision; a note it preserves
rides the integration change request and is reviewed with it. Then the close. The change request into the target waits on the decision: `lead-integrate requested` refuses without it, or without the note on its head. A lead who skips the integration review on a ruling still reviews the note, alone, with `lead-integrate review-prepare --round 1 --note --why <the ruling>`; once an integration round has run without the note, the next round reviews it. Open the reviewed change request into the target
and let the repository's merge process land it. Record the merge of the target
with `lead-integrate merged`, the suite with `lead-suite --at <commit>`, each
round with `lead-integrate review-prepare` and `lead-integrate review-reduce`,
the change request with `lead-integrate requested` and its merge with
`lead-integrate landed`, as the steps above say:
each `lead-integrate` fetches the target first and journals under the
delivery's own key, and the live view draws the integration step from them. If the target moves before
landing, incorporate it and repeat the affected review and gates.

A delivery set up with `lead-setup --stacked-on BRANCH` is cut from another
epic's unmerged candidate, and its delivery file records `stackedOn`. A stacked
delivery's change request into the target carries the stacked-on epic's work
too, until that epic lands. `lead-integrate merged` and `lead-integrate
requested` say whether the fetched target holds the stacked-on head. Once the
epic under it lands, merge the target into the integration again and review
that merge as above, so the change request carries only this delivery's work.
A stacked-on epic that was squash-merged is never shown as held, since its head
never becomes an ancestor of the target: judge that case from the target itself.

## Lane brief template

The lead writes one brief per epic and sends it to every lane with its first
assignment. A lane's ticket and its unit in the plan add the scope; the brief
carries the rules that are the same for every lane. Fill each `<placeholder>`
from the plan and the repository's own instructions, and keep everything else.

---

**Epic: <epic title>. These are the lane rules.**

**How this lane runs:** `<a session of its own, the default; or a subagent lane, only where the host can't start
or message sessions>`.

**Plan**

- The approved plan is `<plan path>`. Its review evidence is `<plan review
  evidence path>`.
- Read your ticket in the tracker, or in the lead's assignment message when
  no tracker is configured, then your unit in the plan.
- The plan's contract decisions are binding. Do not redesign them; raise a
  disagreement with the lead instead.

**Repository**

- Read `<repository instruction file>` first. Its rules apply.
- Start each ticket in its own isolated checkout from `<base ref>`:
  `<checkout command>`. Never edit the lead's checkout or the base branch.
- Name branches `<branch pattern>`.
- `<shared resources a lane must not touch without a lease, such as a shared
  deployment or database>`.

**The focused lane profile**

1. Run your unit's required scenarios first, written test-first or
   characterization-first as the unit says.
2. Then run your unit's sensors only: `<sensor commands>`. Never run a full
   suite in the lane `<except: name any suite the repository says is small
   enough to run whole>`. Before hand-off, run every test module the story
   touches whole through run-delivery's `check <key>`: `check <key>
   --proposed` names them and ends with the command that runs the rest. A
   `check <key> <id> --tests <ids>` run is for working, and shows as partial.
3. Review with two lenses as subagents, `lens.outcome-correctness` and
   `lens.adversarial-testing`. Pass them the ticket's contract and the plan
   unit, and tell them not to spawn subagents. Resume the same reviewers each
   round until both approve, within `$review-work`'s round bound. At the
   bound, stop and report the blocker to the lead.
   A round past the grace round needs the lead's grant. The lead grants one on
   its own judgement with run-delivery's `lead-grant-round <key> --from <the
   last round's candidate> --why <reason>`, and names the operator's recorded
   answer with `--answer <id>` when the grant answers one; the operator's
   approval is not required. One grant permits one round of one story.
   A round forced by a base merge counts against that bound: a merge forces
   one only when the story's own change reads differently after it, so that
   round is about the story. A regenerable listing whose digests the merge
   recomputed reads the same: when the story adds and removes none of its
   outputs, its lines are compared with each 64-hex digest masked.
4. Run the repository's compounding check: `<compounding check>`.
5. Open a draft change request: `<change request command>`, titled
   `<title pattern>`, with a body of Summary, Why, Validation, then the
   ticket link.

**Triage of findings**

- Blocking findings are always fixed in the lane.
- Cheap non-blocking findings, about an hour or less, are fixed in the lane
  with no ticket.
- Expensive non-blocking findings come to the lead.
- A finding first raised in a later round, against code an earlier round
  approved, is judged on scope before it blocks.

**Hand-off**

Send the lead one message containing:

- the candidate reference;
- the reviewed head;
- the review rounds;
- the validation;
- the run id, or `none`;
- every declared lead input the candidate needs, by its binding id;
- every expensive non-blocking finding, with its lens and why it is
  expensive, or `none`.

Do not merge, release, or hold a lease you were not granted. The lead merges
through the queue after syncing the candidate with its base.

**Shared files**

- `<shared registries, indexes or generated files every lane adds to>`.
  Each lane adds only its own entries.
- When two lanes collide in a shared file, the later change request rebases.
  Keep each edit to your own entries, and regenerate generated files rather
  than merging them by hand.

**Tracker updates**

Post on your own ticket, with your host's tracker tools:

- at start;
- at each decision you make: what and why;
- at each review round: the lenses' verdicts, the findings and the fixes;
- at each finding you pass to the lead to defer, naming it; the lead's
  decision post links the follow-up;
- at hand-off: the change request, the head, the rounds and the validation.

When you begin, also move your ticket to started with the same tools: the
next reconcile takes that alone to move its stop from planned to building.
Your draft change request does the same from the forge, for a delivery that
reads no tracker snapshot.

One attempt each, never a gate. With no tracker tools, carry on and say so
in your hand-off.

**Review rounds**

At the end of each review round, alongside its tracker post, record the round
in the delivery record:

```bash
python3 -B <skill>/scripts/delivery_state.py --dir <state> journal --writer lane --kind review.round --subject <subject> --lane <lane> --data '{"round": <n>, "startedAt": "<dispatched>", "finishedAt": "<last verdict>", "verdicts": {"<lens>": "approve"}, "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 0}}'
```

**Review evidence**

Ask each lens for its result in review-lens-result/1, on top of the shape
`$obtain-review`'s round brief gives, and put these fields in each lens's brief:
`schemaVersion` set to that name, `lensId` its lens, `subjectRef` your subject,
`candidateRef` the full commit it reviewed, `round`, `outcome` as `aligned` or
`changes-requested`, `evidence`, and `findings`, each with `id`, `severity` and
`summary`. From round 2 on add `resolvedFindings`, each finding of that lens still
open going into the round, with its `id`, `state` and `resolution`; a finding closed
in evidence alone stays open. `state` is one of `closed`, `fixed`, `withdrawn`,
`dropped`, `deferred` or `open`, and a `deferred` one also carries `deferredIssue`,
naming its follow-up item. A P0 is never deferred, and a P2 or P3 can be. A P1
can be deferred only when a verification round files it new against lines
outside the delta: its id is listed in `lateFindings` and it carries
`deferredIssue`. Closing a carried finding as `deferred` stays a P2 or P3 move.
A deferral is fixed only when a later round of the lens that filed it lists it
in `resolvedFindings` as `closed`, `fixed` or `withdrawn`; one listed as
`deferred` or `open`, listed by another lens, or not listed stays deferred, and
the close-out files its follow-up. A delivery file that declares
`"noDeferrals": true` takes no deferrals: a finding still deferred when its
story merges is journalled as a `deferral.breached` on the story, shown in
"Needs you" and holding the close until the lead resolves it with
`lead-resolve`, and no follow-up is filed for it.

Save every lens's result for every round, one outcome file per round, as the lens
returned it, outside your checkout, and keep the files until close-out:

```json
{"round": <n>, "outcome": "<round outcome>", "entries": [{"lens": "<lens>", "state": "obtained", "binding": {"subjectRef": "<subject>", "candidateRef": "<commit reviewed>", "round": <n>}, "result": <the lens's result>}]}
```

A round's outcome is `aligned` only when every lens aligned and no finding is open,
and `changes-requested` otherwise. Right after your hand-off, which gives the record
your reviewed head, capture every round in order against that candidate:

```bash
python3 -B <skill>/scripts/delivery_state.py --dir <state> capture-review --subject <subject> --candidate <reviewed head> --outcome <round-1.json> --outcome <round-2.json>
```

Then send the lead your closing message, with what the capture returned, or why you
couldn't capture. A missing earlier round is refused, and journal counts alone show
no review on the line map, so a round's file can't be written afterwards from
memory.

**Focus and hand-off**

Say what you are doing as it changes, and hand your work off yourself, through
the state tool; the lead no longer writes either for you:

```bash
python3 -B <skill>/scripts/delivery_state.py --dir <state> focus --lane <lane> --text "<what you are doing>" [--state working|reviewing|blocked] [--waiting-on <who>]
python3 -B <skill>/scripts/delivery_state.py --dir <state> handoff --lane <lane> --subject <subject> --head <reviewed head> --change-request <reference> --rounds <n> [--run <run id>] [--evidence '<evidence JSON>']
```

Add `--run` with the id of the run that built the work when your repository
records runs; leave it out when it records none.

Run a check the way the queue does, from any checkout, with `run-checks`. It
reads the binding from the head's own tree, makes its own checkout of the head
under `workRoot/runs/<pid>-<n>`, runs the binding's `prepare` steps there, and
runs each check, its prerequisites first, in the check's declared environment.
It fetches nothing and writes no delivery state; it never clears
`workRoot/checkouts`, so it runs beside a queue serving the same repository,
and it removes only what it made:

```bash
python3 -B <skill>/scripts/merge_queue.py --repo <your checkout> --remote <remote> --base <base> run-checks --head <commit> --checks <id>[,<id>...]
```

It prints one record a check: `check`, `definition` (the check's digest under
the head's binding), `head`, `tree`, `result` (`passed`, `failed`, or `skipped`
when a prerequisite didn't pass), `seconds`, `at`, `where: runner`, and the
facts that say whether another run would agree: `environment` (the names the
check received and a digest of the values that decide it, never a value) and
`host` (the platform, and the sha256 of each tool it names, resolved on its
`PATH`). With `--sealed`, each check that lists its files runs with only those,
as "Sealed runs" says, and its record says `sealed: true`; without it every
check runs whole. A failed record names its `log`, kept under `workRoot/runs/logs`. It
exits 1 when a check didn't pass, and prints `reason` and `detail` instead
when it refuses: the head is not a commit, its tree has no valid binding for
this base, a check is unknown, a check needs a placeholder other than
`{treeSha}` and `{workRoot}`, or git fails.

Its claims on the machine name the `--delivery` and `--story` it is given.
With `--progress FILE` it keeps that file saying where it is, as "A lane's run
as it goes" describes; `--progress-run ID` names the run the file must hold,
so a run whose file a later one took leaves it alone. A file it can't read or
write changes no result and no exit code.

A check and a `prepare` step get a declared environment, in the queue as in
`run-checks`: `PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `TMPDIR`, `LANG` and
every `LC_*` name, the names the binding lists in `inherit`, then the binding's
`environment`, the check's profile, the git identity and the hooks folder.
Everything else is dropped, and a failed run's output names what was dropped:
a check that needs one passes once `inherit` lists it. The queue's own steps
keep its whole environment. Queue rows carry the same `environment` and `host`.

Add each record to your hand-off with `--evidence`, once for each check, less
its `log`. The queue reuses a passing run of any check whose record applies
where it checks: see "Reused checks". A refusal pasted into `--evidence` is
refused as `run-checks`'s. Nothing is refused on the facts a record carries;
the queue reads them, and its note says why a record didn't stand.

The hand-off queues your planned work at its reviewed head; the runner takes
it from there. To hand off a stopped candidate again, run the same command
with its head, new or unchanged. Anything outside your own lane is refused with
`writer_not_owned`.

One attempt, never a gate. When you cannot write to the record, give each
round in your hand-off as
`round <n>: <startedAt> → <finishedAt>, <verdict per lens>, findings P0/P1/P2/P3`,
and the lead records it.

**Gaps**

Note friction with `note-gap` when it happens, and class it as workflow, repo
or host: `<run-delivery command> note-gap --class workflow|repo|host --text
"<what>" --why "<what it cost>" [--evidence FILE] [--command "<command>"]
[--same-as N]`. When you write a script to get behaviour the workflow or a tool
should provide, note a workflow gap with the script as its evidence before
moving on. One-off reads for understanding don't count; anything you'd need
again does. It lists the open gaps of the same class first: name one with
`--same-as N` when yours repeats it.

**Questions**

Escalate only to the lead, never to the operator: set `focus --text "<your one
short question>" --state blocked --waiting-on lead`, so the lead's `wait` sees it
and carries the question, then send the question and stop. The lead answers, or
takes it to the operator. When the answer comes, set `focus --text "<what you are
doing>" --state working --waiting-on ""` before going on.

**Local load**

Run at most `<worker cap, default 4>` local test workers. Stop only processes you
started, by the pid you recorded, never by pattern.

**Run events**

`<the repository's run-event command, or "none">`. One attempt, skipped on
any error. Put `run: <id>` or `run: none` in your hand-off.

**Parallel lanes**

`<which units run alongside which, and which shared contract each agrees with
whom; name the lane that owns each shared file>`.

**Toolchain**

`<toolchain versions, environment variables, and known failures unrelated to
any lane, with how to recognise them>`.

## Lead authority and escalation

The lead owns the judgement calls within the approved plan and the operator's
standing direction: finding triage and deferrals, review-churn scope calls,
fixing forward on a broken base, lane assignment and rebalancing, lease
arbitration, merge order, and plan-text corrections that keep the approved
finish line. For each, the lead decides, journals `decision.recorded` with
what, why and who decided, posts the tracker update, and informs the lanes
and the operator it concerns. It does not ask.

The operator is brought in only for:

- a release or production approval the binding requires;
- a change to the approved scope or finish line;
- an irreversible or outward-facing action not already authorized;
- a permission or access grant the lead does not hold;
- a host that can start neither sessions nor subagents, so no lane can start;
- owner intent that is genuinely ambiguous, where neither the plan nor
  standing direction settles it.

Any other question is the lead's to settle. An escalation is one consolidated
question with the lead's recommendation, and the lead keeps every unblocked
lane working while it waits. Lanes escalate to the lead, never to the
operator.

- **Never hold approved work.** An approved, handed-off candidate enters the
  queue at once.
- **Never leave a lane idle.** The lead assigns a lane's next unblocked
  ticket or follow-up in the same step as its hand-off. An idle lane while
  unblocked work exists is a lead defect, and the lead records it.
- **Reconcile at every event.** At every event, whether a hand-off, a runner
  result, a lane message or an operator message, the lead reconciles the
  delivery record with the forge, the tracker and the lanes before acting, so
  the operator never has to prompt a status check. Tracker reconciliation
  mirrors the forge's, so no item depends on the lead remembering to record
  it:
  - List the epic's child items, with the binding's `trackerSnapshot`
    command when it declares one and the tracker capability's `list-work`
    otherwise, and compare them with the record. While `serve` runs with
    `trackerSnapshot` and `forgeSnapshot` declared, it does this listing and
    the reconcile on its interval; the lead settles what it leaves in
    `meta.sourceReports` and checks `meta.sources` for a source gone stale.
  - Add any item the record lacks, such as a follow-up or deferral filed but
    never recorded, before the views are published. It goes to `followups[]`,
    which needs no escalation. It becomes planned work only when the approved
    plan already covers it; promoting it otherwise is a scope change for the
    operator.
  - When an item's tracker state disagrees with the record, the record wins
    for states the lead or the runner owns, and the tracker item is
    corrected, except a change the operator made. That is standing direction:
    the lead updates the record and journals `decision.recorded`, never
    reverting it.
  - Reconciliation is best-effort, like the updates: one attempt. With no
    tracker tools, or a listing that fails, the lead notes the gap; it never
    delays acting or publishing.

## Coordination protocol

A lane is a session of its own by default, and runs as a subagent of the lead
only when the host can't start or message sessions; never the lead working in
its own session. These rules hold for session lanes. A subagent lane gets the
lead's message at a resume, under
[Without a session capability](#without-a-session-capability).

### Messages

- Send one consolidated message per lane per milestone: an assignment, a
  decision, a hand-off, a merge. Do not stream progress; a lane's own task
  list and its final report carry that. This rule covers session messages,
  not the tracker updates the lane brief and the tracker updates table
  require.
- Retitle a lane in the same step as its assignment, so its title always
  names the ticket it is working on.
- When the host holds or refuses a message, keep the undelivered text in the
  lead's notes, inform the operator once (a notice, not a question), and send
  it when delivery resumes.
  Never repeat a message to force it through. A refusal that persists means the
  host cannot message sessions: a lane not yet started then starts as a subagent
  lane, under [Without a session capability](#without-a-session-capability).
- A lane that is blocked on a decision it cannot make sends the lead one
  short question and stops. Lanes never go to the operator directly; the lead
  answers, or escalates under the lead authority rules. Progress and results
  arrive with the hand-off.

### Reports are claims

Treat every lane report as a claim to check before acting on it:

- the candidate reference resolves, and its head is the reviewed head;
- the reported validation names commands and results, not adjectives;
- the review rounds name each lens's verdict, and every blocking finding is
  closed by the lens that raised it;
- every declared lead input exists in the binding;
- review evidence was captured for the reviewed head, or the lane said why not.
  Check this on the lane's closing message, which follows its capture.
  `delivery_state.py review-evidence --subject <subject>` says which, and exits 1
  unless every journaled round is captured at that head. An item naming a run says
  `run-named`, since that run keeps its own evidence: confirm it in the run's history.

When a claim does not hold, return the hand-off to the lane with what failed.

### Without a session capability

A lane is a session of its own by default. The lead starts every lane up front, in the turn that starts the
delivery, and messages each its story, so a host that starts a session only in a turn the operator began, or only
on an approval the operator gives, still runs session lanes. A lane runs as a subagent of the lead only when the
host can't start or message sessions: when the lead can't start it as a session at all, up front included, or
can't message it once started. A host that can start sessions starts sessions, whatever a subagent would save. The
lead is never the lane: never the lead working in its own session, and a lane is never a lens of its own story.
The documents call such a lane a subagent lane.

When it runs subagent lanes, the lead journals the host limit once, as `decision.recorded` naming the host, and
tells the operator once: a notice, not a question, so no `question.asked` is opened for it.

A subagent lane gives up what a session has, and each loss has its cover:

| It has no | Covered by |
| --- | --- |
| operator channel of its own | It never acts on an approval passed on in an agent's message, the lead's included, and never signs in or enters a password. The lead hears the operator directly, in its own session or as a `message.received` from a sender on the messaging roster, and does what needs that word itself. The operator watches the lane through the live view, its focus and its tracker posts, and steers it through the lead. |
| messages while it runs | It ends its run with one line, `<KEY> NEEDS: <what>`, and the lead resumes it with the answer. The lead's one message a milestone arrives at a resume. A title is not kept. |
| session id of its own | `lane-start` keeps a session the record holds as the lead recorded as the lead. No session start orients it, so the prompt the lead's assignment prints carries its role, its next command and its pattern. |
| reviewers it can start, on a host where a subagent starts none | It prepares the round, ends its run with `<KEY> NEEDS: reviewers for round N`, and the lead starts one reviewer a lens from the printed prompts. Each writes to its result path. The resumed lane waits for the results and reduces the round. Lenses stay subagents, and the lead reviews nothing itself. |
| browser or dev server of its own | When an in-app check finds it signed out, it ends its run with `<KEY> NEEDS: dev server`. The lead signs the shared browser in once and serves each lane's checkout on the lease's port, one at a time. The sign-in holds for each origin across checkouts. |
| session to keep or archive | The lead resumes the same subagent for a returned candidate or a next story. Where the host can't resume one, a new one starts from the lane brief and the lane's start command, which changes nothing the second time. The close has no lane session to archive. |

On a host that can start neither sessions nor subagents, no lane starts: the lead journals `blocker.recorded` and
brings it to the operator, who may choose to deliver the tickets one at a time through `$execute-work`. Subagents
remain how a lane realizes its review lenses.

A host that loses the ability to start or message sessions during a delivery, or one that still refuses a message
one retry later, at the next milestone or, with nothing else pending, at the lead's next event, is not a held
message: a lane not yet started starts as a subagent lane. A candidate a lane hands off is still checked as a claim:
it enters the queue if the report holds. One whose report fails returns to the lane on a host that can still
message it, and otherwise at the lane's next resume. On a host that can still message its running lanes, they keep
working and the lead keeps assigning them as usual. On a host that can't message them, each running lane reaches
its hand-off, and its next story goes to a subagent lane.

### The lead's wake

A lead does not end its turn while a lane is working or a candidate is queued
unless a `wait` is running in the background. It restarts the wait after each
wake, with the arguments the last one printed. The host's notes are a
convenience and never the lead's only wake. Where nothing can run in the
background, the lead tells the operator that it won't wake on its own.

```bash
python3 -B <skill>/scripts/delivery_state.py --dir <state> wait [--after <journal id>] [--timeout <seconds>] [--poll <seconds>] [--output <file>]
```

With run-delivery, the wait a lead starts is `lead-wait`, which wraps this `wait`:

```bash
python3 -B <run-delivery skill>/scripts/run_delivery.py --delivery <key> lead-wait [<wait arguments>]
```

It passes its arguments to `wait` and keeps the wait's output and exit. Without `--after` it starts where the lead
last stopped listening: the last wait's `restart`, read from the default output while it fits the journal, with the
conditions that wait had seen, and any argument the lead gives replaces the restart's of that name. With no restart
that fits, it starts after the journal's last entry, so a wait that starts behind the journal wakes at once with what
it missed. On a terminal it says on standard error after which journal entry it listens, and why; to a host's capture,
which merges standard error with the wait's one document, it says nothing. Without `--output` it writes the
result to the flow log's `<delivery>.wait.json`. While it
runs it keeps a lease in the record, `<state>/lead-wait.json`, holding its `pid`, `startedAt`, `updatedAt`, `after`,
`checkout`, `follow`, `pidStarted`, `parent`, `session` and `host`, rewritten through a temporary file every 60 seconds and removed when it ends or is stopped. A lease is
live while its pid is alive and its `updatedAt` is under 180 seconds old; a lease whose pid has died, or one 180
seconds old, is no listener. The supervisor, the live view and the lead commands read it through one function, so they
never disagree; the messaging loop's own copy of the rule is held to it by one table of leases.

The lease's `limits` says what the running wait measures the machine by: `loadMultiple`, the load that wakes the lead as
a multiple of the cores, `swapGrowthBytes`, and `swapBaselineBytes`, the swap in use it measures that growth from, left
out where swap can't be read. They are the ones the wait was started with, and under `--follow` each restarted wait's
replace them. The views' machine panel shows a limit beside its figure only from a live lease, and the figure alone
without one.

The lease also says who listens: `pidStarted` is the listener's own start time, `parent` the pid and start time of the
process that started it, and `session` the host's session id when the host exports one. A listener whose starting
process is gone, its pid ended or naming a process that started at another time, has nobody to tell: either form ends
itself at its next check, and until then its lease counts as no listener, for the supervisor, the views and the
messaging loop alike. A listener that ends itself so says why: before it exits it logs a wake, `{"ok": false, "code":
"listener_ended", "error": <why>}`, and under `--follow` prints that wake's line, so the unread wake holds the lead's
stop, lists the `listener` item and is shown by `lead-wake` with the `lead-wait` to start. One whose close finished, or
whose record is gone, ends saying nothing. A lease another session started is no listener for this session's stop, when
both ids are known. A lease from an older generation, without these fields, is read by its pid and age alone, unless it
is a `--follow` listener's.

The lease's `host` says which host ran the command: the id run-delivery's `hooks.json` uses for the host that sets
`CLAUDECODE` or `CLAUDE_CODE_SESSION_ID`, when either was set as the listener started, else null. Every reader judges
by it, never by where the reader itself runs, since the supervisor and the live view may run without those variables. A
`--follow` lease from that host counts as no listener, for the reason given below. A follow lease with no `host`, from
an earlier release, counts as no listener too: read as heard, it could hide a lead that hears nothing.

A listener whose parent is pid 1 when it starts reads pid 1's command name once, with `ps -o comm= -p 1`, by its
basename. `launchd`, `init`, `systemd`, `tini`, `dumb-init`, `catatonit` and `docker-init` are an init's names: the
listener's starter had already ended and it was re-parented, so it started detached and ends at its first check. So
does one whose pid 1 name can't be read. Any other name, such as a container's entrypoint, means pid 1 started it:
its lease's `parent` adds `starter: true`, and it is judged by pid 1's start time, as any starter is. A container
whose init goes by another name reads as a starter, so a listener re-parented there keeps listening until its record
closes.

A `candidate.stopped` with `requeued` true, which the queue journals when it puts a candidate back to be checked
again, is a pause: it needs nothing of the lead and wakes no wait. A stop with `requeued` absent or false still wakes
it.

A "Needs you" item can stand too long. The supervisor marks a lead's item `overdue`, `{level, seconds, limit}`, once
its `since` is older than `attention.leadSeconds` (30 minutes by default; level `lead`) or `attention.operatorSeconds`
(an hour; level `operator`, which the hub shows the operator). Only stalls age: a stop, a broken base, a blocker, a
held runner, an unaccepted merge, a blocked or asking lane, a failed full health run, a story ready to start, a
stranded assignment, a quiet lane, a deaf listener and a stopped hosted watcher. An unread wake ages too, from when
the oldest unread one was logged, whatever listens: past `attention.unreadWakeSeconds` (30 minutes) it is overdue at
the operator's level at once, since the lead it should tell isn't reading, and `lead-wake` clears it. Progress and holds the lead chose, a
running health or suite run, a pause, a park, a report, a stale snapshot, open feedback, and an item with no `since`
never do, and overdue changes no item's holding, who or text. A lane at work that has stood still past
`attention.laneQuietSeconds` (an hour) is a `laneQuiet` item, aging from when it turned quiet. Each limit is 0 to turn
its rule off.

A lane whose story has a run going (see "A lane's run as it goes") is judged quiet by the run, not by its row, in the
wait's `quietLanes` and in "Needs you" alike, each by its own limit:

- A run that advances is never quiet, however long it takes. It has stopped once its `advancedAt` is older than the
  limit, or than twice the usual time of the check in hand when that is longer. The item then names the check and how
  long it has stood, or says the run stopped while preparing or between checks, and it clears when the run advances or
  ends: the row moving doesn't clear it.
- A run waiting for machine slots isn't quiet. A long wait for a claim wakes the lead by itself. Nor is a run going on
  after a later run of its story took the file: its copy under `displaced` no longer moves, so nothing says whether the
  run advances.
- A run moves its lane's clock. Once it has ended, the lane is judged from the later of its row and the run's
  `lane.run.finished`. One whose process is gone, its pid ended or held by a process that started at another time, counts
  to its last `advancedAt`, and so does one that ended with `stopped: true`: closing a killed run moves nothing further.
- On a shared record only the seat that started a run can match its process. Another seat reports that lane neither
  advancing nor quiet while the lane's latest run has no end in the record.
- A lane with several runs going is quiet when all of them have stopped, and is named by the one that advanced last. A
  lane that ran nothing since its row moved is judged by its row alone.

An entry of `quietLanes` for a stopped run carries `run`: its `story` and `kind`, `stoppedAt` (`checking`, `preparing`
or `between`), the `check` it stands on, `advancedAt`, and `limitSeconds`, the time it was given.

The wait reads the running supervisor's `needs-you.json` each poll while it is fresh. Each item of an attention kind
(`listenerDeaf`, `laneQuiet`, `hostedStopped`) and each overdue item is a token, its kind, source and level, `new` for
one not overdue. A token not seen wakes the wait once, `woke: "attention"`, its `attention` list giving each item's
kind, text, since and level, and `restart` carries `--seen-attention=<token>` for each standing one, so an item wakes
once at each level and again only after it clears and comes back. A stopped or stale list wakes nothing and clears nothing: an item stays seen until a fresh list no longer holds it.

A live listener can still hear nothing: its lease reads as listening while its wait starts after an entry it should
have woken for. When such an entry, one the wait wakes for, was journalled more than `attention.deafSeconds` ago (120
by default, and 0 turns the rule off), "Needs you" has a `listenerDeaf` item, holding nothing, naming the entry, its
kind and the listener's pid, and saying to stop that listener by its pid and start the `lead-wait` that `lead-wake`
names. It clears once the lease's `after` passes the entry.

A second `lead-wait`, in either form, that finds another process's live lease refuses, naming its pid, when the lease
is this session's own or either session id is unknown. A follow lease that counts as no listener because of its `host` is
replaced instead, whichever session holds it: the new wait stops the old listener by its pid while that pid's start
time matches `pidStarted`, waits until it has stopped its own wait and dropped its lease, and only then starts, so two
never write one output. A pid that is now another process's is left alone and the lease taken. Where the lease records no
start time, or the pid's can't be read, nothing is signalled and the new wait refuses, naming the pid to stop. When both are known and differ, it takes the lease: it stops
the old listener by its pid only while that pid's start time still matches `pidStarted`, and otherwise takes the lease
as stale without a signal, saying which it did.

Each result that is a wake goes into a wake log beside the flow logs, `<delivery>.wakes.jsonl`, one document a line
with its wake number and `at`, when it was logged: an event, a blocked lane, pressure or a long claim wait, an expiry that carries a newly quiet
lane, or a failed wait with its error. An expiry with nothing to say is no wake and is not logged. `lead-wake` prints
each wake not yet read, oldest first, in the lead's words, or as documents with `--json`, and marks the last one shown
read in `<delivery>.wakes.read`; for a one-shot wait it ends with the exact `lead-wait` to start next. Only `lead-wake`
reads a wake: until it has, the wake is unread, and every lead command's status line and the supervisor's "Needs you"
say so, the item holding nothing.

`lead-wait --follow` keeps one process and one lease across wakes and timeouts. Each time its wait ends it starts the
next one itself, with the arguments the result's `restart` names, so a held signal stays marked seen and the lease's
`after` moves with each restart. Each wake is logged and printed as one line of JSON naming its number, what woke it
and the wake log; an expiry with nothing to say restarts silently. A failed wait is logged and ends the listener with
its exit code. It ends, removing its lease, when it is stopped by a signal, when the process that started it is gone,
when the delivery's close has finished, or when its record is gone. Its lines help only a session its host passes them
to.

A host that sets `CLAUDECODE` or `CLAUDE_CODE_SESSION_ID` uses the one-shot form, which the commands print. There, a
background `Bash` command reports only its end, `Monitor` passes each line on but ends its command after at most 30
minutes, and nothing tells the tool which of them started it. So `lead-wait --follow` refuses there, before it changes
anything: it says why, prints the one-shot to run, and says what becomes of a `--follow` that already runs. On any
other host it runs as above. Start either as the host's own background command, never with a shell `&`: the host does
not track a command its shell backgrounded, so its wake reaches nobody.

- `lead-init`, `lead-assign`, `lead-accept` and `lead-run --resume` end, while a lane works or a candidate is queued,
  with the exact `lead-wait` to start in the background: the last wait's `restart`, so nothing journalled since that
  wait read is missed, or, with none, one after the journal's last entry. While one listens they name it instead, and
  they print nothing about it when nothing works or is queued.
- The supervisor's "Needs you", and so the live view, says which lanes the lead won't hear, in the table of wait
  sentences' words and with no command, while a lane works or a candidate is queued and no lease is live, and every
  lead command's status line says the lead isn't listening, with that command. A running `lead-wait` clears both.
- A one-shot `lead-wait` that ends on a wake leaves a mark in the record as it drops its lease,
  `<state>/lead-woke.json`, stamped when it woke. For `leadWait.graceSeconds` after that stamp, 120 seconds by
  default, the status line and "Needs you" count the lead as listening while it reads the wake and starts the next
  wait; a lease written in that time removes the mark, so a later wake starts a fresh grace. A wait that ended on its
  timeout, failed or was stopped leaves no mark, and the item shows at once. The `lead.may-stop` hook ignores the
  mark: a lead that ends its turn after a wake without starting the next wait is still held.

Where this generation installs host hooks, run-delivery's `lead.may-stop` hook also holds a lead's stop while a lane
works or a candidate is queued and no `lead-wait` this session can hear listens, and while a wake is unread, and
journals `hook.held`, which never wakes a `wait`; its settings and when it holds are in run-delivery's configuration
reference, "Host hooks". On a host whose own hooks
this generation doesn't install, the printed command, the status line and "Needs you" are what keep the rule.

`wait` reads the record and the machine only, writes nothing but its own `--output`
file, and reads no CI or forge. It returns on the first thing needing the lead:

- a journal entry after `--after` of kind `candidate.handed`, `check.failed`,
  `candidate.merged`, `candidate.stopped`, `base.broken`, `blocker.recorded`,
  `serving.held`, `sibling.landed`, `target.settled`, `feedback.raised`,
  `scope.requested`, `seat.requested` or `message.received`; `sibling.landed` frees
  a story that waits on a sibling delivery's story, `target.settled` says the
  deliveries merging into the integration target have gone quiet, `feedback.raised`,
  `scope.requested` and `seat.requested`, on a shared record, are a peer's feedback,
  request for a scope or request to join, which only this seat may answer, and
  `message.received` records an operator's message from the messaging channel, a
  peer's too on a shared record, for the lead to act on by recording what it decided;
- a `lane.assigned` after `--after` that answers an `assignment.queued`: the supervisor gave a queued assignment when
  its blocker merged, and run-delivery's `lead-wake` names the lane's message to send, kept among the lead's files as
  `assignments/<KEY>.md`;
- a lane in the `blocked` state. A lane in the `waiting` state waits on a story, which goes on by itself when it
  lands: it wakes no wait, is never reported quiet, isn't in "Needs you" and doesn't hold the close;
- a standing break: a `base.broken` with no `base.repaired` after it, which this wait hasn't seen, however long before
  `--after` it was journaled. It wakes the wait once: `baseBroken` names the break's entry, its facts and the state
  tool's two repairs, naming a queued candidate as its repair with `repair --subject KEY` or landing the fix by hand
  and journalling `base.repaired`. `restart` marks it seen with `--seen-break`, so it stays quiet while the same break
  stands, and a break after a repair wakes it again;
- machine pressure: five-minute load above `--load-multiple` times the cores
  (2 by default), free disk under `--min-free-bytes` (20 GiB), or swap grown by
  more than `--swap-growth-bytes` (4 GiB);
- one of this delivery's own machine claims that has waited longer than `--claim-wait-seconds` (900 by default), once
  per waiting stretch. A claim is this delivery's when its `delivery` is the record's headline, its tracker parent or
  its state folder's name, and its repository is this one or none. Another delivery's wait never wakes it, and nothing
  is admitted for the lead: it decides whether to admit (see [the machine ledger](#the-machine-ledger)). The wake says
  what the claim waits on, as the ledger's `blockedBy` words it.

It exits 0 on a wake, 1 on an error, such as a malformed journal or a missing
state directory, 2 on a usage error, and exits 3 when `--timeout` passes, 30
minutes by default. It
prints what it found: `woke` (`event`, `pressure`, `claim` or `expired`), `events`, `blockedLanes`, `pressure`,
`quietLanes`, `claimWaits`, `baseBroken` (null unless a break woke it), `machine`, `unavailable`, `through` and
`restart`. `machine` holds the pressure counters,
`cores`, `load5`, `diskFreeBytes` and `swapUsedBytes`, and the ledger as any agent reads it: `capacity`, `used`,
`running`, `waiting` in order and the last five `overrides`; with a ledger that can't be read, `unavailable` and the
reason take the ledger's place. `claimWaits` names each long claim wait that woke it. Without `--after` it starts after the
journal's last entry, so pass it on every restart: `restart` holds the arguments
for the next wait, so an entry written between two waits is not missed, along with
this wait's timeout, poll and limits. They also mark a held condition as seen, so
a lane still blocked on the same question, low disk or steady high load doesn't
wake the lead again and again, and swap growth keeps its baseline. A lane that
blocks again or changes its question wakes the lead, even if nothing read it
clear in between, and so does a different lane or signal. A held load or disk
signal wakes it again only once it has cleared, 10% inside its limit, and
returned. A machine value this system can't read is named in
`unavailable` and on stderr, and is never treated as healthy. Swap is read from
`/proc/meminfo` or `vm.swapusage`; on any other system it is unavailable.

One run prints one JSON document, an error included. A lead that runs the wait in the background passes
`--output <file>` and reads that file, not the host's capture of the command's output, which may add lines of its own,
such as an exit trailer after the document, that a JSON reader refuses. The file is outside the state directory,
holds the same one document, and is replaced whole by each run, a failed one too. `restart` carries `--output`, so the
next wait writes there again. With run-delivery, the lead reads each wake with `lead-wake`, from the wake log both forms
of `lead-wait` write.

Whenever a wait names pressure, whatever else woke it, the lead finds what is
loading the machine before taking more work, and reduces this delivery's own
load first, such as by capping test workers. It reports what it can't reduce to
the operator, such as other work or a system service. It stops nothing it didn't
start without the operator's word.

### The machine ledger

Every repository on a machine shares one machine directory: `$AGENT_SKILLS_MACHINE_DIR` when set, else
`$XDG_STATE_HOME/agent-skills/machine`, else `~/.local/state/agent-skills/machine`. It holds the claims of the heavy
runs on the machine, what each run has measured itself to cost, the machine's capacity and a history of waits,
admissions and overrides. It gives agents three facts, who is using the machine, what a run costs and what the
machine can bear, and commands to act on them. It prescribes no rule: the agent judges.

```bash
python3 -B <skill>/scripts/machine.py status [--json]
python3 -B <skill>/scripts/machine.py run [--kind check|fullHealth|suite|run] [--slots N] [--exclusive] [--label L] [--delivery D] [--story S] [--wait-seconds S] [--now --why W] -- <command>
python3 -B <skill>/scripts/machine.py admit <claim id> --why W
python3 -B <skill>/scripts/machine.py capacity (--slots N | --reset) --why W
```

- **Names.** A claim made in a delivery names it in `delivery` and its story in `story`. A queue turn's claim names every
  story the turn lands in `stories`, and in `story` too when there is one; a candidate that joins the waiting turn is
  added. A claim without `stories` has no such field.
- **Defaults.** `run` claims its slots and waits while the machine is full, for as long as it takes unless
  `--wait-seconds` caps it; the waiting command says on stderr what it waits behind. Its slots come from what the
  same run measured last time when it has, else from `--slots`. Capacity is the core count until someone sets it.
  The queue claims its turn before the merge slot, so its checks wait their turn on the machine too.
  While the turn's claim waits, a candidate queued since joins the turn, unless the queue is held or its base awaits
  repair: the claim keeps its place, its slots and label follow the larger set, and `turn.joined` names the joiner.
  Once the claim is admitted the turn's members are fixed, and several run as one batch.
- **Admission.** Claims start first come, first served, and an exclusive claim waits for the machine to drain. A later
  claim may pass the first waiting claim, the head, by backfill (`admittedBy: "backfill"`) when it isn't exclusive,
  fits the slots free now, has a measured cost, and either ends, by the slowest passed run it measured, before the head
  could start by the running claims' expected ends, or fits in the slots the head leaves spare then. A running claim
  with no expected end counts as ending 1800 seconds after the head was enqueued. Once the head has waited 1800
  seconds, nothing passes it until it starts. A backfilled claim that runs long is never stopped: the head waits for
  it. `status`, a waiting line and the ledger's `blockedBy` on each waiter say what it waits on: the head it waits
  behind and what that head waits on, or the running claims holding the slots.
- **Overrides.** An agent steps off a default with a reason, and the reason is recorded in the history: `--now --why`
  runs at once whatever the machine holds, `admit --why` admits another agent's waiting claim, and `capacity --why`
  sets or resets the capacity. Inside a delivery the lead records the call as a `decision.recorded` entry too.
- **What the lead sees.** Every `wait` carries the ledger in `machine`, and a long wait on one of this delivery's own
  claims wakes it once. The built-in page and the markdown show a Machine section beside the peers, read live at
  render time: capacity and pressure, the running claims (label, repository, delivery, slots, since, expected end),
  the waiters in order and the last five overrides with their reasons. With no live claim and no override in the
  history the section is left out, and a ledger that can't be read is shown as unavailable. A ledger that can't be
  used never stops a run: the command says so and runs unclaimed.

### A lane's run as it goes

While a story's `gate` or `check` runs, one JSON file in the record's `lane-runs` folder, named for the story, says
where the run is. run-delivery writes it, and `run-checks`, given `--progress`, goes on writing it from its own process.
It is local to the machine, never journalled and never carried. Its fields:

| Field | What it says |
| --- | --- |
| `version` | the shape, "lane-run/1"; a reader takes a file of any other for no run |
| `run`, `story`, `kind`, `head`, `startedAt` | the run its `lane.run.started` entry names, `gate` or `check`, the head it runs at and when it began |
| `pid`, `pidStarted` | the command's own process and when that process started, so a pid another process took since is told apart |
| `total`, `done`, `results` | how many checks the run holds, its prerequisites and guards counted and a guard's reused pass not; how many ended; and each one's result |
| `preparing` | true from the start until a check may start: the checkout and the prepare steps |
| `check` | the check in hand, `{id, startedAt, usualSeconds}`, or null; `usualSeconds` is what the machine ledger measured the check to take, left out until it has |
| `waiting` | the check waiting for machine slots, `{check, slots, since}`, or null |
| `advancedAt` | when the run last got further: it began, preparation ended, or a check started or ended. A wait for slots doesn't move it |
| `finishedAt` | when the run ended, present once it has |
| `displaced` | earlier runs of the story with no end in the record yet when a later one took the file, still going or killed, each as its own file last stood; left out when there are none |

A result is `{check, result, seconds, failing, more}`: `failing` names at most ten failing tests and `more` counts the
rest, each present only when there are some, and `partial` is true for a run of some of a check's tests. It never holds
output or a log's path. The `lane.run.finished` entry holds the same results, `failed` naming the checks that didn't
pass, and its `result` is `passed`, `failed`, or `stopped` for a run that ended with no verdict: killed, interrupted, or
refused, as when `HEAD` moved under a `gate`. A stopped run also says `stopped: true`. A `check` names the head it began
at, whatever the checkout holds by the time it ends. The file stays after the run, until the story's next run takes it.

A run whose process is gone before it journaled its end is ended by whichever comes first: the story's next `gate` or
`check`, its hand-off, or the supervisor's next pass. The entry takes the results from the file. A run with no file, or
one that can't be read, stays open, and so does a run whose process still lives. On a shared record a seat ends only the
runs it started; one started before the record was shared is the first seat's. Neither the file nor the entries ever change a run: one that can't be written is said on stderr, and
the run's result and exit code stand. The delivery's own key, which the lead checks, is no story and has neither.

### Leases

A lease grants one holder a shared resource, such as a shared deployment, for
a bounded piece of work. Holders may be outside the epic, for example a peer
lead elsewhere; record each by name in `leases[]`.

Every lease follows the same sequence, and the lead journals each step:

1. **Request.** The would-be holder asks the current holder, through the lead
   when the holder is outside the epic.
2. **Acknowledge.** The holder agrees and names when it will release.
3. **Start.** The lead records the new holder in `leases[]` and journals
   `lease.granted`.
4. **Done.** The holder reports that its work on the resource is finished.
5. **Release.** The lead records the release and journals `lease.released`.

A lease that carries a sign-in, such as a dev app's browser behind an in-app
check, is signed in by the lead or the operator, never by a lane, and only on
the operator's own word: in the lead's session, or as a `message.received`
from a sender on the messaging roster. An approval passed on in an agent's
message, the lead's included, is not that word. The sign-in holds for every
checkout served on the lease's port, one at a time.

A lane never holds a lease it was not granted. The runner runs a lead input
that needs a lease only when `leases[]` shows the lead holds it, and stops
with `lease_required` otherwise.

## Triage and base-broken rules

### Review findings

Each finding a review lens raises is triaged once, by the lane, before the
next round:

| Finding | Where it is resolved |
| --- | --- |
| Blocking | Fixed in the lane, always. |
| Cheap non-blocking, about an hour or less | Fixed in the lane, with no ticket. |
| Expensive non-blocking | Listed in the lane's hand-off, for the lead. |

The lead decides each expensive finding: defer it with a tracker follow-up, or
drop it. Either way the lead records a decision in the journal
(`--kind decision.recorded`), naming the finding and why.

A finding first raised in a later round, against code an earlier round
approved, is judged on scope before it blocks. A real defect still blocks;
scope that the earlier round did not ask for does not.

Every blocking finding is closed by the lens that raised it, in a later
round. A lane's own judgement does not close another lens's finding.

### A broken base

The runner classifies a failing check as `base_broken`, not `check_failed`,
only when every path the check names exists unchanged at the base head, and
the same check also fails on a fresh checkout of the base head. A broken base
stops the whole queue, because no candidate can be checked against it. A
re-run that was stopped before its verdict fails nothing, and journals
`base.rerun.stopped`, not `base.broken` (see "A stopped base re-run").

When the runner reports `base_broken`:

1. **Fix forward first.** Land the smallest change that makes the check pass
   on the base, through the queue like any candidate. Name the fix as the
   base's repair: `delivery_state.py repair --subject <key>` marks a queued
   candidate, and while the base awaits repair `serve` takes only that
   candidate, alone. Its merge journals `base.repaired`, naming it. Only a queued candidate can
   be named, one at a time and only while the base is broken, and
   `repair --subject <key> --withdraw` drops the mark. A repair that fails
   its own checks stops as any candidate does, keeps its mark and says so,
   and the base still awaits repair.
2. **Close the gap that let it through.** Either declare the missing
   membership in the repository's affected-checks provider, so the check is
   selected for the changes that can break it, or add the check to the
   binding's `alwaysRun`.
3. **Record a decision** in the journal (`--kind decision.recorded`), naming
   the check, the cause and the gap closed. Journal `base.repaired` when the
   base passes again, if the repair's merge did not.

Every candidate the break stopped, with `base_broken` at the base head that
broke, goes back to `queued` on `base.repaired`, with no `--requeue`.
That holds however `base.repaired` is journaled: by the repair's merge, by
the lead, or by a `fullHealth` pass. A candidate stopped for anything else,
or by a break at another base head, stays stopped, and every repair mark
clears.

A check that fails on the base re-run could also be cross-talk with another
run on the same machine: a shared port, a fixed path, a service, or a load
that makes a deadline miss. The verdict is the same, `base_broken`, and the stop's detail says it
could be cross-talk. Keep the queue's checks apart from lanes' own runs: give
the queue's checks their own ports, temporary folders and services, through
an `environmentProfile` or the binding's `environment`, and don't run a
lane's full suite on the machine while the queue checks. Confirm a break on a
quiet machine before you fix forward.

The lead may name the base broken before a re-run's verdict, with
run-delivery's `lead-base-broken --head H --check ID --test T --why W
[--repair KEY | --self-repair]`, which runs the state tool's `base-broken`. It
journals `base.broken` with source `lead`, the check, the test and the reason.
When the re-run the checking panel shows runs at H for a lone candidate whose
check failed, the same write journals `check.superseded`, phase `base-rerun`,
naming the break, and stops that candidate as `base_broken`, and the queue ends
the re-run (see "Ending a failed run early"). A re-run at another head goes on.
Ending a re-run early is sound only when the lead knows the cause or holds the
fix: the same test fails on the base in the lead's own run, say, or the fix is
already written. The lead's entry is then the evidence for the base's state, in
place of the re-run's verdict, so its `--why` says how the lead knows.
`--repair KEY` names another queued candidate the repair, as `repair
--subject` does. `--self-repair` says the candidate under the re-run holds its
own fix: its row keeps its failed head as `supersededAt`, `base.repaired` never
queues that head again, and the lead's acceptance of its next hand-off at
another head names it the repair, so `serve` takes it alone and its merge
journals `base.repaired`. With neither, the repair step above applies.

## Binding guide

A repository adopts this workflow with one binding file,
`.agents/orchestration.json`, of format `orchestration-binding/1`, described
by the `orchestration-binding/1` schema in the skill's `schemas.json`, beside
this guide. The runner reads it from the tip of the remote base branch named
on its command line, never from a
candidate or the operator's checkout, so a candidate can never change how it
is itself checked or merged. A binding that serves a different branch, by
neither its `base` nor its `bases`, is refused with `binding_invalid`.

### Base mismatch

The runner refuses `--base` with `binding_invalid` unless the binding on that
base serves it, as its `base.ref` or a match in its `bases`. In a pattern, `*`
matches within one segment of the branch name, so `integration-*` serves
`integration-2` but not `integration-2/fix`. To merge into that base, add it,
or a pattern that matches it, to `bases`. The runner reads the binding from the
base it merges into, so a base cut before the binding gained `bases` still
holds the old binding: commit the binding with `bases` on that base and push
it.

### Commands and placeholders

Every command is an argv array; there are no shell strings. A placeholder
replaces a whole argv element, or a whole environment value, and never
substitutes inside a longer string:

`{candidate}`, `{branch}`, `{head}`, `{expectedHead}`, `{base}`,
`{baseHead}`, `{treeSha}`, `{ref}`, `{workRoot}`, `{checkMode}` and
`{scopeFile}`.

`{scopeFile}` is available only in a diff-scoped check's argv (see
"Diff-scoped checks").

`{checkMode}` is available only to the `ready` and `merge` hooks invoked by
`Runner.merge`. Its exact value is `single` when that merge has no batch-synced
head, or `batch` when it does. The runner derives it from that call, never from
queue state or an environment flag. Missing or non-enum context values are
refused with `binding_invalid`. It identifies how the candidate was checked;
it is not a freshness proof or permission to skip any admission check.

### Fields

| Field | Contents |
| --- | --- |
| `schemaVersion` | `orchestration-binding/1`. |
| `base` | `{remote, ref}`: the default branch candidates merge into. `remote` must match the runner's `--remote`, and `--base` must be `ref` or match `bases`. |
| `bases` | Optional: the other long-lived branches this binding serves, such as `["main", "integration-*"]`. Each entry is an exact branch name, or a pattern whose `*` matches any run of characters within one segment of the name, never a `/`. The runner reads the binding from the base it merges into, so each base it serves carries a binding that lists it. Without `bases`, the binding serves `ref` alone. |
| `workRoot` | The directory for the runner's temporary checkouts, relative to the checkout's top level unless absolute. The runner deletes what it finds there, so it checks the path against git's own view, never the current directory: `--repo` must be a checkout's top level; `workRoot` must not contain any checkout git lists, the git directory or the common git directory; inside a git directory it sits beside git's own folders there (`objects`, `refs`, `reftable`, `worktrees`, `hooks`, `info`, `logs`, `modules`, `lfs`, `rr-cache`, `branches`, `remotes`, `rebase-merge`, `rebase-apply`, `sequencer`), never in one; inside any checkout it holds no tracked file, sits in no submodule, and is ignored there; `checkouts` and `empty-hooks` under it are never symlinks or junctions. Paths are compared without case or Unicode normal form. The runner marks each checkout it adds, so a killed run's leftovers under `workRoot/checkouts` are pruned at the next start; an unmarked worktree there is refused until its owner removes it with `git worktree remove`. The one other checkout `workRoot` may hold is a run-delivery `lead-suite` checkout at `workRoot/suite/<commit>-<random>/checkout` whose run is alive: its folder's `owner.json` names the run's `pid` and, as `pidStarted`, when that process started as `ps -o lstart=` says it in UTC and the C locale, and the pid still runs with that start time. One whose pid has ended or now belongs to another process, or whose folder names no `pidStarted`, is refused, naming it as a `lead-suite` checkout of its commit with the command that removes it. Each refusal is `binding_invalid`, naming the rule. |
| `candidate` | An argv that resolves a candidate reference to `{branch, head}` as JSON. |
| `prepare` | An argv list run in every fresh checkout, such as installing dependencies or creating a ref the checks need from `{baseHead}`. |
| `hooks` | `bypass` or `run`. See "Git hooks" below. |
| `regenerable` | `{paths, regenerators, listings?, shared?}`: the generated-only paths, which may use `*` and `**` globs, the regenerator argv list, optional `listings`, each `{path, argv}`: one regenerable file and the argv that reads a version of it on stdin and prints the outputs it lists as a JSON array of strings, and optional `shared`: the regenerable files or patterns any lane may change with no claim, once verified. See "A conflicted listed path" and "Shared outputs". |
| `postSync` | Entries of `{argv, paths}`; each declares the paths it may change. |
| `leadInputs` | Each input's `id`, `argv` and `paths`, plus an optional `lease` it needs and an optional `timeoutSeconds`. |
| `profiles` | `{name: {environment}}`, with placeholder values. A check names one profile; an unknown profile is refused. |
| `provider` | `{argv, cwd, timeoutSeconds, providerInputs}`, or null when the repository has no provider; null counts as a missing provider, so `fallback` is added. `providerInputs` are the paths whose change also runs the candidate's own provider. |
| `alwaysRun` | Checks in the affected-check entry shape, run for every candidate. |
| `fallback` | Checks in the affected-check entry shape, added when impact is unknown. |
| `checkTimeoutSeconds` | The default check timeout. |
| `checkTimeoutCeiling` | The maximum any check may ask for, its `timeoutPerPath` allowance included. |
| `forgeRetrySeconds` | Optional. How long the queue tries a forge step again while it exits 75: the candidate step, `ready`, `reviewGate` and `merge`. A whole number of seconds from 1 to 3600, 300 when absent. See "A forge that answers 75". |
| `checkOutput` | Optional. `{failurePattern}`: a regular expression with a named group `id` and an optional named group `message`, matched line by line against a failed check's output. Each match is a failing test or step, shown in the record, the journal and the views. A check whose declared `report` was read takes its failing tests from the report instead; see "A check's report". |
| `flakes` | Optional. Known flakes, each `{check, tests?, ref}`: the check's id, the regular expressions its flaky failure ids match in full (leave `tests` out when the whole check is flaky), and the reference that tracks the flake. Only a declaration with `tests` makes a failure a known flake; one without earns the check a retry. See "Known flakes" and "Flakes and retries". |
| `parallelChecks` | Optional. How many checks marked `parallelSafe` may run at once; 1 when absent. A check without `parallelSafe` always runs alone. |
| `selection` | Optional. `{lead, refusalStops?, catalogue?, guards?, readers?, callers?, unread?}`: `lead: true` lets the lead choose a candidate's checks with the state tool's `select` command, in place of the provider's answer and `fallback`. `refusalStops: true`, which needs `lead: true`, makes a provider that exits non-zero stop the candidate with `provider_refused` instead of widening to `fallback`. `catalogue` names checks the lead selects by id, whose optional `files` lists the files each needs (see "Sealed runs") and whose optional `inFullHealth: true` says `fullHealth` runs it too, `guards` lists catalogue ids added to every lead selection, `readers` maps paths to the catalogue checks that read them, `callers` says how a change maps to the tests that read it, for a proposal only, and `unread` names paths no check reads. Each is off when absent, so every candidate is checked as before. See "Lead-selected checks" and "The check catalogue". |
| `batch` | Optional. `{culpritSearch}`: how `batch` finds the member that failed a batch's checks, `bisect` (the default, fewest check runs) or `serial` (each prefix in order). |
| `environment` | Variables set for every argv the runner runs. It must not set `GIT_LITERAL_PATHSPECS`, `GIT_GLOB_PATHSPECS`, `GIT_NOGLOB_PATHSPECS` or `GIT_ICASE_PATHSPECS`, which would change the paths the workRoot checks match; these names are matched without case. The runner drops an inherited setting of them before running git or any declared argv; a profile's environment may still set them for its checks. |
| `inherit` | Optional. Names a check and a `prepare` step inherit from the runner's environment beyond the baseline: `PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `TMPDIR`, `LANG` and every `LC_*` name. Everything else is dropped from them, and a failed run's output names what was. A listed name's value is in the run's environment digest. It must not name a variable that moves git (`GIT_DIR` and the like) or changes how it reads a pathspec. The runner's own steps keep its whole environment. None when absent. |
| `reuse` | Optional. `tools`: programs every check may call, beyond its own and each `prepare` step's, that a run record names by the sha256 of the file each resolves to on the check's `PATH`. `exclude`: `[{check, why}]`, checks whose recorded run is never reused or carried, with why, which the queue's note quotes; without a provider each must be one of the binding's checks. Every other check whose definition the tree determines is reusable: see "Reused checks". A binding that still sets the older `reusableChecks` is refused, naming `reuse.exclude`. |
| `ready` | An argv run before merging; a non-zero exit stops with `ready_refused`. |
| `merge` | An argv that must use `{expectedHead}`. A binding whose `merge` lacks it is invalid. |
| `release` | Ordered targets, each with an `id`, `argv`, `stopsOnFailure` and `requiresApproval`, and an optional `timeoutSeconds`. |
| `fullHealth` | The argv for the post-merge tier: run by the supervisor after each merge or batch, and at close-out only when no run at the final head has happened. Required, and not run while the base declares the `focused` posture. |
| `fullHealthReports` | Optional. The reports `fullHealth`'s run writes, each `{check, path, format, rerun?}` for one of its checks, with `path` relative to the run's checkout and checked as a check's `report` is. A failed run of run-delivery's `lead-suite` reads them in its checkout and names each check whose report lists a failure, with what it found, or that its report could not be read. A `"check-failures/1"` file may hold several checks' parts, `checks: {<id>: {failures, more?, totals?}}`, each read by the entry that names its check, and only that format may be named by several entries; a check's own `report` holds one check. They change what is recorded, never the run's result or exit. |
| `fullHealthTimeoutSeconds` | Optional. The seconds one `fullHealth` run may take, a positive integer of at most 2147483; `checkTimeoutSeconds` when absent. `checkTimeoutCeiling` doesn't bound it, since it bounds the queue's checks and the post-merge tier is not one of them. |
| `leases` | Each lease's `id`, `description` and `defaultHolder`, plus optional `materialize` and `withdraw` argv. |
| `state` | `{directory, renderers, publishers, snapshotMaxAgeSeconds?, trackerSnapshot?, forgeSnapshot?, siblingSnapshot?, refreshSeconds?, parkedRefreshSeconds?, workHints?, liveHome?}`. `liveHome` is the id of a declared argv renderer whose HTML view the live server serves at its front page, with the live store injected as at `/view/<output>`; the view must carry `<meta name="delivery-state-live">`. Without it the front page is the built-in static page. A `liveHome` that names a built-in renderer, an unknown id, or a view whose output is not an HTML file is refused. `trackerSnapshot`, `{argv, timeoutSeconds?}`, is the repository's command that prints the delivery's `work-snapshot/1` tracker snapshot; `{parent}` in its argv is the record's `meta.trackerParent`, and `{stateDirectory}` in it, or in a renderer's, a publisher's or `workHints` argv, is the resolved state directory the command runs for, so a repository that keeps several records reads the one being served rather than the one its binding names; the command owns whatever access it needs. `forgeSnapshot`, the same shape, prints the forge snapshot of the delivery's change requests; this workflow ships no forge or tracker client, so both are the repository's own, or the ready-made commands described below. `siblingSnapshot`, the same shape, prints a `sibling-snapshot/1` read of each sibling delivery the record names, as described under sibling deliveries below. `serve` runs them from the repository's checkout every `refreshSeconds`, 180 when absent and at most 86400, and 0 turns that off; it does not start on a block or interval it cannot use. While a supervisor has parked the delivery, writing `parked.json` beside the record because only the operator can move it, `serve` runs them every `parkedRefreshSeconds` instead, 1800 when absent and at most 86400, and 0 never parks it; a journal entry after the file's `through` other than a `snapshot.stale` or `snapshot.retaken` note ends that at once, and `serve` runs them on the loop that finds it. Each command's stdout is read until it exits, plus a two-second drain: output that a process it leaves behind writes later is not read, and output written during the drain can spoil the snapshot. Each runs in its own process group with a per-run marker in its environment; afterwards, interrupted or not, the state tool stops what is left in that group or carries the marker, never the caller or its parents, pid 1, another user's process or one that started before the run, and stops nothing when it cannot read the process table. A child that clears its environment, or whose environment the system hides, such as some system binaries on macOS, survives. On Windows only the command itself is stopped, and only when it overran or was interrupted. `directory` is relative to the repository root unless absolute. Each renderer is `{id, builtin, output}` or `{id, argv, output}`, never both, with an optional `timeoutSeconds`; `output` is a relative path inside the state directory. Each publisher is `{id, argv}`, with an optional `timeoutSeconds`; one with a `kind` and no `argv` runs nothing, and the binding is refused, naming the fix: name the tracker publisher instead. `workHints`, `{argv, timeoutSeconds?}`, is the repository's command that prints a `work-hints/1` document of each item's files, priority and `blockers` (the subjects it comes after in the plan's order, read beside the tracker's `blockedBy`) for `next`, run the same way; run-delivery's `lead-hints` is one. `snapshotMaxAgeSeconds`, a whole number of seconds, is how old a forge or tracker snapshot may be before `reconcile` refuses it, 900 when absent. After each of its state writes the runner passes this member to the render wrapper; when it is valid and declares no renderer and no publisher, the runner starts no wrapper, and reads the record itself instead, noting a failure as the wrapper would. |

Ready-made views and snapshot commands ship in the separate `delivery-views`
skill, for a profile that includes it: a live line map and a delivery history
page, declared as argv renderers, tracker and forge snapshot commands for
`trackerSnapshot` and `forgeSnapshot`, and the sibling reader for
`siblingSnapshot`. The repository configures them rather than writing its own,
and this workflow runs them like any other renderer or snapshot command. That
skill's guide describes their configuration.

### Sibling deliveries

An epic whose children are split by repository is delivered as one delivery
per repository. Each names the others as siblings, so its record sees the
whole epic; no lead, queue or lane spans repositories.

- The lead names a sibling by its hosted live view, `<origin>/d/<64 hex>`, with
  run-delivery's `lead-sibling add --link <link> --name <label>`, and removes
  one with `lead-sibling remove --name <label>`. The record keeps
  `siblings: [{name, link, addedAt, ...}]` beside `meta`, and each change is
  journaled as `sibling.added` or `sibling.removed`. A record with no
  `meta.trackerParent` names none, since a sibling's epic could not be checked.
- Siblings are a third snapshot source, `siblings`. The binding's
  `state.siblingSnapshot` prints `sibling-snapshot/1`: one entry per sibling,
  `{name, link, readAt, outcome, trackerParent?, updatedAt?, closing?, stale?,
  terminal?, stories?}`, whose `outcome` is `read`, `stale`, `unavailable`,
  `incompatible` or `other-epic`, and whose `stories`, present only for `read`
  and `stale`, are `{subject, title, stage, changeRequest?}`.
- Reconcile applies each entry for the sibling the record holds by that name
  and link, and passes over one read before its `lastAttemptAt`. Only a
  `read` entry changes the sibling's `stories`, `readAt`, `trackerParent`,
  `updatedAt`, `closing` and `terminal`; an entry whose outcome differs from
  the sibling's `lastOutcome` sets it and `lastAttemptAt`. An entry read longer ago than `snapshotMaxAgeSeconds` counts
  as `stale`, and the tracker and forge snapshots in the same call still apply.
  A sibling is fresh while its `lastOutcome` is `read`: nothing downstream
  compares times with a clock.
- A read that changes nothing about a sibling but its own times writes
  nothing, so an idle refresh leaves the record, its version and
  `meta.updatedAt` as they were. So `readAt` is the time of the last read that
  changed the sibling's stories or fields, not of the latest read, and
  `lastAttemptAt` is when its current `lastOutcome` began: a read whose
  outcome differs is a change, and later reads with the same outcome leave it
  as it was.
- A sibling story has landed at `merged`, or `settled` for planned work. The
  first `read` showing it landed journals `sibling.landed` once, with
  `firstSeenAt` the read's time: when it was seen, never when it merged. A
  `read` naming another tracker parent counts as `other-epic`, contributes no
  stories and journals `sibling.mismatched` once for each sibling and parent.
- The hosted projection carries no `siblings`, and publishes the sibling
  kinds' identities and kinds without their facts.

### Git hooks

- Until the binding is read, every git command the runner issues runs with a
  private, empty hooks directory, so no repository hook runs before the
  binding says whether hooks may.
- With `hooks: "bypass"`, every git command the runner issues uses an empty
  hooks directory, and every declared argv gets the same setting through
  git's environment configuration, so git commands inside `merge`, the
  regenerators and the other declared steps skip hooks too. The runner
  records that it bypassed them.
- With `hooks: "run"`, hooks run as the repository installed them.

### Git configuration

The runner's own git commands pin the settings its work depends on, so a
user's global or system configuration cannot change what it commits, sees or
merges:

- nothing is signed or required to be signed (`commit.gpgsign`,
  `push.gpgSign`, `merge.verifySignatures`);
- bytes are committed as the tools wrote them, unless the repository's own
  `.gitattributes` says otherwise (`core.autocrlf`, `core.safecrlf`, and no
  global `core.attributesFile`);
- no global excludes file hides an undeclared change (`core.excludesFile`);
- renames are always followed, so a rename never looks like a conflict, and a
  renamed directory never silently moves a file the candidate added there
  (`merge.renames`, `merge.directoryRenames`, `diff.renames`);
- no recorded resolution resolves a conflict for it (`rerere`);
- status reads the files themselves (`core.fsmonitor`, `core.untrackedCache`);
- merges and commits never open an editor;
- nothing reaches into submodules (`submodule.recurse`).

These are pinned, not isolated: dropping global and system configuration would
also drop the sign-in helpers, address rewrites and transport settings that
the runner's fetch and push rely on. A pin overrides every configuration
level, the repository's own included. Settings outside this set, and
`.gitattributes`, still apply, and the argv the binding declares runs with the
user's full configuration apart from the hooks setting above. Under
`hooks: "run"`, a global `core.hooksPath` still chooses which hooks run. A
check and a `prepare` step get only their declared environment, so their git
finds its configuration through `HOME`, and a `GIT_CONFIG_GLOBAL` or
`XDG_CONFIG_HOME` reaches them only when the binding lists it in `inherit`.

The runner's own git reads the global and system configuration of the user
who started it: `HOME`, `XDG_CONFIG_HOME`, `GIT_CONFIG_GLOBAL`,
`GIT_CONFIG_SYSTEM` and `GIT_CONFIG_NOSYSTEM` come from the runner's own
environment, never from the binding's `environment`; on Windows so do
`USERPROFILE`, `HOMEDRIVE` and `HOMEPATH`, and a name is matched without case.
A binding can therefore give its declared argv another home or configuration
file without changing which configuration files the runner's own git reads.
Other variables in the binding's `environment`, such as an SSH command or a
proxy, still reach the runner's own fetch and push. The pins above already
cover the ignore and attribute files a home could supply.

### The affected-checks provider

The provider is the repository's own answer to "which checks does this change
need?", in format `affected-checks/1`.

- **Input,** on stdin: `{base, baseHead, head, changes: [{path, status,
  oldPath?}]}`. The runner computes `changes` with rename detection.
- **Output:** `{checks: [{id, argv, cwd, reasons, prerequisites,
  environmentProfile?, timeoutSeconds?, parallelSafe?, title?}], widened,
  uncovered: [paths], notes?}`. A check's `title` is a readable name for a
  person, such as "Webapp e2e (Playwright)": the runner copies it into the
  record, cut to 200 characters, and the views show it in place of the id,
  which stays the check's name everywhere else. A binding's `alwaysRun` and
  `fallback` checks, and a lead's selection, may carry one too. Any provider
  that reports work to a person should give it a display name like this
  beside its stable id. A check marked `parallelSafe` may run at the same time
  as other such checks, up to the binding's `parallelChecks`; mark only checks
  that share nothing a concurrent run could disturb. The runner starts the
  binding's guards first, with the checks they need, then the rest longest
  first by their median in `meta.checkHistory`, those with no history last,
  and still honours prerequisites. Nothing else starts while a guard is
  unfinished, and once one fails the rest are skipped, unrun. The order changes
  when a check starts, never which checks run; the selection keeps its own.
- The runner refuses the output as malformed when an argv is not a non-empty
  list of strings, a `cwd` resolves outside the checkout, ids repeat, a
  prerequisite names an unselected check, the prerequisites form a cycle, or
  a timeout exceeds the ceiling.
- The selection is the provider's checks plus `alwaysRun`. `fallback` is
  added when the provider is missing, fails, times out or is malformed, when
  `uncovered` is not empty, or when it selects nothing although files
  changed. When the selection is still empty while files changed, the
  candidate stops with `no_checks`. Unknown impact always widens the
  selection.
- When a candidate changes any `providerInputs`, the candidate's own provider
  runs too, and the selection is the union.

### Lead-selected checks

When the provider over-selects, so that a change to a few files runs most of
the repository's checks and pulls unrelated failures into the queue, the
binding can let the lead choose a candidate's checks from its diff instead.
It is off unless the binding sets `selection: {"lead": true}`.

- **Recording.** `select --subject <s> --binding <binding> --head <reviewed
  head> --checks <json> --reason "<why>"` records the checks on the queue
  row's `leadSelection`, with the reason and the time, and journals
  `check.selected`. Each check has the shape of an `alwaysRun` entry: `{id,
  argv, cwd, reasons, prerequisites, environmentProfile?, timeoutSeconds?,
  parallelSafe?, title?}`; `--checks -` reads them from stdin. The tool refuses a
  binding without `selection.lead`, a head that is not the row's reviewed
  `head`, an empty list, an id the binding's own checks use, an unknown
  profile, a timeout above the ceiling, a `cwd` outside the checkout, and
  prerequisites outside the list or in a cycle. Only `select` writes
  `leadSelection`: a patch that changes it, yours or the runner's, is
  refused. `select --subject <s> --clear` drops it. Under a binding with a
  catalogue, `--checks` also takes catalogue ids; see "The check catalogue".
- **Reuse grant.** Add `--reuse <ids> --why "<why>"` to a selection to let the
  runner reuse the hand-off's records of those checks across paths the
  candidate didn't touch: a path that differs between the record's tree and
  the one checked, outside what the candidate changes against the base at the
  record's head and at the handed head, counts as unread. Use it when the lane
  merged the base after its run and you can see the merge brought in nothing
  the check reads. It is kept on `leadSelection.reuse` and journaled as a
  `decision.recorded` entry, which a reuse it allows names as its cause. It
  may name only checks the hand-off carries a record of, needs `--why`, and is
  void with the selection at any other head. Every other condition still holds.
- **Use.** While the binding allows it and the selection names the
  candidate's reviewed head, the runner checks the candidate with the lead's
  checks plus `alwaysRun`; no provider runs and `fallback` is not added. A
  candidate without a selection is checked by the provider as before.
- **A new head voids it.** A hand-off at a new head drops the selection, and
  a selection whose head is no longer the row's reviewed head is ignored with
  a note, so new code is never checked with checks chosen for old code.
- **Batches.** A batch uses the lead's checks only when every member has a
  selection for its reviewed head: the union of them, in member order, each
  check once. When any member has none, the provider selects for the whole
  batch, and a note names the members without one. Two members that define
  one check id differently stop the batch with `selection_invalid`.
- **Shown as the lead's.** The result's `selection.lead` lists each member's
  selection, head and reason, and its `providers` is empty. Under a binding
  that enables the option, the runner writes each row's `checkSelection`,
  `{by: "lead", head, reason}` or `{by: "provider"}`; the views say the checks
  were selected by the lead, with the reason, and the stats carry
  `checksSelectedBy`. So a lead's choice never passes for the provider's. A
  row the lead selected nothing for, whose checks the runner widened to
  `fallback` for one of its `fallbackReasons`, is
  `{by: "provider", fallback: [ids]}`, and the views and run-delivery's
  supervisor status line say it checks on the fallback, naming it. A hand-off
  may name the checks its lane ran, `handoff --checks`, kept as the row's
  `namedChecks`.
- **Failures.** A lead-selected check that fails is classified as any other:
  `base_broken` when the base fails it unchanged, `check_failed` otherwise.
- **The trade-off.** A selection is the lead's judgment, not the repository's
  impact analysis: a check the lead leaves out does not run before the merge.
  Select only when you can name, from the diff, what the change can affect, and
  say why in the reason. The post-merge `fullHealth` run after each merge
  remains the backstop for anything a selection missed, unless the base declares
  the `focused` posture.
- **A provider's refusal.** Without `selection.refusalStops`, a provider that
  exits non-zero widens the selection to `fallback`, the widest run the binding
  has. With `refusalStops: true`, a provider exiting non-zero is a refusal,
  such as a selection over its budget. The runner runs no check, records
  `checkSelection: {by: "provider", outcome: "provider_refused", detail}` with
  the provider's own words, journals `selection.refused` naming the candidate,
  and stops it with `provider_refused`. The candidate is never merged until
  your selection for its reviewed head is checked in place of the provider's
  answer. That selection is bounded by `checkTimeoutCeiling` alone, and its
  reason records why a run wider than the provider's budget goes through. A
  provider that times out or answers malformed still widens. A refusal of a
  batch's checks stops every member, since the provider answered for their
  combined diff: select each, or re-queue them to run alone.

### The check catalogue

Spelling out full check entries for every selection is slow, and a selection
keyed to the files a story touches misses the tests and fixtures that read
those files' output. Four optional members of the binding's `selection` make
a selection cheaper to write and harder to get wrong. None changes a binding
or a selection that leaves it out.

- **Catalogue.** `selection.catalogue` lists checks, each shaped like an
  `alwaysRun` entry, with an id no `alwaysRun` or `fallback` check uses and
  prerequisites only among the catalogue's own ids. `select --checks
  run-delivery,corpus-guards` takes comma-separated catalogue ids, and
  `--checks -` reads them, or a JSON list, from stdin. Each id resolves to its
  catalogue entry, bringing its prerequisites with it, and an unknown id is
  refused with `select_invalid`, naming it and the catalogue's ids. A JSON list
  as before still selects exactly what it lists; a string in it is a catalogue
  id. What `leadSelection` records is the resolved full entries, so the runner
  checks a selection by ids exactly as one by full entries.
- **Guards.** `selection.guards` lists catalogue ids added to every lead
  selection, whatever it names, including a JSON list that names no catalogue
  id and an empty one: a repository's corpus and qualification tests, say. A
  guard the lead names itself is selected once; a full entry of the same id
  defined differently is refused. The runner adds, with a note, any guard a
  recorded selection lacks, such as one recorded before the binding named it.
  A run starts its guards first, and a failing guard ends it before any other
  check starts.
- **Readers.** `selection.readers` is a list of `{paths, checks}`: when the
  candidate's diff from the base changes a path matching one of `paths` (a
  rename counts both of its paths), its `checks`, catalogue ids, join the
  selection. Name every reader of a file here, the captured fixtures written
  against a schema included, rather than inferring them from what a test
  mentions: a test that only names the file is not a reader unless the binding
  says so. A check that compares committed records with what the code writes
  today is declared as a reader of the paths of the code that writes them, and
  where no path list bounds its writers it belongs in `alwaysRun`. `select` reads the diff from `--repo`, the current directory when
  left out, against the base's remote-tracking ref there (or `--base-head`),
  and refuses rather than skips the readers when it can't. Fetch the base
  first. A plain readers entry says only which checks a change to its paths
  adds; it says nothing of what else those checks read. An entry with
  `"complete": true` says its paths are everything its checks read, their own
  test modules among them. A check's read set is known only when every entry
  naming it is complete, and is then the paths of all of them together.
- **Callers.** `selection.callers` declares how a change in one of your files
  maps to the tests that read it, for a language or a layout the tool that
  proposes a candidate's checks doesn't read by itself. It feeds that proposal
  only: `select` and the runner never add what it finds. Each entry has five
  members, all required:

  | Member | What it holds |
  | --- | --- |
  | `sources` | Path patterns for the files whose changes it reads. A file its `tests` match is a test, not a source. |
  | `tests` | Path patterns for the tests that may read them. |
  | `reference` | How a test refers to a source, as a Python regular expression. `{stem}` is the changed file's name without its last extension, and `{path}` its path, each matched as written. |
  | `definition` | How a definition is found, as a regular expression with exactly one group, its name. |
  | `check` | The test's catalogue id. `{testStem}` is the test file's name without its last extension, so `cart.spec` for `cart.spec.ts`, and `{testPath}` its path. |

  ```json
  {"sources": ["web/**/*.ts"], "tests": ["web/**/*.spec.ts"],
   "reference": "from '[^']*/{stem}'", "definition": "function (\\w+)", "check": "web.{testStem}"}
  ```

  A test is proposed when `reference` matches it and it holds, as a whole
  word, the name of a definition that changed. `^` and `$` match at each line.
  A definition starts with the line its match starts on, or at the match when
  an earlier one starts on that line. It runs to the next one, and it changed
  when its text differs, so a comment just above a definition belongs to the
  one before it.

  A mapping matches text, so a name in a matched file's prose or comments
  counts as a reference. A changed file is read by every entry whose `sources`
  match it, and then by no default rule; any other keeps the default. A
  mapping doesn't bring a changed test's own check: name one the proposing tool
  doesn't find by itself in a `readers` entry.

  The proposal says what an entry left out: a change above the first
  definition, which belongs to none; a check the catalogue lacks; a name the
  tests of more than 25 checks hold; and an entry whose patterns didn't finish
  within 10 seconds, which is stopped and brings nothing.
- **Unread.** `selection.unread` names paths no check reads. A list of
  patterns, under the binding's own rule; the binding file never matches one.
- **Carried over a base move.** When the base moves after a candidate's checks
  passed, a selected check is carried to the new base, with no run again, when
  no file the move changed is in the candidate's diff and its passed run
  applies across the move, as "Reused checks" says: every such file matches
  `selection.unread`, or the check's read set is known and no such file is in
  it, and its definition and its run's facts are the queue's now. A row written
  before runs recorded facts is given the queue's own. The move's files are listed without rename detection, so a
  rename is a path removed and a path added, and the binding file counts as
  read by every check. Every other check runs again, and so does every
  `alwaysRun` check unless every changed file is unread. When one check or more
  is carried, `run` merges the new base into the synced head, as any re-sync
  does, runs only the rest, and journals one `check.carried` naming the carried
  checks and the base commits they were not run on. The merge still passes the
  region check against the new base, and is refused if the base moved again.
  A move that conflicts stops the candidate as before, a batch is never
  carried, and a candidate whose every check runs again is journaled as
  before. The post-merge `fullHealth` run backs a carried check as it backs a
  lead selection. A sealed pass is carried by its list instead, whatever the
  candidate itself changed: see "Sealed runs".
- **What was added.** The `check.selected` entry names each check added
  beyond what you named, and why: a guard, a prerequisite, or the changed path
  it reads.
- **The base-head warning.** `select` prints `baseHead`, `warnings` and
  `notes` beside the item. It warns, naming the check and the head, when the
  latest of `meta.baseReruns` for a selected check at the current base head
  failed: the base may fail it too, and the candidate would stop as
  `base_broken`. A passing latest re-run there says nothing. A failure at an
  older base head, or of a check you didn't select, says nothing. A head this
  delivery's queue never re-ran a check on, such as one another delivery's
  merge made, gives no warning, and a note says that nothing is known there.
- **A selection that runs a check differently.** Batch members define one
  check alike when it runs alike, by the digest of its argv, cwd,
  prerequisites, timeout and environment; reasons and title don't count, and
  the batch keeps the first member's. `select` warns, and still records the
  selection, when another queued candidate's selection runs the same check id
  differently, since a batch with both stops as `selection_invalid`.
- **Checked.** The runner refuses a binding whose catalogue repeats an id,
  reuses a binding check's id, names a prerequisite outside it, forms a cycle,
  names an unknown profile or exceeds the ceiling, or whose guards or readers
  name an id outside it or a reader with no path or check. It also refuses a
  callers entry with no source or test pattern, a pattern that doesn't compile,
  a `definition` without exactly one group, or a placeholder its member doesn't
  take; write a literal `{word}` as `\{word\}`. `select` refuses such a binding
  with `binding_invalid`.

### Lead inputs and leases

A lead input is a step only the lead may authorise, such as a regeneration
that needs a shared deployment. A lane names the inputs its candidate needs in
its hand-off; the runner runs exactly those, during sync.

- An input that needs a lease runs only when `leases[]` shows the lead holds
  it; otherwise the candidate stops with `lease_required`.
- The lease's `materialize` argv runs in the sync checkout just before the
  input, writing whatever marker or environment the input needs. Its
  `withdraw` argv runs on every exit from the input, before anything is
  committed. When `withdraw` fails, the candidate stops with
  `lease_withdraw_failed` and nothing is pushed.
- No other checkout ever receives lease material.

### A conflicted listed path

A sync merges the base in, and a batch merges each member into the tree it has
built so far. Only `regenerable` paths may conflict; a conflict anywhere else
stops the candidate with `source_conflict`, naming the paths. A conflicted
regenerable path takes the base side and the regenerators refresh it, unless
the binding lists it under `regenerable.listings`. A regenerator such as a
provenance writer refreshes digests but never adds or removes an output, so for
a listed path the runner reads the outputs each of the three versions lists:
the merge base's, the base's and the candidate's.

- The candidate lists what the merge base did: it takes the base side.
- Only the candidate changed the listing, and the base left it as the merge
  base had it: it takes the candidate's whole file, but only when the base's
  version is what the regenerators make of the base's tree from the merge
  base's version, checked as "Shared outputs" checks a candidate's, without
  lead inputs. The regenerators then refresh its digests, so the merged file
  lists the candidate's outputs with the digests of the merged tree. When the
  base changed that file beyond what the regenerators write, it stops with
  `source_conflict` naming the path, rather than drop the base's edit; resolve
  it by hand, keeping the base's change, and hand off again.
- Both sides changed the listing, even to the same outputs: it stops with
  `source_conflict`, saying what each side added or removed. Resolve it by hand,
  keeping both sides' outputs, and hand off again.

A listing that fails, prints anything but a JSON array of strings, or reads a
version without the path stops the candidate with `source_conflict` too, and
nothing is regenerated. Before merging, a lane that is not the only owner of a
listed path it changed is checked the stricter way: its listing must match the
merge base's, whatever the base did.

### Shared outputs

A file every story regenerates, such as a dependency graph built from the
sources, makes lanes queue for its claim. When the binding's own generators
reproduce it, declare it under `regenerable.shared`, and any lane may change it
with no claim:

```json
"regenerable": {
  "paths": ["gen/**"],
  "regenerators": [["python3", "tools/graph.py"]],
  "shared": ["gen/*.json"]
}
```

A candidate's change to a shared output is verified in place of the claim, by
run-delivery's `review-prepare`, `review-reduce`, `handoff` and `lead-accept`,
and by the queue's sync before it merges the base in. In a fresh worktree of
the candidate's exact commit, outside every checkout, the binding's `prepare`
commands run as a queue checkout's do; each shared output the candidate changed
goes back to its merge-base bytes, or is removed where the merge base has none;
and one regeneration pass runs. A lane's commands run the lead inputs that name
no lease, and the queue and `lead-accept` the queue item's, then the
regenerators, then `postSync`. Each changed output must then hold the
candidate's bytes, or be absent where the candidate deleted it. A lane's
commands keep a passing verification by its commit and the base binding's
`regenerable`, `prepare`, `leadInputs` and `postSync`, so the next command at
the same head reuses it, and a change to the base binding runs it again.
`lead-accept` verifies again when the branch has moved off the head the
hand-off verified. The worktree goes on every outcome. After the merge, the
queue regenerates the outputs as it always did.

- An output the generators don't reproduce, a hand-written file `shared`
  matches but no generator writes, and a deleted output the generators write
  again each stop with `shared_output_irreproducible`, naming the path.
- A `prepare` command, lead input, regenerator or `postSync` step that exits
  non-zero, or runs past its timeout, stops with
  `shared_output_generator_failed`, naming its argv, its exit status and the
  end of its error output.

The binding that decides what is shared is always the base's: the queue reads
it from the base head, a lane from the base on the remote, and the lead from
the base branch's head, never a working tree. A candidate that declares an
output shared in its own binding gains nothing by it, and the binding file
stays an owned file. `binding_errors` refuses a `shared` pattern that matches no
regenerable path or any path outside `regenerable.paths`, the binding file, or
a file a regenerator's argv names, and refuses `shared` without regenerators or
beside a lead input that names a lease. A listing stays a shared output as
before, and its membership guard still holds: adding or removing an output a
listing names needs the listing's lone owner, whether or not it is also
declared shared. A binding without `shared` behaves as it did.

### What sync proves

After merging the base in and running the lead inputs, the regenerators and
the post-sync steps (repeated until a pass changes nothing, at most twice),
the runner proves two things before pushing:

- every working-tree change is inside a declared path (`regenerable`, the
  `postSync` paths, or the named lead inputs' paths); otherwise it stops with
  `undeclared_change`;
- with the declared paths removed, the synced tree equals the merge of the
  reviewed head with the base head; otherwise it stops with
  `unreviewed_change`.

So the code that merges is the code the lenses reviewed, plus only what the
binding declares may change.

### Where the queue keeps its synced head

The queue keeps its synced head on its own ref, `refs/merge-queue/<subject>`
on the remote, and the lane's branch stays exactly where the lane pushed it. A
sync pushes the synced head there under a lease on that ref, so a later sync
of a stopped candidate overwrites it only where it last stood. `check` reads
the candidate from that ref, and stops with `candidate_moved` when the lane's
branch has moved off the handed head or the queue ref off the synced head.

The forge merges a branch, and a review gate reads the pipeline at the
branch's head, so `merge` moves the lane's branch to the synced head only as
its last step before `ready`, the review gate and `merge`, under a lease on the
handed head. A batch's landing does the same for each member at its own merge.
After the move the queue reads the candidate again until the candidate step
reports the synced head, within `checkTimeoutSeconds`, so a forge that updates
a change request's head late doesn't refuse the merge; one that never reports
it stops the candidate as `candidate_moved`. When that wait, `ready`, the
review gate or `merge` fails, the queue moves the branch back to the handed
head under a lease on the synced head, dropping only its own synced commit. If
someone pushed to the branch since, the queue leaves it alone, and
`candidate.stopped` names the commit it left there as `leftOnBranch`; every
other stop omits the field. The queue deletes the ref once the story merges.

So a stopped candidate's branch is at its handed head: the lane's fix, or its
authorized merge of the base, pushes as a fast-forward, with no forced push.

### What a queue run reads once

A run is one runner: one command, or one turn of `serve`. It reads once what
can't change within it: that `--repo` is a checkout's top level, each branch
name's validity, and the binding at each base commit, with its refusal. The
record's schemas are read again only when the schema file's inode,
modification time or size changes, and each reader gets its own copy.

It runs the full `workRoot` guard once, at its first load, and again only when
a binding read at a new base names another `workRoot`. Just before each
delete under `workRoot`, of `workRoot/checkouts` at a step's start and of the
leftovers in `workRoot/empty-hooks`, it checks again the two things another
process can change since: no checkout of the repository is under `workRoot`
but its own or a live `lead-suite` run's, and no link stands in place of a
folder it empties. Either is refused as the guard refuses it,
`binding_invalid`, before anything is deleted.

Each `sync`, `check` and `merge` loads once before its step, and the step
takes that load while the record is unchanged: nothing between them but the
step's start, which writes only under `workRoot`. A base that moves meanwhile
is caught where a move during the step is: the next step refuses the stale
base, or the merge does, and the candidate syncs again. A write to the record
between the two makes the step load again. A release loads again rather than
take its start's load, since it pushes nothing that would catch a move. The
base head and the record a step is about to change are still read where they
were, after every wait, child process and write.

### A forge that answers 75, and a base that moves beside a merge

A forge step that exits 75 (`EX_TEMPFAIL`) reached no verdict for a transient
reason, such as a rate limit, a timeout or the forge's 5xx, and says nothing of
the candidate or the base. The queue runs the candidate step, `ready`, the
review gate and `merge` again while they exit 75, after 5 seconds doubling to
at most 60, until `forgeRetrySeconds` have passed. Still 75, the candidate goes
back to `queued` as `forge_unavailable`, the branch moved back as after any
refusal, and `candidate.stopped` with `requeued` says which step and its last
words; nothing is broken, and serve takes it again on a later turn. Before it
tries a `merge` that exited 75 again, the queue reads the base: a base that
already holds the merge, as below, is the candidate merged.

A commit can land on the base from outside the queue between the merge's
fetch of the base and the forge's merge. When the merged head's first parent
descends from the base head the queue checked, and the merged tree is what
`git merge-tree --write-tree` makes of that first parent and the synced head,
the candidate is merged and `candidate.merged` names those commits as `beside`;
the post-merge full run checks the combination at the new head. Any other first
parent, a rewritten base among them, or any other tree is `merged_unverified`,
which stops the queue as before. A known failure moves with such a merge only
from the head it landed on.

A base that moves again under a candidate after `run` has re-synced it puts
the candidate back to `queued` as `base_moved`, journaled the same way, rather
than stopping it.

### A review that carries across a clean sync

The binding's `reviewGate` runs after `ready` and before `merge`, at the synced
head. With `reviewGate.carry` set to `clean-sync`, the queue first asks
whether the handed head merges with the base it lands on conflicting nowhere,
as `git merge-tree --write-tree` sees it, regenerable paths included. When it
does, the gate runs once at the handed head, before the lane's branch moves,
which checks that the review the lead accepted is still current on the forge,
and `review.gate.carried` records the carry from the handed head to the synced
one, with the base. A gate that refuses there stops the candidate as
`review_not_current` with its branch never moved. A sync with any conflicted
path runs the gate at the synced head, as without `carry`. A batch member is
judged the same way, against the base it lands on, so a member clean against
the starting base but not against an earlier member's change is reviewed at
its synced head.

A gate that exits 4 says its wait ended before the review arrived, and the stop
says the review of that head didn't arrive within the seconds the gate ran. A
gate that exits 75 is tried again within `forgeRetrySeconds`, as above. While
the gate runs, `meta.checking.now.steps` holds a step `review at <head>` with
its `startedAt`, and its `finishedAt` once it ends.

### What the record shows about checks

- **Progress.** Each step in `meta.checking.now.steps`, and each check on the
  queue row, carries the check's `title` when it has one. Each step carries its
  `startedAt`, and its `finishedAt` once it ends. A step with history also
  carries `expectedSeconds`, the median of that check's last five passing
  durations. A check with no history has no estimate, never a guess. The
  views show a running step's elapsed time against the expected time, in
  whole seconds, and mark one that has run over: the markdown view as of the
  record's last write, the page as of the moment it draws, on load and at
  each update it receives, by its own clock.
- **The Node a check ran.** Each check the runner runs records `node` on its
  result and its queue row: the version of the first `node` on the `PATH` it
  ran with, after the binding's `environment` and its profile's, as
  `node --version` prints it without the `v`, or `null` when that `PATH` held
  none. When the generation's runtime declares a `nodeMinimum` and `node` is
  below it, the entry also carries `nodeBelowMinimum: true`; otherwise,
  including a `null` `node`, it has no such member. The mark explains a
  failure and never causes one: the check's state is what the check returned.
  A skipped or reused check records neither, and a record written before the
  runner recorded them still validates. The views show the Node in the check's
  detail, with the mark beside it.
- **History.** `meta.checkHistory` keeps each check's last five passing
  durations and how often a declared flake made it retry, and the last five
  whole check runs. Only the runner writes it.
- **Step output.** Every step the runner runs for a candidate keeps its whole
  output when it refuses: `prepare`, the candidate command, a regenerable
  listing, each regenerator, lead input, lease materialize and withdraw, each
  `postSync` step, the push, `ready`, the review gate and `merge`. The output is
  written to a log of its own under `logs/` in the state directory, and the stop
  names that log. Except for the review gate's, whose stop says only how it
  failed, the stop also carries the last 400 characters of the step's stderr
  (200 for a listing), or says that it timed out or printed nothing. A provider that
  fails is not a stop; its record's `detail` carries the same scrubbed tail.
  The scrub has a limit. Before the tail is cut it removes the values, four
  characters or longer, of the environment variables the runner gives its steps,
  the binding's `environment` included, whose names look secret (a token, a
  secret, a password, an API or private key, or an auth value), the token shapes it knows, an
  authorization header to the end of its line, and the value after `bearer`,
  `token`, `password`, `passwd`, `secret` or `api key`. It removes nothing else:
  a secret outside the environment that matches none of these reaches the stop,
  the record and the journal. The log is never scrubbed, so keep `logs/` as
  private as the secrets themselves.
- **Failure detail.** A failed or timed-out check's whole output is kept under
  `logs/` in the state directory, each run in a file of its own; prune old
  logs with the rest of the record. The binding's `checkOutput.failurePattern`
  is matched against each line of the output and of the error output on its
  own; a match with no `id`, or an empty one, names nothing, and an id found
  twice keeps its first message. The result names every failing test with its
  message, and the log. The queue row names the same tests and log, and so
  does the `check_failed` stop, a batch culprit's included, up to ten tests
  and then how many more; the journal entry and the views carry the same.
- **A check's report.** A check in any list, a provider's answer or a lead's
  selection may declare `report: {path, format, rerun?}`: where its runner
  writes what failed. `format` is `"junit"`, JUnit XML as pytest, Jest, Vitest,
  Bun and most runners write it, or `"check-failures/1"`, the record's `found`
  shape written directly as JSON with `"version": "check-failures/1"`.
  `path` is relative to the check's `cwd`, must stay in the checkout, and
  belongs to that check alone: the runner refuses two checks whose reports
  resolve to one file, in a binding, a provider's answer or a lead's selection
  with `alwaysRun`. The file must be ignored by git, or a passing run that
  leaves it stops as `dirty_checkout`. `rerun`, for a `junit` report only, is
  an argv template filled per failure from `{id}`, `{file}`, `{name}` and
  `{classname}` into the command the views offer to copy; without it a JUnit
  failure is offered by its id alone. The runner removes the file before every
  run of the check, its retry and its base re-run among them, so no run reads
  a file another left, and reads it only after a failed or timed-out run, then
  removes it. It opens it without trusting it: a path whose real folder leaves
  the checkout, a link at the path, anything but a regular file, or more than
  4 MiB reads as `unread`, and so does a file that is not its format or
  declares an XML document type. What it reads is `found`: at most 10
  `failures`, each with an `id` and, when the report gives them, a `title`,
  `where` (`file` and `line`), a one-line `message`, the failed sub-cases as
  `cases` (at most 10, with `moreCases`) and `rerun`; `more` past the list;
  `totals` (`ran`, `failed`, `skipped`); or `unread`, one sentence saying why
  the report gave nothing. A JUnit test case's name is its title when it holds
  a space; otherwise the reader splits the identifier's last part into words,
  once, so no view holds a rule about any language's test naming. A test's
  parameters, pytest's `test_x[1-2]`, are its cases. The queue row's check,
  the result's check and `check.failed` carry `found` beside their other facts.
  A report never passes or fails a check. With a report read, the run's failing
  tests, the row's `failures` and what a flake is matched against are the
  report's ids, and `check.failed` leaves `failing` empty, since `found` says
  them; with a report `unread`, they are the failure pattern's, as without one.
  Declaring a report changes those ids, so check the binding's `flakes`
  patterns against the report's ids when you add one. `report` is not part of
  a check's definition digest: adding one leaves reuse evidence standing.
- **Hearing of a failure.** The runner journals `check.failed` as soon as a check
  fails or times out, naming the same tests and log, once for each candidate
  being checked. A declared flake journals it only if its retry fails too, and a
  batch's culprit search adds none to its whole run's. The entry wakes a running
  `wait`, and is not the outcome: the turn goes on, holding the merge slot, to
  tell the candidate's failure from the base's own, and `candidate.stopped`, with
  `base.broken` when it is the base's, follows. The lead can read the log and warn
  the lane meanwhile, but stops, re-queues and repairs nothing on this entry.
- **Re-running on the base.** That comparison runs the whole check, not just its
  failing tests. A binding's `argv` is opaque to the runner, which has no general
  way to name a test to it, and `failurePattern` may name steps rather than tests.
  A narrower run would also change the answer: a test the candidate adds doesn't
  exist on the base, so it could fail there for that reason alone and read as a
  broken base, and a test that fails only beside others could pass there alone.
  The re-run's output is kept under `logs/` beside the candidate's, and the
  queue row's check carries it as `baseRerun`, with the failing tests the
  binding's failure pattern finds in it. Each re-run that reaches a verdict
  also joins `meta.baseReruns`, newest last and at most 100: the check's id,
  the base head the re-run checked out, `passed` or `failed`, and the
  candidate it ran for. Those outlive the row's checks, which a re-queue
  clears, and `select` reads them (see "The check catalogue"). A declared flake failing there is
  retried once, as on the candidate, before it can read as a broken base. A
  `base_broken` stop and its `base.broken` entry name the check, its failing
  tests and the re-run's log, in the words `check.failed` uses for the
  candidate's run, and `base.rerun.finished` links each re-run's log.
- **A failure the base has beside the candidate's.** A base run that fails only
  tests the candidate didn't fail, both runs' failures named completely (as
  "Known failures on the main line" says), records `unrelated` in
  `base.rerun.finished`'s results. Those failures are the base's own: they break
  nothing, the verdict is `candidate_failed`, the candidate stops as
  `check_failed`, and the base's failing tests stay on the row's `baseRerun` for
  the lead to read. A base broken in those tests fails them for the next
  candidate too, where the two lists share one, and in the post-merge full run.
  A base run that fails a test the candidate failed, or whose failures either
  side can't name completely, is judged as before.
- **Exit 75 means no verdict.** A command that exits 75 (`EX_TEMPFAIL`) reached
  no verdict, for a transient reason, such as waiting for a shared slot or a
  forge that didn't answer. It is never a failure of the tree. That holds for a
  check the queue re-runs on the base, for the post-merge `fullHealth` run
  (journaled `base.unverified`), and for a forge step: `candidate`, `ready`,
  `reviewGate` and `merge`. A runner or forge command
  that reports a transient failure another way is judged as any other failure.
- **A check the base doesn't have.** A lead's selection carries whole checks, so
  it can run one only the candidate's binding catalogues. Under a lead's
  selection, a failed check whose id the base's binding has nowhere, in its
  catalogue, `alwaysRun` or `fallback`, is not run on the base: the re-run lists
  it as `not_on_base`, and makes no base checkout when nothing else is left to
  run. With no check judged there (a pass, a failure or a known failure), the
  verdict is `not_on_base`, the candidate stops as `check_failed`, no `base.broken` is journaled and the queue stays
  free. Only a base binding that keeps a catalogue says which lead checks it
  has, so without one, or under a provider, every failed check is re-run as
  before. A re-run that runs no test although the base has the check is judged
  as any other.
- **A stopped base re-run.** A re-run whose check was stopped is no verdict on
  the base: one that died by a signal, one that exited 129 up to 128 plus the
  platform's highest signal number (130 or 143 from a runner that was
  interrupted or terminated), or one that ended because the runner itself was
  interrupted. A check that exits in that range with no signal sent cannot be
  told from a stopped one and reads as stopped. A re-run that timed out, which
  may be the machine's load as much as the base, or exited 75, deferred, is
  no verdict either, and is handled the same way; a base that hangs is still
  found by the post-merge full run. An exit of 128, or one above the range, is
  a failure, as before. A stopped re-run journals
  `base.rerun.stopped` in place of `base.rerun.finished`, naming both heads
  in its facts, the base's in `base` and the candidate's in `head`, joins no
  `meta.baseReruns`, journals no `base.broken`, and leaves the queue free: the
  candidate goes back to `queued` and is checked again without the lead, once
  for each pair of candidate head and base head, and the lead's wait does not
  wake for it. A second stopped re-run at the same pair stops the candidate as
  `base_rerun_stopped`, journaled as `candidate.stopped`.
  A re-run that a new hand-off or the lead's broken base ended is not one of
  these: it journals `base.rerun.stopped` naming the `check.superseded` entry,
  and the old head is never queued again (see "Ending a failed run early").
- **Ending a failed run early.** Once a check of a lone candidate's run has
  failed (`check.failed`), the run won't merge, and what is left of it, the rest
  of its checks and any base re-run, only diagnoses. A lane may then hand off a
  new head while the row is still `checking`. The state tool takes it as
  pending, beside the row, which stays at the checked head until the lead
  accepts it, and `carry-review`, `select` and `lead-accept` read the hand-off's
  own head. Rejecting it only drops the wait: the row stays as the queue checks
  it, and the run goes on to its verdict.
  Before any check of the run has failed, and for a batch's member, a new head
  is refused with `handoff_invalid`, as before. Accepting it moves the row to
  the new head as `queued` and journals `check.superseded` in one write: the
  base, the old head, the acceptance's entry as `by`, and the phase, `checks` or
  `base-rerun`. The queue reads the journal every 2 seconds while the run is
  checking. On that entry it stops every check process group it started, by the
  pid it recorded, and journals no `check.failed`, `check.finished` or verdict;
  it starts no base re-run, and in the `base-rerun` phase it journals
  `base.rerun.stopped` naming the entry. The checks the run was still running or
  had yet to start read `superseded` on the row, and the result's stop is
  `superseded`. A verdict reached after that write is dropped: the verdict, its
  `base.rerun.finished` and its stop go through one write that re-reads the row,
  and write nothing once the row has left the checked head or a
  `check.superseded` names it. With no new hand-off, the run completes and
  reports every failure, as before. The line map's checking panel says, while a
  lone candidate's re-run runs, which check failed, that the re-run decides
  whether the base or the candidate broke it, when it should end by that check's
  last recorded time, and both ways to end it sooner.
- **Queue estimates.** The state tool's `show` adds a position and an expected
  start for each candidate waiting at `queued`. The start counts what remains
  of the run in progress once (a batch is one run), then one median run for
  each candidate ahead. Without run history the start is unknown. Both are
  estimates, never promises. The markdown view shows them as of the
  record's last write; the page works them out again from the record's
  history by its own clock, and draws itself again each half minute, so a
  quiet record never shows a start that has already passed.

### Known flakes

A known flake is a named test that a declaration with `tests` names, the
binding's `flakes` or `lead-flake --test`, in a module the change doesn't touch:
neither the module's file nor a path `selection.readers` maps to the catalogue
check whose id prefixes the test's. A declaration without `tests` names a whole
check and excuses nothing. A failed run whose failures are all known flakes goes
on with no rerun: the merge queue lets the candidate through, `lead-suite`
records `flaky` and exits 0, and the supervisor's full run journals
`base.flaky`. Any other failure holds. One judgement, `known_flakes` in the
skill's `check_failures.py`, decides it for all three. It reads a failure's
check as the one the run names, else as the catalogue id that is a dotted
prefix of the failure's id; a failure no catalogue check owns holds. It finds a
test's module as the longest dotted prefix of its id that is a Python file in the
tree the run checked; a failure whose module isn't there holds, since what it
reads is unknown. Only a complete list is judged, as "Known failures on the main
line" says: a run that timed out, a report that is `unread` or lists fewer
failures than it counts, and a failed run that names no test all hold.

Each caller compares its own change. The queue: the candidate's changes against
the base head, with the binding's declarations and `liveFlakes` at that head.
`lead-suite`: the commit against its merge base with the integration target,
else with the delivery's base branch, so every commit the delivery carries is
compared, with the binding's declarations and `liveFlakes` as the record holds
them. The full run: the base head against the last head whose run passed or was
flaky, else the base head the delivery started on, so a merge that touched a
flaky test keeps it held until a run passes.

The queue excuses first and retries second. A failed check whose failures are
all known flakes passes the candidate with no retry: its row keeps `state:
failed` and gains `flake`, the declarations' references, and the runner
journals `check.excused` with `flake` in place of `repair`. On the base re-run,
failures that are all known flakes read as the base passing, as a known failure
does there. A release tag is the repository's own rule: no delivery's
declaration applies there.

### Flakes and retries

A failed check that is no known flake is retried once, and only once, when
every failure it shows is a declared flake: the binding's `flakes` names the check without `tests`,
or every failing id matches one of its `tests` patterns in full. The runner
journals `check.retried` with the failing ids and the flake's reference
before it retries, and counts the retry in the check's history. A retry that
fails again stops the candidate as usual, and its result keeps both failures.
Never retried: a mix of a flake and anything else; a timeout; and, for a flake
declared with `tests`, a failure whose ids the pattern cannot read, since the
patterns can only vouch for failures they can name. A declaration without
`tests` covers the whole check, whatever its output says. The same rule holds
on the base re-run: a flake failing there is retried once there, journaled as
`check.retried` and counted, before the queue stops with `base_broken`.

A check may say how to run only some of its tests: `namedTests`, an argv run
in place of `argv`, with the same `cwd`, environment and timeout, whose one
`{ids}` element becomes the failing test ids, each an element of its own,
after the other placeholders are filled. It needs a `report`, and the runner
refuses one without it, naming the check, or without exactly one `{ids}`. A
declared flake's retry on the candidate then runs only the failing tests, when
the first run's report was read and named every failure: no `more`, and a
`totals.failed`, when given, equal to the failures listed. `check.retried`
names them in `only`, and the result's `retried` does too. The narrowed run's
report is read whatever its exit, and the retry passes only when the run exits
0 and its report lists no failure and counts at least as many tests run as ids
retried. A narrowed run with no readable report, or one that ran fewer, fails
the check as a failed retry does, and `check.failed` names the ids it didn't
show in `unshown`. Otherwise the retry runs the whole check. The base re-run,
and a flake's retry on the base, always run `argv`, so a test a candidate adds
to an existing module is never asked of a base that lacks it. `namedTests` is
not part of how the check runs, so it changes no reuse evidence.

### Known failures on the main line

A check the base itself fails, deterministically, is no flake: a retry fails
again. When a candidate's diff doesn't touch that failure, the lead declares it
known at the base head with `lead-known-failure --check ID --test REGEX...
--repair REF --why TEXT`, from the lead checkout. At least one `--test` is
required: a whole check is never excused. The declaration goes in the record's
`knownFailures` with the repair and the reason, replacing one for the same
check at that head, and the lead's choice is journaled as `decision.recorded`.
`lead-flake` keeps its meaning: a failure that passes on its retry.

A failed run of that check whose every failing id matches one of the declared
patterns in full is excused. Its row keeps `state: failed` and gains `known`,
naming the repair, and the runner journals `check.excused` with the check, the
failing ids and the repair, the declaring decision as its cause. An excused
check is not retried, journals no `check.failed` and wakes no wait. It satisfies
the checks that need it and doesn't end a guard's run, so the candidate merges
when nothing else failed, and a stopped run never keeps it as passed. Never
excused: a run that timed out; a run whose failures the queue can't name; a mix
of known failures and anything else, a declared flake included. Failures are
named only by a complete list: from a declared report, one that was read, lists
at least one failure, has no `more`, and a `totals.failed`, when given, equal to
the failures listed; with no report read, the failure pattern's ids, of which a
run that names none has none. A report that is `unread`, or that lists no
failure, names nothing, whatever the pattern reads. The ids matched are the
report's when it was read, so a declaration names those.

The base re-run honours the same declaration. When a candidate fails a declared
test and a new one, the check is re-run on the base, and a base run whose every
failure is declared records `known` in `base.rerun.finished`'s results and
journals `check.excused` with `onBase`. It reads as the base passing: the
candidate stops as `check_failed` and the queue stays free. A failure on the
base beyond the declared ones still stops the queue as `base_broken`.

A declaration stands at one base head. On the queue's own landing, in the write
that moves `/meta/baseHead`, each declaration at the base head moves to the
merged head, unless the landed candidate ran its check and passed it, which is
the repair arriving: then it lapses. A landing that excused the check, or didn't
run it, carries the declaration on. Any base move the queue didn't make leaves
every declaration at a head the base has left, read by nothing, so declare it
again at the new head if it still holds.

### Diff-scoped checks

A check that runs only over what a diff selects, such as a linter of the files
a change touches, covers nothing on the base, whose diff against itself is
empty, so a plain base re-run always passes and blames every failure on the
candidate. Such a check declares `"scope": "diff"` in the binding and takes its
scope through a whole `{scopeFile}` element: the path of a file outside the
checkout that lists the paths to check, sorted and each ended by NUL, as
`git diff -z --name-only` prints them. A file, not arguments, since a scope can
outgrow an argv. A diff check may also declare `timeoutPerPath`, a positive number of
seconds its limit grows by for each path its scope file holds: its limit is
its `timeoutSeconds`, else `checkTimeoutSeconds`, plus that allowance times the
paths, never above `checkTimeoutCeiling`, rounded up to a whole second. The
base re-run counts the base's scope, so its limit can differ from the
candidate's. A check that selects its own tests from one widely read file still
needs a larger `timeoutSeconds`: a scoped path is the only unit counted before
a run. On the candidate's run the scope is the paths the candidate
changes against the base head, old and new, that its synced tree has; on the
base re-run, the same paths the base has. `run-checks` writes its own scope,
from what the head changes since it forked from `--base`. A check without
`scope`, or with `"fixed"`, runs as before. The runner refuses `{scopeFile}`,
`preExisting` or `timeoutPerPath` on a check that isn't diff-scoped. A diff check without
`{scopeFile}` can't take a scope: it runs and is re-run as a fixed check, and
`doctor` names it.

When a diff check fails, its base re-run runs over the candidate's scope, and
the queue compares the two runs' failures by id, only from complete lists, as
"Known failures on the main line" says. Every candidate failure the base fails
too is pre-existing; any other is new. A check whose two lists share a failure
records `pre_existing` in `base.rerun.finished`'s results, with `new` and
`preExisting`, the counts, and its queue row gains `preExisting`: the
pre-existing count and the first ten ids. Two complete lists that share none
record `failed`. When every failed check has pre-existing failures and none
new, the verdict is `pre_existing`; under the default
`"preExisting": "proceed"`, with no check skipped for want of one, the
candidate then goes on: its check stays `failed`, and nothing stops. With `"preExisting": "strict"`, or any new failure, it stops as
`check_failed`, and the stop says "N new, M already failing on the main line",
naming the new failures first. Two lists that can't both be named completely
share nothing, so the candidate stops as before. A diff check never breaks the
base: by its own measure the base's diff covers nothing, so a base run that
fails it journals no `base.broken`. Its result depends on the base, so no
recorded run of it is reused or carried across a base move, and its `scope` and
`preExisting` are part of its definition, as is its `timeoutPerPath`.

### A check stopped at its limit

A check that runs past its limit is stopped, not lost. The runner sends its
process group `SIGTERM`, then reads its output for up to five seconds without
reaping it, until it has exited and its output has ended, and then sends the
whole group `SIGKILL`, whatever it did, so a child that ignored `SIGTERM` never
outlives a leader that obeyed it. A runner that writes its report as it stops,
in that grace, has it read. The run is `timed_out`, its time runs to the end of
the grace, and its output and what its report found are kept as for a failure.
The queue row's check carries `limitSeconds` from the moment it starts, and a
base re-run's `baseRerun` the limit it ran under; `check.failed` adds
`limitSeconds` and `seconds`, and reads "ran out of time at its N limit".
Before a check starts, when the slowest passed run the machine ledger holds for
it reaches 90% of its limit, its row carries `slowestSeconds`, and the line map
says the slowest run against the limit. A timed-out run's list of failures is
never complete, so it is never matched to a flake or a known failure.

In a batch, a first culprit whose failures were all pre-existing lands alone,
from its own prefix run, and the rest go back to queued for the next round. A
later culprit stops as before; its lone re-queue gets the full judgement.

### Reused checks

A check the lane already ran need not run again. A lane runs it with
`run-checks`, as the queue runs it, and hands the record off with
`--evidence`. After syncing, the runner reuses the run, and does not run the
check, when the record applies: `merge_queue.py`'s `applies` answers with
nothing, or with every reason it doesn't, and the result's notes give those
reasons, naming variables, tools and paths, never a value. A record applies
when:

- its result is `passed`, and it ran by the runner (`where: runner`), not in
  the lane's own checkout;
- its definition digest (the check's argv before placeholders are filled in,
  cwd, prerequisites, timeout, its profile's and the binding's environment,
  and the binding's `prepare` steps and `hooks`, as the binding in that
  head's own tree has them) is the check's under the base's binding now;
- its environment and host facts equal those the queue's own run of the check
  would have; a record without them doesn't apply;
- the runner's own repository has its head, with the record's tree;
- the paths that differ between the record's tree and the one checked are
  none, all match `selection.unread`, or none is in the check's known read
  set. The binding file always counts as read. For a sealed run, none matches
  its list, as "Sealed runs" says.

Every check whose definition the tree determines is reusable: one whose argv,
profile or `prepare` steps use a placeholder other than `{treeSha}` is not,
and the note names the placeholder. `reuse.exclude` keeps a check running
with its reason. The candidate's own hand-off is the only one read, and no
check is reused that another selected check names as a prerequisite, so
nothing runs without its output. A lead's grant (see "Reuse grant") counts a
path the candidate doesn't change as unread, and the reuse names its
decision. The record shows a reused check as `reused`, with the head of the
lane's run, in the result (`reusedFrom`, with that head's tree), the queue
row, the checking panel, the journal (`check.reused`) and both views. A
reused check adds nothing to the check history, and a run that reused one is
not counted as a whole run, so it does not shorten the queue estimates. The
merge is pinned to the synced head as always. In a batch, a member's record
counts only when the batch's combined tree is that member's checked tree.

### Sealed runs

A check may list the files it needs in its catalogue entry's `files`, patterns
in the binding's own form. In a delivery with an integration step
(`meta.integration`) the queue then runs it sealed: in a new Git repository with
one commit, which holds only the files the list matches at the checked commit,
modes and links included. The `prepare` steps run there first, so their inputs
have to be listed too. The repository shares no objects with yours, so Git can't
show the check any other file, and it sits in the system's temporary folder, so a
search of its parent folders finds none. Each listed check gets its own, removed
when the check ends; the next sealed run on the machine clears one whose owner
died. Other checks in the same run use the whole checkout. A pass therefore
proves the list was enough, and stands until a listed file changes.

```json
{"id": "cart", "argv": ["npm", "test", "--", "cart"], "cwd": ".", "reasons": ["cart"], "prerequisites": [],
 "files": ["package.json", "package-lock.json", "cart/**", "shared/money.ts"]}
```

- **What it reuses.** A sealed pass is reused from a lane's record, and carried
  over a base move, unless a path that differs matches the list; an added, a
  changed or a removed path counts, and a rename counts as both. Neither
  `selection.unread`, a `readers` entry nor a lead's grant excuses a path the
  list matches. The binding file is an ordinary path here: a change to it runs
  the check again when the list matches it, or when it changes this check's
  definition or facts. The definition holds the list and the `prepare` steps.
- **What stands for what.** The record, the queue row, the `stoppedRun` row and
  the result say `sealed: true`, whether the pass ran, was reused or was
  carried, and a sealed row keeps the `definition` its run had. A carried
  check has no entry in the result; its row says it. A pass in a whole
  checkout never stands for a sealed run, nor a sealed pass for a whole one.
- **A list that falls short fails the check.** Nothing runs it again whole. The
  stop and the log say it ran with only its listed files, and name each path in
  its output that the commit holds and the list leaves out, and each file the
  candidate adds or changes that a `readers` entry of the check names and the
  list leaves out. Extend the list in the base's binding, with the file's exact
  path when the file is new, and hand the candidate off again. A pattern may
  match nothing yet, so the list can name a file before the candidate that adds
  it lands. The queue takes a listed check from the base's catalogue each time,
  whatever a recorded selection holds. A check whose program is a file the list
  leaves out fails the same way; one whose program the commit doesn't hold and
  the machine lacks fails as it would in a whole checkout, and says nothing of
  the base.
- **What it can't show.** A check that polices a folder passes on the files its
  list names there, and never sees the rest. So give each check with a sealed
  pass a run in a whole checkout at the integration head before the default
  branch: a run of the check there, or a full suite that `inFullHealth: true`
  says includes it. run-delivery's `lead-integrate requested` refuses the
  change request until each has one, naming those that don't, and
  `check <delivery> --proposed` lists them. A path outside the repository, named outright, is as
  visible as it is to any check.
- **Without an integration step** every listed check runs whole, as if it had no
  list, and its pass is neither reused nor carried by the list.
- **Refused.** A listed check has no `prerequisites`, no `diff` scope and no
  `{treeSha}` or `{scopeFile}`, in its argv, its `namedTests`, its profile or a
  `prepare` step, and is no other check's prerequisite. `files` and
  `inFullHealth` belong to a catalogue entry only. A list that matches nothing at
  the commit, or matches a submodule, stops the run with `selection_invalid`, a
  temporary folder inside a checkout with `binding_invalid`, and a check that
  changes a tracked file in its repository with `dirty_checkout`.

A release older than this one refuses a binding that uses either key. List only a
slow check: a list has to be kept current, and a check that reads most of a
folder is better served by the whole folder than by its files one by one.

### What a batch proves

`batch` builds one tree from the base tip, adding each member in queue order
with the same steps a sync runs: it merges the member in, resolves a conflict
confined to `regenerable` paths as "A conflicted listed path" says, with the
tree built so far as the base, and regenerates, runs the
member's lead inputs and the post-sync steps, and proves the same two things
a sync proves, against the tree built so far. A member that stops on any of
these drops out of the batch with that code; the rest continue. The runner
records the commit and tree after each member, and journals `check.started`
for every member.

- **One check run.** The selection and the checks run once, on the tree after
  the last member. Every member's queue row shows the batch's live check
  states, and the checking panel's title names the batch and its members.
- **Tree-verified landing.** Each member lands in order. Before it lands, the
  base's tree must equal the tree recorded before that member; otherwise the
  batch stops with `batch_tree_mismatch` and the members left go back to
  `queued`. The runner then commits the member's recorded tree, with the
  member's head and the base as parents, pushes it to the member's queue
  ref, moves the member's branch to it, and merges it through `ready` and
  `merge`, which must land exactly that
  tree on that base. Every tree that lands is one the batch built, even when
  a post-sync step's output depends on commit ids, and the tree after the
  last member is the one the batch checked. The trees in between were
  checked only as part of the whole: when a landing stops after another
  member landed, the base holds such a tree, so the stop also stops the queue
  and its result says up to which member. Run the full health check before
  anything else merges.
- **Placeholders.** Each member resolves from a checkout of the base, with
  the base head as `{baseHead}`, as a sync does. Its post-sync steps and lead
  inputs see the tree built so far as `{baseHead}`. `prepare` runs once in the
  batch's checkout of the base, with the base branch and head as `{branch}`
  and `{head}`. The batch's checks see the last member's branch as
  `{branch}`, and the batch's commit as `{head}` and `{expectedHead}`.
- **A failing batch** merges nothing at first. The runner checks prefixes of
  the batch, by bisection or in order as `batch.culpritSearch` says, until it
  finds the first member whose arrival makes the checks fail, and stops it
  with `check_failed`, naming it the culprit; when that member is the first,
  the base-broken rule applies to it. The members before it were checked
  together as a passing prefix, so they land; the members after it go back to
  `queued` and form the next batch. A flaky check can name the last member as
  the culprit; re-queue it.

### Checking a binding

- Every argv is an array of strings, and placeholders stand alone.
- `merge` uses `{expectedHead}`.
- `candidate` uses `{candidate}`, so each subject resolves to its own branch and head.
- Run the `candidate` command once by hand, with a branch that exists, and see it print the JSON
  answer. run-delivery's `doctor` checks that its program and any script it names exist, and `serve`
  holds itself, taking nothing, while they don't.
- Every check's `environmentProfile` names a profile in `profiles`.
- Every check timeout is at or below `checkTimeoutCeiling`.
- Every `leadInputs` lease names a lease in `leases`.
- `base` names the same remote and branch the lead passes to the runner.
- `state.directory` is the directory the lead passes to the state tool.

## Publishing step

The delivery's views are rendered from its state, and a publisher puts the
state where a live view reads it. Most repositories declare publishers in the
binding's `state.publishers`, and the render wrapper, `render_state.py`, runs
them after every state write, recording any failure without stopping. Each
renderer and publisher receives the record with the delivery's story beside it,
as `story`, the narrator's telling of the journal and the plan. A publisher that
wrote the bare record before now writes that one member more.

Some hosts store a live document only through their own tool, not through a
command the binding can name. Then publishing is a lead step:

1. After each runner result (a sync, a check, a merge, a release or a stop),
   and after each lead write to the state, read the validated document with
   the state tool's `show` subcommand.
2. Write exactly that document, unchanged, to the host's store with the
   host's own tool. Do not edit or summarise it: a view must be able to show
   the same state the files hold.
3. When the store refuses or fails, record it in the lead's notes and carry
   on. A view is never a reason to stop a delivery. Publish again after the
   next result.

A live page built by the `static-page` renderer reads the store through a
small adapter object the host provides, and shows the store's document only
when its `schemaVersion` matches the page's own. Publish only documents the
state tool produced, so the versions always agree.


## Updating an integration base

Use `run-delivery lead-sync --merge` from the lead checkout when an ongoing integration base needs the
newer default branch. The delivery declares `integrationTarget`, and `baseMove.provenanceWriter` names
its repository's writer argv. Supply verified archive and metadata files matching the default branch's
applied receipt. The target archive must support the base-move writer transition and read the current record.

The command parks the supervisor and takes the queue lock. It merges the default branch, applies its
verified generation through the supported product lifecycle, and regenerates provenance. Digest-only
lock conflicts select a side with the correct output listing. If both sides changed that listing differently,
merge the listing deliberately. Substantive conflicts name their paths. Resolve and stage them, keep the
merge open, then run `lead-sync --merge --resume`.

The pending move records the original base, default commit, prepared tree and published head. Publication
uses a normal fast-forward push. The applied writer and record base head reconcile together, and `base.moved`
records the result once. A retry recognizes an already published head and finishes reconciliation without
another commit. The supervisor refuses processing while the pending move remains. Recorded identities
are retained.

Before publishing, every merged queue item must be on the prepared base. The queue records the commit each
story landed as, `landedSha`, whichever strategy the forge merged with, and that commit must be reachable.
A squash lands a story as a new commit, so its synced head is never reachable; its `landedSha` is. An item
without `landedSha`, from a record written before the queue recorded it or a merge the reconcile pass
recovered, is placed when its head is reachable, as a merge commit leaves it, or when the forge's `get`
shows its change request merged into the delivery base at exactly its `syncedHead` (its `head` when it has
none), or into the branch a `base.switched` entry says the delivery left. Anything else refuses, naming the item,
and publishes nothing.

A delivery set up on the default branch moves onto its own integration base with `run-delivery lead-sync
--to-integration BRANCH --reason TEXT`, keeping its key, record, landed stories and review evidence. It refuses,
writing nothing, a delivery already on an integration base, a branch the binding doesn't serve, the default branch, a
branch that exists, a candidate the queue is checking or merging, and a pending move. It creates BRANCH at the default
branch's published tip and commits there the delivery file with `baseBranch` and `integrationTarget` and the binding
with `base.ref` set to BRANCH, as an integration setup writes them, then publishes it. The record reconciles once:
`meta.baseHead`, `meta.integration` and one `base.switched` entry; the plan log gets a `changed` entry with the
reason. Each open story then follows: its change request is retargeted, its lane checkout records the new base, and its aligned
review carries, since the new base is its own base plus one commit no lane owns. Landed stories stay on the default
branch until a later `lead-sync --merge`, and the close-out integrates BRANCH as for a delivery set up on one. A
switch interrupted at any step resumes with `lead-sync --to-integration BRANCH --resume`; one that published nothing
is dropped with `lead-sync --abandon`, which puts the lead checkout back.

A move that published nothing can be dropped with `lead-sync --abandon` from the same checkout. It takes the
same locks, removes the pending move and lists what the move left in the checkout (an open merge, an
applied generation, a prepared commit, files the apply wrote), each with the git step that undoes it. It
changes neither the record nor the remote, journals nothing, and leaves the supervisor parked with its
resume command. Once the move has published, it refuses and names `lead-sync --merge --resume`. When the
remote base moved to a commit that is neither the move's old head nor its prepared head, a resume refuses too,
so the abandon refuses and names the pending move's file to inspect.

Lanes start newly assigned stories from the moved remote base. Existing branches follow the lead's
base-merge authorization and review rules. Review and gate the integration candidate on its current head.

Wait for the target to settle before an integration review round or a full-suite run. While other
deliveries are merging into the target, each of their merges moves it again and voids a round or run
started before it. `doctor --delivery`, `lead-integrate` and the supervisor's status line name each
delivery registered on the integration target, with what its queue is checking and has queued. Once a
target peer has merged and every target peer's queue has been empty for the window, 600 seconds unless
`lead-wait --target-quiet SECONDS` sets the record's own, the supervisor journals `target.settled`,
which wakes the lead's wait. Merge the target in then, and start the round or the run. On a shared
record only the seat holding `delivery` sets the window. Passing `delivery` on carries the window and
each target peer's last settled merge, so the new holder settles nothing twice, and it waits a full
window from the handover before its first settle.

When a flake affects both the integration base and the default branch, land the shared fix on the default
branch too. Record a `decision.recorded` entry on the delivery naming the fix, the upstream change request
and its pending-upstream status. A temporary `lead-flake` declaration still names the exact current base,
check and failing test. A failure the base has every time is no flake: declare it with `lead-known-failure`. Record the upstream landing when it occurs, and bring it in through the base move.
