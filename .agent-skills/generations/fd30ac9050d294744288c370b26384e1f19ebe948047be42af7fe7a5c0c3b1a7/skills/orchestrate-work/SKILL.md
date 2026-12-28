---
name: orchestrate-work
description: Deliver a decomposed epic with one lead session coordinating lane sessions, a lead-owned merge queue, and a delivery state document that any view can render.
---

# Orchestrate Work

The merge queue holds the same lock as lead publication. A temporary flake declared in the record applies to its
base commit and check id. The runner reads it at the retry decision, with precedence given to the binding. A known
failure declared in the record, a check the base itself fails on named tests, applies to its base commit and check
id too, and the queue's own landing carries it to the merged head until a landing runs the check and passes it.

A record initialized by run-delivery can hold lead-owned lane claims. The planned row holds the current story
lane. A handed candidate keeps the lane that supplied its evidence, and its optional assigned lane tells the
lead where to return the work. The queue continues to check the handed candidate.
Lanes can hold disjoint line claims in committed text files. The queue maps each handing lane's spans to the
base of its merged tree and refuses changes outside those spans before publishing.


Deliver a decomposed epic: one lead session plans and assigns tickets to lane
sessions, owns every merge, shared resource and release, and keeps the
delivery's state current. Each lane delivers one ticket at a time through the
existing delivery workflow. The lead owns merges into the delivery base.

Use this workflow when the requested outcome is an epic: several tickets that
share a plan, a base branch and a finish line, delivered in parallel. For one
bounded change, use `$execute-work` instead.

Apply the kernel’s private model observation even without a run. At standalone
entry use `start` for the existing session (stage `delivery`, role `lead`), then
`receipt` on return. Reuse an enclosing assignment across stage changes.
For any already planned exploration, the invoker records `start` before each
explorer launch or resume and `receipt` on return. For inherited dispatch follow this rule.
Preserve inherited arguments and continue unchanged if either write fails.

Before a fresh read-only explorer launch apply the installed kernel's
`$compound-delivery-kernel/references/model-policy.md`.
With selection enabled use the pinned explorer decision and qualify the
final host response before using the work, even if either observation fails.
Record an optional skip and hand off required work without an eligible pair.

With registered policy follow the kernel's model-policy guide and run
`model_policy.py assignment WORK DIGEST` before starting or resuming work.
Check lead and integration duties. As lead, run the executor check
before the first launch even for a waiting lane. Use `--lane-launch` at
that boundary and supply `"waiting":true` with empty tasks only if unassigned.
Include all preassigned stories with the highest floor and union of tools.
Recheck the confirmed binding before every later assignment or return,
including work released after a dependency clears. Keep the same lane session
and use each story's own lane-start checkout, branch, claims, leases and
evidence. When model controls conflict with required isolation, isolation wins.
Report the limitation. Pause affected selected work before sending it and
offer the operator native restart or reassignment under existing ownership.

## Dependencies

- `$plan-work` produces the plan and its contract decisions before any lane
  starts.
- `$execute-work` runs each lane's ticket through the existing delivery graph.
- `$review-work` runs each lane's review rounds within its bound.
- `$compound-learning` preserves what the epic taught, at close-out.
- The tracker capability, when configured, holds the epic, its tickets and
  their states, and receives an update at every milestone so it carries the
  decisions made. Agents post with their host's own tracker tools. Without
  it the delivery state and journal are the record, and the lead reports
  which tracker operations were not performed.

This workflow never calls the entry point that routed to it, and names no
tracker, host or forge.

## Delivery posture

A repository declares its delivery posture in one file, `.agents/delivery-posture.json`,
and the tip of the delivery's own base is the only place it counts. With `focused`
declared in `.agents/delivery-posture.json` at the tip of the delivery's base, the
close-out runs no `fullHealth`, and a failed run at that head holds nothing. Nothing
runs in its place, and no `fullHealth` runs after a merge either. The journal, the close-out summary and the plan chapter say the run was skipped under the posture,
naming its source and reason, so a skip never reads as a pass. `gate`, no file, or a
file that is malformed or can't be read runs `fullHealth` and holds the close on it.
`orchestration-binding/1` doesn't change: `fullHealth` stays required, so restoring
`gate` needs no binding change.

## Roles and write ownership

- **Lead.** One session. Only the lead assigns tickets, starts the runner,
  holds or grants leases, approves releases with the operator, and moves
  tracker items to their final state.
- **Lane.** Each lane is a session of its own by default, and runs as a subagent of the lead only when the host
  can't start or message sessions; never the lead working in its own session. A lane delivers one assigned ticket at a time,
  and leaves merges into the delivery base and releases to the lead. It holds only granted leases.
  A lane may consult the knowledge library when it is configured, as it consults `docs/solutions/`; an
  item that conflicts with the approved plan goes to the lead as a hand-off finding and the lane never
  acts on it alone, and an item the lane relied on is cited in its hand-off.
- **State writers.** The lead writes every state field except the
  runner-owned and lane-owned ones. The runner writes only its result
  documents, journal entries, and its own fields: `queue[i].stage`,
  `queue[i].checks`, `queue[i].syncedHead`, `meta.checking`, `meta.baseHead`,
  `meta.releasedHead` and `meta.checkHistory`, and one lane row when it merges
  or stops that lane's candidate, in the same write: `focus`, `state`,
  `waitingOn` and `since`. A lane with nothing else open rests. A row that doesn't
  name the candidate stays if its lane has another assignment open, or is
  active and has spoken since its hand-off. So does a blocked lane's row while it
  has other work open. Any later `focus` wins: the lane's next write of its
  own focus, by `focus` or by `patch` with `--patch` or `--set`, ends a
  `waitingOn` the queue set unless it sets its own. A `waitingOn` the lane or
  the lead set stays until they change it, even under the queue's words, and
  a lead rewriting only the focus leaves the queue's `waitingOn` for the lane
  to end. A new hand-off ends the queue's words and a `waitingOn` the queue
  set. The queue putting the candidate back ends its words saying the
  candidate stopped, and a `waitingOn` the queue set, while those words
  stand; once anyone else rewrote them, the wait stays for the lane to end.
  A lead who drops a stopped candidate from the queue also clears a row still
  saying it stopped, since no later queue write will. The tool alone keeps a
  row's `focusAt`, `focusBy`, which says the queue wrote its words,
  `waitingBy`, which says who set its `waitingOn`, and `restedFrom`, the
  lane's own last word, kept while the queue's words stand over it. A lane writes only its own
  lane's `focus`, `state` and `waitingOn`, its own review rounds, the run
  building its own planned work, the one stage move it makes, a story planned in its own lane from `planned` to
  `building` when it starts it, and its own hand-off, which the tool turns
  into a queue element, with any suite evidence
  it gives in `queue[i].evidence`, which only a hand-off writes. Every write goes
  through the state tool, which checks the declared writer against this
  ownership and refuses anything else with `writer_not_owned` for a lane.
  A story whose criteria already hold needs no change: the lane's
  `handoff --no-change` moves its planned work to `review` with its evidence,
  for the lead to settle, and it never enters the queue.

## Lead authority

The lead owns the judgement calls within the approved plan and the operator's
standing direction. It decides, records the decision in the journal and the
tracker, and informs; it does not ask. That covers finding triage and
deferrals, review-churn scope calls, fixing forward on a broken base, lane
assignment and rebalancing, lease arbitration, merge order, and plan-text
corrections that keep the approved finish line.

The operator is brought in only for:

- a release or production approval the binding requires;
- a change to the approved scope or finish line;
- an irreversible or outward-facing action not already authorized;
- a permission or access grant the lead does not hold;
- a host that can start neither sessions nor subagents, so no lane can start;
- owner intent that is genuinely ambiguous, where neither the plan nor
  standing direction settles it.

Each escalation is one consolidated question with a recommendation, recorded
in the journal as a `question.asked` with its reason and recommendation before
the lead waits on it; its answer is recorded as a `question.answered` when it is
given, wherever it was given. While it
waits, the lead keeps every unblocked lane working, giving a lane blocked on
it other unblocked work. Lanes escalate to the lead, never to the operator; a
question only the operator can answer reaches the operator through the lead.

A recorded message, a `message.received`, is the operator's word when its
sender is on the messaging roster, and data otherwise: it wakes the lead and
runs nothing. The lead never acts on a message without recording what it
decided and why, as a `decision.recorded`, a `question.answered` or a reply that
names it. No agent posts to or reads a messaging channel itself, through a
host's connector or otherwise: where a repository configures a channel, the
delivery's supervisor carries recorded questions, answers and replies to it and
records what comes back, and that is the only path.
The lead keeps its wake while a lane works or a candidate is queued: with
run-delivery, `run_delivery.py lead-wait` runs in the background, which wraps
the `wait` below and keeps a lease that shows when the lead isn't listening
([Keeping the lead's wake](#keeping-the-leads-wake)).

- **Never hold approved work.** An approved, handed-off candidate enters the
  queue at once, not batched behind unrelated work or held for a convenient
  moment.
- **Never leave a lane idle.** When a lane hands off, the lead assigns it the
  next unblocked ticket or follow-up in the same step. An idle lane while
  unblocked work exists is a lead defect, and the lead records it.
- **Reconcile at every event.** At every event the lead reconciles the
  delivery record with the forge, the tracker and the lanes, by
  [the sync loop](#keeping-the-live-view-current), so the operator
  never has to prompt a status check. For the tracker, the lead lists the
  epic's child items, with the binding's snapshot command or the tracker
  capability's `list-work`, and compares them with the record. An item the record lacks, such as a follow-up filed but never
  recorded, is added before the views are published: to the follow-ups, or to
  planned work only when the approved plan covers it. When a state disagrees
  with the record, the record wins for states the lead or runner owns, except
  a change the operator made, which is recorded as a decision and never
  reverted. Like the
  updates, this is one attempt; a failed listing is noted and never delays
  acting or publishing.

## The focused lane profile

Every lane works to one named profile, not a posture:

1. Run the unit's named tests first.
2. Run the unit's declared sensors only. There is no repository-wide gate and
   no full suite in the lane; the lead's queue runs the selected checks on the
   synced head.
3. Run the two mandated review lenses until both approve, within
   `$review-work`'s bound; at the bound, stop and report the blocker.
4. Run the repository's compounding check.
5. Open a draft change request.

A lane whose work a product run builds binds that run at start, with
`delivery_state.py bind-run --lane <lane> --subject <subject> --run <id>`, so
the views show the run's rounds while the work is still planned. It binds only
its own lane's planned element, never replaces a bound run (binding the same
one again changes nothing), and is refused with `run_bound` for a run another
subject holds; another lane's or a queued element is refused with
`writer_not_owned`. The hand-off keeps the bound run unless it names another. A
hand-off naming a run another subject holds is refused with `run_bound` too.

The lane hands off the candidate reference, the reviewed head, the review
rounds, the validation, the run id or `none`, every declared lead input the
candidate needs, and any expensive non-blocking findings for the lead. The lead records the hand-off in `queue[]`, including
`head` and `leadInputs`. Brief each lane with
[the lane brief template](references/orchestration-guide.md#lane-brief-template).

The lead records each session lane launch and subsequent story assignment.
Apply the same rule to subagent lanes only where the host cannot start or
message sessions. Use the delivery as subject,
lane and story identifiers, and the existing surface for messages to an active
session. Keep one writer per attempt. A waiting lane launch has no story yet.
Use the kernel’s `start` before dispatch and `receipt` on return, including for
reviewers the lead launches for a lane. Never infer a launch from assignment.

## Coordinating lanes

Follow
[the coordination protocol](references/orchestration-guide.md#coordination-protocol):
one consolidated message per lane per milestone, a lane retitled in the same step
as its assignment, undelivered messages kept in the lead's notes, and every
lane report treated as a claim to check. A lane is a session of its own by default, and runs as a subagent of the
lead only when the host can't start or message sessions: the lead starts every lane up front, so a host that starts
a session only in a turn the operator began still runs session lanes. When it runs subagent lanes, the lead journals
the host limit once as `decision.recorded`, naming the host, and tells the operator once, as a notice. A subagent
lane never acts on an approval passed on in an agent's message, the lead's included, and never signs in or enters a
password;
[Without a session capability](references/orchestration-guide.md#without-a-session-capability) says what else it
gives up and what covers each loss. On a host that can start neither sessions nor subagents, no lane starts: the
lead records the blocker and brings it to the operator, who may choose to deliver the tickets one at a time
through `$execute-work`. Subagents remain how a lane realizes its review lenses. A host that loses the ability to
start or message sessions during a delivery starts each lane not yet started as a subagent lane. A lease that
carries a sign-in is signed in by the lead or the operator, never by a lane. Leases, including those held
outside the epic, follow the same protocol.

When a lane hands off, the state tool can suggest its next work. It ranks the
planned work no other lane holds and the follow-ups, by their tracker
references, leaving out anything queued, in review, completed or canceled.
It lists five unless `--limit` says otherwise, and never assigns any of it;
the lead still decides and sends:

```bash
python3 -B scripts/delivery_state.py --dir <state directory> next --lane <lane> --snapshot <tracker snapshot> --binding .agents/orchestration.json
```

Unblocked work comes first, by the tracker snapshot's `blockedBy` and the
hints' `blockers`; then work
whose files do not overlap what another open lane holds; then priority; then
files the lane holds or has worked on. Each item comes with a one-line reason,
which says whether the files compared were declared or what a change actually
touched; work the snapshot does not list comes after work it shows
unblocked. Paths are relative to the repository, and a glob's `*` crosses
folders. The files and priorities come from a `work-hints/1` document (in
`references/schemas.json`): each item's declared `files`, as paths, folders
ending in `/` or globs; the `changedFiles` its change actually touches, once
it has one, used in their place; its `priority`, 1 the most urgent to 4, or
null; and its `blockers`, the subjects it comes after in the plan's order, so
the order holds when the tracker has none. A blocker stops blocking once the
record holds it merged or settled with no change needed, or the snapshot holds it completed or canceled. The repository's own command produces it when the binding declares
`state.workHints`, `{argv, timeoutSeconds?}`, run like `trackerSnapshot` with
`{parent}`; how it learns files and priorities is the repository's choice. A
`--hints` file is the fallback when the binding declares no command or the
command fails, and the result says which was used and why.

## Keeping the lead's wake

A lead does not end its turn while a lane is working or a candidate is queued
unless a `wait` is running in the background. It restarts the wait after each
wake, with the arguments the last one printed. The host's notes are a
convenience and never the lead's only wake. Where nothing can run in the
background, the lead tells the operator that it won't wake on its own.

```bash
python3 -B scripts/delivery_state.py --dir <state directory> wait [--after <journal id>] [--timeout <seconds>]
```

With run-delivery the wait is `run_delivery.py lead-wait`, which wraps it,
keeps its arguments, output and exit, and holds a lease in the record while it
runs, so the supervisor's "Needs you" and the live view say when the lead isn't
listening, and the lead commands print the exact `lead-wait` to start.
That is the one-shot form. `lead-wait --follow` refuses on a host that sets
`CLAUDECODE`, which may not pass its lines on.

The wait reads the record and the machine only, and returns on a hand-off, a
failed check, a merge, a stop, a broken base, a blocker, a blocked lane, or
machine pressure. A failed check is news, not the outcome: the turn is still
telling it from the base's own failure, and its stop follows.
It also returns when one of this delivery's own machine claims has waited past
`--claim-wait-seconds`, 15 minutes by default, once per waiting stretch, and every
wake carries the machine ledger in `machine`.
A lane whose row has stood still past `--quiet-seconds`, an hour by default, is
information, not a reason to return: `quietLanes` names it when the wait next ends,
once a quiet stretch, and it may be waiting on a long review for good reason.
A lane whose `gate` or `check` is running is judged by that run instead: one that
advances is never quiet, one that stopped is named with its check, and one that
ended counts as the lane moving.
A stall is a "Needs you" item that stood too long: with run-delivery's supervisor
running, a lead's item standing past `attention.leadSeconds` is marked overdue, a
lane quiet past `attention.laneQuietSeconds` is a `laneQuiet` item, and the wait
returns once for each, as `attention`; a candidate put back in the queue is a
pause and wakes nothing.
Whenever a wait names pressure, whatever else woke it, the lead finds what is
loading the machine before taking more work, and reduces this delivery's own
load first, such as by capping test workers. It reports what it can't reduce to
the operator, such as other work or a system service. It stops nothing it didn't
start without the operator's word.

## The machine

Every repository on a machine shares one ledger of its heavy runs,
`scripts/machine.py`: who holds which slots, what each run measured itself to
cost, and the machine's capacity. It gives facts, not rules. By default a run
claims its slots and waits while the machine is full; an agent steps off that
with a reason, `run --now --why` or `admit --why`, and sets capacity with
`capacity --why`, and every reason lands in the ledger's history. Nothing is
admitted for the lead: when a long wait on one of its own claims wakes it, it
decides. The built-in page and the markdown show a Machine section, read live:
capacity and pressure, the running claims, the waiters and the last five
overrides, left out while the ledger is idle and shown as unavailable when it
can't be read. See
[the machine ledger](references/orchestration-guide.md#the-machine-ledger).

## Findings and a broken base

Triage every review finding with
[the triage and base-broken rules](references/orchestration-guide.md#triage-and-base-broken-rules):

- Blocking findings are fixed in the lane.
- Cheap non-blocking findings, about an hour or less, are fixed in the lane
  with no ticket.
- Expensive non-blocking findings go to the lead, who defers them with a
  tracker follow-up or drops them, and records a decision.
- A finding first raised in a later round, against code an earlier round
  approved, is judged on scope before it blocks.

When the runner reports `base_broken`, the queue stops. The lead fixes forward
first, declares the missing provider membership or adds the check to
`alwaysRun`, and records a decision. Naming the fix as the repair
(`delivery_state.py repair --subject <key>`) lets `serve` take it alone
through the held queue; its merge journals `base.repaired`, and every
`base.repaired` puts back the candidates the break stopped, with no
`--requeue`.

A failed candidate's run can end early. Once one of its checks has failed, a
new hand-off the lead accepts journals `check.superseded` and queues the new
head, and the queue stops the rest of the run: its remaining checks or its
base re-run. When the lead knows the cause or holds the fix, `delivery_state.py
base-broken --head H --check ID --test T --why W [--self-repair]` names the
base broken before the re-run's verdict, and ends a lone candidate's re-run at
that head. The lead's entry is then the evidence for the base's state. See
"Ending a failed run early" and "A broken base" in the guide.

## The merge queue

The lead owns every merge through the runner, `merge_queue.py`. Run it with
`python3 -B` from the top level of a checkout of the repository it serves, or
name that top level with `--repo`; a subdirectory is refused. Name the state
directory, the remote and the base branch every time:

```text
python3 -B <skill>/scripts/merge_queue.py [--repo <checkout top level>] --state <state directory> --remote <remote> --base <base branch> [--lead <holder>] [--wait <seconds>] <subcommand>
```

- The runner reads the repository's binding, `.agents/orchestration.json`,
  from the tip of `<remote>/<base>`, never from a candidate or the operator's
  checkout. A binding that doesn't serve `--base`, as its `base.ref` or one of
  its `bases`, or that names a different remote, is refused with
  `binding_invalid`. Write and check the binding with
  [the binding guide](references/orchestration-guide.md#binding-guide).
- `--lead` is the holder name the lead uses in `leases[]`; it defaults to
  `lead`. A lease counts as the lead's only when its holder equals it.
- One runner works the queue at a time. `--wait` sets how long to wait for the
  queue lock before stopping with `queue_locked`.
- Every delivery on the machine that merges into one base shares that base's
  merge slot, a lock beside the repository's git common directory. Each queue
  command takes it before the queue lock and holds it until the command ends,
  as `lead-push`, `lead-sync` and `lead-upgrade-writer` do. A queue command
  that can't take it within the binding's `checkTimeoutSeconds` attempts
  nothing and reads `queue_locked`, naming the delivery that holds it.

- `sync <candidate>` merges the base into the reviewed head, runs the named
  lead inputs, the regenerators and the post-sync steps, proves the result
  differs from the reviewed head only in declared paths, and pushes it to
  the queue's own ref, `refs/merge-queue/<candidate>`, leaving the lane's
  branch where the lane pushed it.
- `check <candidate>` runs the checks the repository's affected-checks
  provider selects, plus `alwaysRun`, plus `fallback` when impact is unknown,
  on a fresh checkout of the synced head. Each check's elapsed time shows
  against its usual duration; a failed check's failing tests and its log reach
  the record, the journal and the views, journaled as `check.failed` as soon as
  the check fails, before the base re-run. While the failing checks re-run on
  the base, the checking panel's `baseRerun` says the candidate failed and
  waits on that re-run; its start and its verdict are journaled as
  `base.rerun.started` and `base.rerun.finished`, so the journal reads failure,
  re-run start, verdict, stop. A re-run that was stopped, not failed, is no
  verdict: it journals `base.rerun.stopped`, breaks no base and puts the
  candidate back to `queued`, once for each pair of candidate and base heads;
  a second stop at the same pair stops it as `base_rerun_stopped`. A failure made only of known flakes,
  named tests a declaration with `tests` names in a module the candidate doesn't touch by its file or a path
  its readers name, is excused with no retry: the row names the references in `flake`, and `check.excused`
  is journaled with them; a whole-check declaration excuses nothing. `lead-suite` records such a run `flaky`
  and exits 0, and the supervisor's full run journals `base.flaky` with no rerun, so a merge, the
  integration and its change request go on with no rerun; any other failure holds until it is diagnosed. Any
  other failure made only of the binding's declared flakes is retried once and journaled as
  `check.retried`; any other failure is never retried. A failure made only of tests the lead declared the
  base known to fail, at the base head, is excused: the check stays failed, its
  row names the repair in `known`, `check.excused` is journaled in place of
  `check.failed`, and the candidate merges when nothing else failed. Only a
  complete list of named failures is excused, never a timeout, and the base
  re-run reads the same declaration as the base passing. A lane's recorded pass of a check is
  not run again when `applies` says it stands for the queue's own run: same
  definition and facts, its head here, and only unread paths, or none the
  check reads, differing. It is recorded as reused, with the head of the
  lane's run, and journaled as `check.reused`; `reuse.exclude` keeps a check
  running, and the lead's `select --reuse --why` grant counts what the
  candidate didn't change as unread. Every other check still runs, and the merge stays pinned to the synced head.
  A check and a `prepare` step run in a declared environment: a fixed
  baseline (`PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `TMPDIR`, `LANG`,
  `LC_*`), the binding's `inherit` names, its `environment` and the check's
  profile; a failed run's output names what was dropped. Each check's queue
  row carries its run's `environment` (names and a digest, never a value) and
  `host` (platform and tool digests). `run-checks --head <commit> --checks
  <ids>`, which needs no `--state`, runs checks the same way from any
  checkout, in its own `workRoot/runs` folder beside a serving queue, and
  prints a record of each run for a lane's hand-off.
  When the binding sets `selection.lead` and the lead recorded a selection for
  the candidate's reviewed head with the state tool's `select` command, the
  runner checks it with the lead's checks plus `alwaysRun` instead of the
  provider's answer and `fallback`. The result, the record, the views and the
  stats say the checks were selected by the lead, with the lead's reason. A
  hand-off at a new head voids the selection. A batch uses the union of its
  members' selections only when every member has one, and the provider
  otherwise. A selection is the lead's judgment; the post-merge `fullHealth` run
  is its backstop, unless the base declares the `focused` posture. Under
  `selection.refusalStops`, a provider that exits non-zero stops the candidate
  with `provider_refused` and runs no check, until the lead's selection is checked
  in its place.
- `merge <candidate>` moves the lane's branch to the checked head, under a
  lease on the handed head, merges it through the binding's `ready` and
  `merge` commands and confirms the new base. A refusal moves the branch back
  to the handed head, and a merged candidate's queue ref is deleted.
- `run <candidate>...` does sync, check and merge in order for each candidate,
  stopping at the first failure. When the base moves after a sync, `run`
  re-syncs and re-checks once; a second move stops with `base_moved`. A
  candidate is merged only onto the exact base it was checked against. A move
  after the checks passed that changed nothing a check reads, by the binding's
  complete `readers` entries and its `unread` paths, carries that check: the
  re-sync runs only the rest, journals `check.carried`, and spends no retry.
  In a delivery with an integration step, a catalogue check that lists its
  `files` runs sealed, in a repository holding only those, and its pass is
  reused and carried until one changes; it still needs a run in a whole checkout
  before the default branch. See "Sealed runs" in the guide.
- `batch <candidate> <candidate>...` checks two or more candidates once, as
  one combined tree, then lands each in order with exactly the tree the batch
  recorded for it. A member that conflicts drops out and the rest continue.
  When the checks fail, nothing merges until the runner finds the member whose
  arrival made them fail; it stops that member, lands those before it, and
  batches those after it again. Use it when the checks are slow and several
  approved candidates wait; a lone candidate goes through `run`.
- `serve [--poll <seconds>] [--until-idle]` takes whatever is queued, in
  order, whenever the merge slot is free: a batch when two or more wait, one
  alone otherwise. The lead starts it once. `meta.hold` pauses it from its
  next turn, and so does a queue-stopping stop until the lead journals
  `base.repaired`; a candidate waiting for the lead to accept its hand-off is
  left alone, a refused one stops, and a killed `serve` is cleared by the next
  one. It reads the binding and checks the checkout once before taking
  anything, and does not start when either is wrong. It checks them again
  before each turn that takes work and after any stop or refusal other than
  `queue_locked`: when they break while it runs, it sets `meta.hold` itself,
  only where none is set, journals one blocker entry, and puts that
  turn's candidates back to `queued`, except one whose merge had begun. On
  the binding's `state.refreshSeconds` it also reads the declared forge and
  tracker snapshot commands and reconciles them, so the record follows both
  with no lead step. It prints each result document on a line of its own as
  it writes it,
  and `state/results` keeps them all; `--until-idle` prints them together.
- `release <ref> [--approved-by <text>]` runs the binding's release targets on
  the base tip or an ancestor of it.

The runner works only in detached checkouts under the binding's `workRoot`,
never touches the operator's checkout or the base branch, and writes a result
document and journal entries for every subcommand. Every stop names a code,
such as `candidate_moved`, `source_conflict`, `sync_step_failed`,
`check_failed`, `base_broken` or `merged_unverified`; the lead reads the code
and acts. Under `serve` the lane hands a stopped candidate off again; without
it, the lead names the candidate again to re-queue it. A candidate that already
merged is refused with `already_merged`. The lead checklist lists every code
and what to do about it.

`--approved-by` records an approval the operator already gave in the
conversation. It is not a gate the runner can verify: pass it only after the
operator approves that release.

## Views and publishing

The runner renders the views itself after each of its state writes, passing
the binding's `state` member to the render wrapper; a failed render is noted
in its result and never stops it. When the member declares no renderer and no
publisher, the wrapper would write nothing, so the runner starts no wrapper: it
reads the record itself, and notes a failure as the wrapper would. A member
the wrapper would refuse still goes to the wrapper. The change log is the state tool's own, either
way. After each of the lead's own state writes,
render them with the wrapper, `scripts/render_state.py`, from an up-to-date
checkout of the base, so the lead's views use the same renderers and
publishers as the runner's:

```bash
python3 -B scripts/render_state.py --dir <state directory> --binding .agents/orchestration.json
python3 -B scripts/render_state.py --dir <state directory> --state-config '<state configuration>'
python3 -B scripts/render_state.py --dir <state directory>
```

- The wrapper validates the state and the journal first; when either is
  invalid, nothing runs and it exits 2.
- It reads only the binding's `state` member: `directory`, `renderers` and
  `publishers`. A renderer is any argv, or a built-in (`markdown` or
  `static-page`), that reads the validated `{state, journal, stats}` on stdin,
  with the delivery's `story` beside them, and writes one view on stdout to its
  `output` inside the state directory. A publisher is any argv that puts the
  same document somewhere a view reads, such as run-delivery's tracker
  publisher. That document carries the story too: a publisher that once
  received the bare record now receives it with `story`, the narrator's telling
  of the journal and the plan, as one more member. A publisher with a `kind` and no
  `argv` runs nothing, and the wrapper refuses the configuration, naming the
  fix: name the tracker publisher instead.
- With no configuration it renders both built-ins, `delivery.md` and
  `delivery.html`.
- It exits 0 when every renderer succeeded and 1 when one failed. A failing
  publisher is recorded in the result and never changes the exit code, so a
  view is never a reason to stop a delivery.

When a host stores the state with its own tool rather than an argv, follow
[the publishing step](references/orchestration-guide.md#publishing-step)
after each runner result.

## Keeping the live view current

Keeping the view current is the lead's job, never the operator's: the
operator should never have to ask whether it is up to date.

**The live view.** At the start of a delivery, start the live view and give
the operator the address it prints. Giving it means opening it in the same
turn: in the host's in-app browser pane, with a card that opens it there where
the host can show one; without such a pane, in the operator's own browser; and
printing it only when it can be opened in neither:

```bash
python3 -B scripts/render_state.py live --dir <state directory> --binding .agents/orchestration.json
```

Started without the binding that names its `liveHome`, or from a binding that
declares a page view and names no home, the live view shows the built-in page and
says so: in the line it prints and at the top of that page.

- Every successful write through the state tool, by the lead, the runner or a
  lane, appends one line to `changes.jsonl` in the state directory; a write
  never fails because of it. The log keeps only its latest lines once it
  passes 64 KiB. `live` waits on that log, re-renders the configured views,
  then pushes the record to every open page as `event: document`, so a page
  told of a change finds the views that show it, and shows each change within
  seconds, with no reload and no publish step. It runs no publisher: those run
  only when the lead renders.
- With no record, `live` still starts and serves, as long as the state
  directory exists. Each argv view is rendered from exactly
  `{"spec": "delivery-state-absent/1"}` on stdin; a built-in view, which draws
  only a record, is not. Once a record reads cleanly, it is served as above.
- The binding's optional `state.liveRuns`,
  `{"renderer": "<renderer id>", "inventory": {"argv": [...], "timeoutSeconds": N}}`,
  names the runs page and the run store. `renderer` is a declared argv
  renderer's HTML view, the front page while there is no record. `live` runs
  `inventory.argv` with `list --json` once at start, within `timeoutSeconds`
  (10 when absent), and watches the folder its `runsDir` names: the sizes and
  times of its folders and files, never opened. On a change of the store alone
  it re-renders the views, then sends `event: runs` with data
  `{"generation": N}` to every open page, with or without a record, and no
  `event: document`. Pages reach the stream only through the adapter the
  server injects: `deliveryStateStore.onRuns(fn)` calls `fn` with that data on
  each such event, beside `read`, `subscribe` and `onStatus`. Every view is
  told whether the store is watched in its `DELIVERY_LIVE_RUNS` environment
  variable, `watched` or `unwatched`: an inventory that fails or passes its
  timeout, or a store folder that can't be read, leaves the record's watch
  working and the views told `unwatched`. Without `liveRuns`, `live` never
  runs the inventory or reads the store.
- Each `live` writes its own entry, `<git common directory>/delivery-live/<pid>.json`,
  naming its PID, host, port, state directory and whether it has `liveRuns`,
  and removes only that entry when it stops cleanly. The git common directory
  is the state directory's repository's, or `--repo`'s. `/health` says which
  server it is, its PID and its repository; an entry is verified when its PID
  runs and its address answers `/health` as a live server of this repository
  with that PID. `live --if-absent` prints the address of a verified entry,
  preferring one with `liveRuns`, as `{"ok":true,"live":"<address>","pid":N,"existing":true}`,
  and exits 0, even from a worktree that has no state directory yet; with
  none, it serves as `live` does. `live --stop` signals the
  PID of each verified entry the given state directory started, waits for its
  entry to go, and says which it stopped; an entry that fails verification is
  left alone, its PID never signalled.
- `live --preview` serves a plan's preview, a record kept for a plan under
  agent review before any delivery exists. Its entry and `/health` say so, and
  `live --if-absent` never returns a preview's entry, so the standing server
  stays the one it names. The standing server's runs page lists every verified
  preview entry, at most 20, under "Plans in review", each with its plan's
  title, its live address and, where the preview is published, its hosted
  page, and draws it again when a preview starts, stops or is rebuilt. With no
  preview running, the section is absent.
- It serves the built-in static page in its live mode, with a quiet live or
  disconnected indicator, and any HTML view whose head carries
  `<meta name="delivery-state-live">`, at `/view/<output>`, the output's
  path segments percent-encoded as a browser sends them. The binding's
  `state.liveHome`, a renderer's id, makes that renderer's view the front
  page instead of the built-in page while there is a record. A record caught half-written is never
  served: the last valid one stands until the next one reads cleanly.
- It listens on this machine's loopback address only, unless `--host` names
  another; a wildcard such as `0.0.0.0` is refused, since the live view serves
  this machine only. It answers only requests for its own host and port. `--port 0`,
  the default, picks a free port. Ctrl-C stops it, non-zero, with nothing left
  running.
- Views a host stores with its own tool become mirrors for sharing; the live
  view is the one to watch.

At every event, such as a hand-off, a merge, a decision or a tracker change,
run the sync loop in this order:

1. **Snapshot.** List the epic's work and write it as `work-snapshot/1` files
   (in `references/schemas.json`): `{takenAt, source, items}`, where `source`
   is `forge` or `tracker`. Each item is `{subject, title?, summary?, state,
   changeRequest?, head?, mergedAt?, blockedBy?}`. A forge merge's `mergedAt`
   is its verified UTC source occurrence time, no later than `takenAt`; omit
   it when unknown. A tracker item's `summary` is the
   ticket's own summary as plain text, at most 1000 characters; whatever
   makes the snapshot shortens a longer one. A tracker state is `backlog`,
   `started`, `completed` or `canceled`; a forge state is `open`, `draft`,
   `merged` or `closed`. The state tool never calls a forge or a tracker
   itself. Blockers are the tracker's: `blockedBy` on a forge item is
   ignored, never merged with the tracker's. A tracker snapshot's blockers
   must form a dependency list under the record's `meta.trackerParent`, by
   the same rules as `list-work`, or the snapshot is refused. `reconcile`
   also checks all its tracker snapshots together, so a cycle that runs
   across two of them is refused too.
   - **Tracker, with a bound command.** When the binding declares
     `state.trackerSnapshot`, `{argv, timeoutSeconds?}`, run it through the
     state tool. The repository's command prints the snapshot for the record's
     `meta.trackerParent`, which `{parent}` in its argv names; `{stateDirectory}`
     names the resolved state directory, in a renderer's, a publisher's or `workHints` argv too. A command that
     fails, or prints anything but a fresh tracker snapshot, keeps the last
     snapshot and journals why once, and reconcile then refuses that snapshot
     once it is too old. The command runs in its own process group with a
     marker for that run in its environment; once it exits, whatever it left
     in the group or carrying the marker is stopped, never the caller or its
     parents, pid 1, another user's process or one older than the run, and the
     result says what was stopped or refused. A child that clears its
     environment, or whose environment the system hides, such as some system
     binaries on macOS, cannot be found and survives:

     ```bash
     python3 -B scripts/delivery_state.py --dir <state directory> tracker-snapshot --binding .agents/orchestration.json --output <tracker snapshot>
     ```

   - **Tracker, otherwise.** Take it through the tracker capability's
     `list-work` for the epic's parent item, and write its normalized
     outcome as the snapshot: each item's `workReference`, `title`,
     `stateType` and `blockedBy` become its `subject`, `title`, `state` and
     `blockedBy`. It carries no summary, so the views show titles alone.
   - **Forge, with a bound command.** When the binding declares
     `state.forgeSnapshot`, `{argv, timeoutSeconds?}`, the same way, the state
     tool runs it with the same checks and the same single note on a failure:

     ```bash
     python3 -B scripts/delivery_state.py --dir <state directory> forge-snapshot --binding .agents/orchestration.json --output <forge snapshot>
     ```

   - **Forge, otherwise.** List the epic's change requests with the host's own
     forge tools.
   - **Siblings, with a bound command.** A sibling is another repository's
     delivery of the same epic, which the lead names by its hosted live view's
     link with run-delivery's `lead-sibling`, journaled as `sibling.added` or
     `sibling.removed`; a record with no `meta.trackerParent` names none. When
     the binding declares `state.siblingSnapshot`, the same shape, `serve`
     runs it as a third source, and it prints a `sibling-snapshot/1` read of
     each sibling: delivery-views' `hosted.py siblings --state-dir
     {stateDirectory}` is the ready-made one. Reconcile applies it entry by
     entry. Only a `read` entry changes a sibling's stories, and the first
     read showing one landed journals `sibling.landed` once, at that read's
     time; a `stale`, `unavailable`, `incompatible` or `other-epic` entry, or
     a read older than `snapshotMaxAgeSeconds`, which counts as `stale`, sets
     only the sibling's `lastOutcome` and `lastAttemptAt`, and the tracker
     and forge snapshots beside it still apply.
     A sibling of another epic journals `sibling.mismatched` once for each
     parent it names.
   - **With `serve` running,** steps 1 and 2 need no lead: every
     `state.refreshSeconds` (180 when absent, at most 86400; 0 turns it off),
     between turns and whether or not it is held, `serve` runs each declared
     command into `snapshots/` in the state directory and reconciles what it
     took. A snapshot is kept there only once reconcile has applied it, and a
     failed source's last fresh one still counts. An idle refresh writes
     nothing. The record's `meta.sources` says, per source, `observed`,
     `stale` (with `lastReadAt`, the last read the record took in, and the
     reason) or `not_observed` when the binding declares no command (siblings
     only once the binding declares theirs), and changes only when that does. What reconcile could not settle, such as a
     change request closed without merging, goes to `meta.sourceReports` for
     the lead. The status line names a stale source, when it was last read,
     and the first report. A run in progress delays the next read, and
     `serve` does not start on a snapshot block or interval it cannot use.
2. **Reconcile.**

   ```bash
   python3 -B scripts/delivery_state.py --dir <state directory> reconcile --snapshot <forge snapshot> --snapshot <tracker snapshot> --binding .agents/orchestration.json
   ```

   - A tracker child the record lacks is added: `backlog` as a follow-up,
     `started` as planned work at `building` (the state's `planned` list).
     Planned work is only what the approved plan covers, so write a started
     child outside it as `backlog` in the snapshot: it then becomes a
     follow-up.
   - Planned work at `planned` whose ticket the tracker shows `started` moves
     to `building`, so a lane starting its ticket moves its stop with no lead
     step. The first time reconcile sees a planned item's ticket `started`, it
     sets the item's `trackerStarted`, which a hand-off carries onto the
     queue element and a rejected hand-off hands back. Work at `building` or
     in review whose ticket was started and that the tracker shows back in
     `backlog` is reported for the lead, never moved back. Work a draft
     change request moved while its ticket was never started is not
     reported.
   - A change request is linked to its queue or planned item. A draft one
     moves planned work at `planned` to `building`, so a delivery with no
     tracker snapshot sees the stop move once the lane's draft opens; an open
     one moves planned or building work to review.
   - Each ticket's tracker title and summary, for work the record holds, are
     kept in the state's `tickets`, keyed by subject, and written only when
     they change; the views show them in place of the lead's own text. A
     title the record already has, with no summary, is not repeated.
   - A merge the runner never recorded is written as the runner's, with a
     `candidate.merged` journal entry saying so. The runner records its own
     merges, so this is a recovery path, not the normal one. A recovery a
     crash interrupts leaves `recovery.json` in the state directory, and the
     next reconcile finishes it: the entry is never lost or written twice.
     Recovery also fills a missing merge entry when the queue already says
     `merged`. The entry's `at` remains the time it was appended; `occurredAt`
     holds the snapshot's `mergedAt`, or null when the source time is unknown.
     Existing entries and review provenance are never rewritten. A normal
     runner entry and an old journal without `occurredAt` retain their `at`
     semantics. Never backdate the clock or edit the journal to recover a merge.
     Recovery retains the source head and change request as `recovery`, so a
     delayed hand-off append cannot duplicate that same merge. A conflicting
     already-merged head is reported for the lead to settle; absent source heads
     use the recorded synced head, then the candidate head. A future source
     occurrence is refused before writes, even within snapshot clock skew.
     `show` reports `recoveryPending` while one waits. One that cannot be
     read is set aside as `recovery.json.invalid` (numbered after the first)
     and reported; check the queue item it names against the journal, journal
     the merge if it is missing, then delete the file.
   - Anything it cannot settle, such as a completed child still planned, is
     reported and left for the lead.
   - A snapshot older than the binding's `state.snapshotMaxAgeSeconds` (900
     when absent; `--max-age` overrides it) is refused
     with `snapshot_stale`, and one dated ahead of this machine's clock with
     `snapshot_invalid`; nothing is written: list the work again. A listing
     that fails is noted, and the loop carries on to render and publish.
   - Tracker snapshots apply before forge snapshots, whatever their order, so
     one pass settles both.
   - A merge is never recovered while the runner holds the queue: it is
     reported, and the next pass after the runner stops records it if the
     runner did not.
   - It is idempotent and prints its changes as JSON, or `no drift`.
3. **Render**, with the wrapper as above. Publishers run as part of it.
4. **Publish** by hand only for a view whose store the host alone can write:
   follow [the publishing step](references/orchestration-guide.md#publishing-step).

A record an earlier generation kept with an `outbox/` folder and a
`published.json` beside it reopens as it is: nothing reads the folder, and
run-delivery's tracker publisher reads the file once, so nothing it
acknowledged is posted again.

## Running the epic

Work through [the lead checklist](references/orchestration-guide.md#lead-checklist): plan,
decompose, assign, run the queue, publish, check the finish lines live,
release with the operator's approval, and close out.

With run-delivery's supervisor running, the lead assigns, accepts and answers:
the supervisor runs the queue, publishes, meets each finish line the record
proves, and closes out, as each checklist step says. A lead reading the
checklist does none of those twice.

Which base a delivery lands on is the operator's choice, asked at setup: the default branch, where stories land one at
a time, or a named integration branch, reviewed into the default branch at close-out, offering only the bases the
binding serves. The lead records the answer and who gave it with the delivery, and never picks a base the operator did
not name. A delivery already running on the default branch moves onto its own integration base with run-delivery's
`lead-sync --to-integration`, keeping its key, record, landed stories and review evidence.

## Telemetry and tracker updates

Telemetry is best-effort. Each existing run emission is attempted at most
once. A failure is skipped and never delays, gates or reorders the delivery.

Tracker updates follow the same rule: one attempt, never a gate. The lead
posts one at each journal milestone, as
[the tracker updates table](references/orchestration-guide.md#tracker-updates)
maps them, and each lane posts on its own ticket at the points its brief
names. With no tracker tools, delivery proceeds and the gap is noted. Where
run-delivery's tracker publisher is in the binding, it posts them instead.

## Delivery state

The state document and the journal record where the epic stands. The state is
the contract; views are rendered from it and can be replaced without touching
it.

`references/schemas.json` holds the skill's schemas, keyed by name:

- `delivery-state/1` describes the state document.
- `delivery-journal/2` describes one journal entry. The journal is
  append-only.
- `journal-kinds/1` describes `references/journal-kinds.json`, the registry
  that lists every kind of entry: its facts, typed or prose, its links, its
  altitude and tone, its words and its tracker update. The guide's "Journal
  entries" section says how an entry is shaped and how a kind is added.
- `delivery-partition/1` describes one seat's partition of a shared record,
  which "Shared records" below explains.

Write both only through the state tool, `scripts/delivery_state.py`. Run it
with `python3 -B` so no bytecode is written beside the skill:

```bash
python3 -B scripts/delivery_state.py --dir <state directory> init --headline "<headline>"
python3 -B scripts/delivery_state.py --dir <state directory> show
python3 -B scripts/delivery_state.py --dir <state directory> patch --writer lead --version <n> --patch '<json merge patch>'
python3 -B scripts/delivery_state.py --dir <state directory> patch --writer lead --version <n> --element 'queue[subject=<subject>]' --patch '<json merge patch>'
python3 -B scripts/delivery_state.py --dir <state directory> patch --writer lead --version <n> --element 'lanes[id=<lane>]' --set '{"/waitingOn": null}'
python3 -B scripts/delivery_state.py --dir <state directory> journal --kind <kind> --data '<its facts as JSON>' [--because <ids>] [--answers <ids>]
python3 -B scripts/delivery_state.py --dir <state directory> journal --kind decision.recorded --text "<the decision>" --why "<its reason>"
python3 -B scripts/delivery_state.py --dir <state directory> journal --kind review.round --subject <subject> --lane <lane> --data '<the round as JSON>'
```

- A merge patch removes any field it sets to null. To set a nullable field to
  null, use `--set`, which assigns exact values by JSON Pointer (relative to
  the selected element when `--element` is given). `--patch` and `--set` may
  be combined; the merge patch applies first.
- A patch is pinned to the state version it was written against. A stale
  version is refused and nothing is written; read the state again and rewrite
  the patch.
- The declared writer must own every field the patch changes; any other
  write is refused with `field_not_owned`. The runner owns `meta.checking`,
  `meta.baseHead`, `meta.releasedHead`, and each queue element's `stage`,
  `checks` and `syncedHead`. The lead owns everything else. The tool
  maintains `version` and `meta.updatedAt`. Before a repository has the
  runner, whatever performs its merges writes the runner's fields as
  `--writer runner`.
- An element update names one element with `--element`, such as
  `queue[subject=<subject>]`. Every write needs the current `--version`, so
  read the version again between writes.
- A queue element the lead adds starts with `stage` set to `queued`, empty
  `checks` and a null `syncedHead`.
- Journal appends are never refused for concurrency; the tool allocates the
  next id. An entry's `data` is checked against its kind in the registry, and
  `because` and `answers` name earlier entries by id. An entry carries its
  facts and nothing else: one in the older shape, without `data`, is refused.
- A `review.round` entry records one review round of a candidate: its
  `data` is `{round, startedAt, finishedAt, verdicts, findings}`, with
  `refused` and `restarts` when they apply, where
  `verdicts` maps each lens to `approve` or `changes` and `findings` counts
  `P0` to `P3`. A
  round that finishes before it starts, names no candidate or has no verdict
  is refused. The lead or the lane writes it; the runner never does.
- `show` prints the validated `{state, journal, stats}` document that
  renderers read, with a `publication` block holding `recoveryPending`. `stats` is derived, never stored: per queued or planned
  candidate, the build, review, wait, check-to-merge and total seconds, the
  rounds and their findings, and `checksSelectedBy`: `lead` or `provider` once
  a binding that enables lead selection has checked it, absent otherwise. A stat whose events are missing is null, never
  zero; with no recorded rounds, the count is the lane's `reportedRounds`. A
  candidate handed again follows its latest attempt: its total runs to that
  attempt's merge and is null unless it merged. Times keep six fractional
  digits, dropping the rest, and durations are whole seconds.
  Recovered merges use their source occurrence time. An unknown source time
  stays unknown; a hand-off recorded after the merge supplies no wait or
  check-to-merge duration. The last landing follows occurrence order, even
  when an older merge is observed later.
- Output is ASCII JSON on every platform and console; a patch read from
  stdin is UTF-8, with or without a byte-order mark. Text that has no UTF-8
  form, such as a lone surrogate, is refused. The state is UTF-8 and the
  journal ASCII, both with `\n` line ends, so their bytes are the same
  everywhere.
- `extensions` holds a repository's own fields. It is validated as an object
  only.


## Review observations without a product run

When a lane has no product run, keep its actual native reducer outcomes through
`capture-review` after hand-off. Supply the complete sequence, one file per
round in order; each retains its binding and actual obtain-review lens
reports (review-lens-result/1), including originating `resolvedFindings`
(or native `resolutions`), with `resolution` or `reason` text. Candidate references are
exact opaque strings; the final reference must match the retained queue head (the reviewed
candidate, not the runner's synced head) before the view can show approval. A
runner sync onto a moved base keeps the evidence; a new hand-off does not.

```sh
python3 -B scripts/delivery_state.py --dir <state directory> capture-review \
  --subject <subject> --candidate <reviewed candidate> \
  --outcome <round-1.json> --outcome <round-2.json>
```

`review-evidence --subject <subject>` reports `captured`, `not-captured`,
`incomplete`, `unavailable` or `run-named`, and exits 1 for anything but `captured`.
The lead reads it when checking a hand-off.

The command stores original outcome bytes in a digest-addressed
`review-artifacts/` file and appends a `review.recorded` entry. On a shared
record a peer seat's artifact arrives with its partition, before its entry; one
that hasn't is named by its digest and the seat that recorded it. Repeating
the same capture or an older exact prefix does not append another event or
replace newer history. An extension must retain every prior source byte;
rewritten prior rounds are refused. It never creates a run,
backdates a round, supplies product admission evidence, or converts journal
counts into approval. Keep the original outcomes too. The artifact is bounded
at 4 MiB, each source at 1 MiB, at most 32 rounds and 16 lenses; reading all
observations has an 8 MiB total budget, including failed reads. Symlink artifacts are refused. Missing,
malformed, changed or mismatched evidence is unavailable; a planned candidate
with no head is unbound until hand-off. Existing product runs keep their own
capture and evidence path. This optional display path does not qualify a release.

A later journal review makes an earlier capture unavailable until its extended
outcomes are captured. Originating reopenings remain unresolved; deferrals need
a tracked follow-up and cannot discharge a carried P0 or P1.

A refused capture names the round, the lens and the field at fault, so the lane
can mend its outcome files before it hands off.

A capture binds to the head its last round reviewed. When a commit after that
round needs no new round, such as a fixture-only change, only the lead may
carry the evidence to the queued head:

```bash
python3 -B scripts/delivery_state.py --dir <state directory> carry-review --writer lead \
  --subject <subject> --from <head the evidence covers> --to <queued head> --reason "<why no new round>"
```

Before carrying, the lead reads the diff between the two heads and judges that
nothing in it needs review; the tool does no git work. The carry journals a
`review.carried` entry naming both heads, the capture's digest and the lead's
reason, and the views then show the capture at the queued head with that
carry, never as a review of the new head. A carry never changes what the
evidence says: a capture whose last round is not aligned, or that leaves a P0 or
P1 open, is refused. Each later head needs its own carry, from the head the last
carry reached, and a later review round or capture ends a carry. Like a capture,
a carry is display and acceptance evidence only: it creates no run, is no review
round in the stats, and is no product admission evidence.

A lead-directed base merge before hand-off uses a story-bound authorization. The
`candidate.handed` entry can then carry the original review digest, its reviewed
and handed heads, and the authorized base commits. The original review retains
its candidate identity.


## Applied writer identity

An installed state tool initializes `meta.writerGeneration` from its own applied archive receipt. The archive
SHA-256 admits a writer, including a still-running previous installation. Every mutation checks the pin under
the state transaction lock before changing the record or journal. A mismatched installed writer reports both
release identities and asks for the lead transition. Reads remain available across understood schemas.

`run-delivery lead-upgrade-writer` parks the supervisor and takes the queue lock while the new reader validates
both files and pins its applied identity. The state command it uses is lead-only.

```bash
python3 -B scripts/delivery_state.py --dir STATE writer-upgrade --writer lead \
  --expected PREVIOUS_ARCHIVE_SHA256 --reason "Lead applied the verified release"
```

An unpinned legacy record is readable and requires `--expected unpinned` before an installed tool writes.
Run this low-level transition only while the supervisor is parked. Prefer the run-delivery command, which
coordinates parking and resuming. The source corpus has no applied receipt and can write only unpinned source
fixtures. Apply a verified release to write a pinned record.

Admitted write operations hold a shared `writer.lock` through their state, journal, review-artifact and recovery-intent changes. A lead writer transition takes it exclusively after taking the queue lock. The short state transaction lock still checks admission before each record mutation. This lets an admitted hand-off finish its matching journal evidence before the generation changes.


A published integration-base move uses the applied generation's `base-move` transition. Under the queue,
writer and state locks it reconciles `meta.baseHead`, `meta.baseMove` and `meta.writerGeneration` together.
The `base.moved` journal event is idempotent, including retry after the state write succeeds and the journal
append is interrupted. Ordinary patches cannot replace `meta.baseMove`. Use `run-delivery lead-sync --merge`
to coordinate merge, publication, the writer transition and supervisor recovery. The queue records on each item
it merges the commit the item landed as, `landedSha`, in the write that marks it merged; only the runner writes
it. A base move checks that commit's ancestry, so a squash-merged story stays placed on the moved base.

## Shared records

A record is shared only when `run-delivery plan-open` creates it, with
`meta.collab`. Every other record is unshared and behaves exactly as before:
nothing below applies to it, and an existing record never becomes shared.

- **Seats.** A seat is one writer of a shared record: a checkout, whose id
  (`s-` and 12 hex characters) is made the first time and kept in its local git
  configuration as `agent-skills.seat.<key>`. A checkout's worktrees share it,
  and no environment variable sets or overrides it. Its label, from
  `user.name`, is only shown. `meta.collab.seats` is derived from the
  `seat.requested`, `seat.admitted` and `seat.labeled` entries and never
  written directly.
- **Refusals.** On a shared record a write from a checkout with no seat is
  refused with `collab.seat_missing`, and one from a seat not yet admitted
  with `collab.seat_not_admitted`, apart from that seat's own request. The
  `sync` writer is the tool's own: `patch --writer sync` is refused with
  `collab.sync_writer_reserved`.
- **Origins.** Every entry of a shared record carries `origin`: its seat, its
  seq, dense from 1 for each seat, and `seen`, the last seq of each other seat
  it had ingested. Local ids keep their rule, dense from 1 in this machine's
  order, so every reader of ids works unchanged. Machines hold the same set of
  origins in an order that respects `seen`; their local ids may differ.
- **Partitions.** `scripts/collab.py` keeps each seat's partition as a commit
  chain at `refs/agent-skills/<key>/<seat>` on the base remote, holding its
  `delivery-partition/1` document and the seat's own entries, their links by
  origin, and a `review-artifacts/` tree of the artifacts its own
  `review.recorded` entries name (`CARRIED_FILES`). It is
  pushed fast-forward only. Peers' chains are fetched by explicit refspec into
  `refs/agent-skills-peers/<key>/<seat>`, so no branch, tag or configured
  refspec changes. Each value's origin is kept beside the record, on this
  machine only.
- **Ingest.** The sync writer ingests a peer's entry once every entry its
  `seen` names is here, translating its links to local ids, and an unadmitted
  seat's only as far as its request. A value is applied when its writer may
  write it and it follows the local one; between concurrent values, the higher
  seat id wins on every machine. A removal wins over every write that does not
  follow it. `regionsSettled` and a reuse grant's decision are carried by
  origin; `meta.closing` is derived on each machine from its own
  `delivery.closed`.
- **Holds and splits.** A partition from another writer generation is held,
  journalled as `partition.held`, and ingested once both machines run the same
  one. A checkout whose push finds its seat's remote chain diverged, a copied
  checkout, is split: the chain that reached the remote first is the seat's, the
  other is kept at `refs/agent-skills-split/<key>/<seat>`, and every later write
  from that checkout is refused with `collab.seat_split`.

`collab.py serve` is the sync loop a supervisor runs: each poll it pushes this
seat's partition when the record changed and fetches and ingests its peers'.
The state tool runs each step alone, for tests and recovery; `REMOTE` is the binding's base remote:

```bash
python3 -B scripts/delivery_state.py --dir STATE collab-push --remote REMOTE
python3 -B scripts/delivery_state.py --dir STATE collab-fetch --remote REMOTE [--key KEY]
python3 -B scripts/delivery_state.py --dir STATE collab-ingest [--key KEY]
```

### Authority scopes

A shared record's authority is split into scopes: `delivery`, `queue`,
`lane:<lane>` and `plan:<section>`. Each has exactly one holder, derived from
the journal and never stored. The seat that opened the record holds every scope
until its holder passes one on with `scope.transferred`. A transfer counts only
when the scope's holder made it, and a plan section nobody holds is the
`delivery` holder's. The state tool's `holder`, `holds` and `held_sections`
read them.

- **Who writes what.** Every `delivery-state/1` field has one row in the state
  tool's field map: the scopes that may write it, or `local`, `tool` or
  `derived`. A lead or lane write on a shared record that changes a field its
  seat holds no scope to write is refused with `scope.not_held`, naming the
  holder: each lead writes its own lanes' rows and queue elements. The write
  that makes a queue element, a lane's acceptance or the `delivery` holder's
  adoption of a missed hand-off, sets its runner fields only to their starting
  values, and a re-hand-off may put them back there. The runner writes only on
  the machine whose seat holds `queue`, and `merge_queue.py serve` refuses
  anywhere else with `queue.not_held`, and stops once the queue is handed on.
  The sync writer applies a peer's value only if that seat held a scope that
  may write it when it wrote it. A field two scopes may write, such as a lane
  row's focus, goes to the write that replaced the other, and between
  concurrent writes to the higher seat id.
- **Admission.** Only the `delivery` holder admits a seat, and only its
  `seat.admitted` counts. Admitting a seat again with another `--no-approver`
  setting changes whether it approves the plan.
- **The queue's handover.** `scope give --scope queue` waits, up to `--wait`
  seconds, for the queue to be idle: no check running, no merge in progress and
  no turn holding the queue lock. Busy past that, it refuses with
  `scope.handover_busy`, naming the check or merge. Idle, holding the queue
  lock, it journals `queue.stopped` and then `scope.transferred`.
  run-delivery's `collab give --scope queue` waits first, within the same
  `--wait`, for this machine's fullHealth run to record its result, and
  keeps it in this seat's partition before the transfer, so full health runs
  once a base head across the seats.
- **Delivery's handover.** `scope give --scope delivery` here refuses with
  `scope.handover_unparked` and writes nothing: delivery moves only through
  run-delivery's `collab give --scope delivery`, which parks this machine's
  tracker and hosted publishers first.
- **Requests.** Any seat may ask for a scope with `scope.requested`. Its
  holder passes it on, or keeps it with `scope.declined`. With
  `collab.autoGrant` on, the `delivery` holder passes a requested plan section
  nobody holds to the seat that asked, and never any other scope.

```bash
python3 -B scripts/delivery_state.py --dir STATE scope give --scope SCOPE --to SEAT [--wait SECONDS]
python3 -B scripts/delivery_state.py --dir STATE scope request --scope SCOPE --reason "<why>"
python3 -B scripts/delivery_state.py --dir STATE scope decline --request ID
python3 -B scripts/delivery_state.py --dir STATE seat admit --seat SEAT [--no-approver]
```

### Which machine runs what

Every seat runs a supervisor on its own machine. It serves the live view and
`collab.py serve`, the sync loop, which pushes this seat's partition within a
poll of a local write and fetches and ingests its peers' every poll, so a write
reaches a running peer's record within two polls and one push. It serves the
queue only where its seat holds `queue`: a seat given the queue starts serving
it on its supervisor's next pass, and one that passed it on drops its exited
queue child, which is never restarted and is no blocker.

On a shared record each pass step, and the close-out's, runs by this table; on
an unshared record every step runs, as before. run-delivery's
`SHARED_STEPS` holds the same rows.

| Step | Runs on |
| --- | --- |
| `reconcile`, `assignments`, `regions`, `peers`, `target`, `grants`, `planView`, `finish`, `starts`, `publish`, `cleanupBeforeClose`, `friction`, `closeOut`, `carried`, `card` | the machine whose seat holds `delivery` |
| `fullHealth` | the machine whose seat holds `queue` |
| `lenses`, `cleanup`, `deferrals` | every machine, for the stories of the lanes its seat holds, whose checkouts and review rounds are there |
| `blockers` | every machine, journalling only blockers about its own supervisor's children |
| `laneRuns` | every machine, ending only the killed runs its own seat started, whose progress files are there |
| `peerWaits`, `laneChanges`, `needs`, `render`, `latest` | every machine, writing only files beside its own record |
| `inputs` | every machine: what its seat carries kept for its partition, and its peers' carried inputs taken in |

- **Lead commands.** `lead-assign`, `lead-own` and `lead-add-lane` need
  `delivery`, which arbitrates files and lanes, and `lead-accept` needs the
  story's lane. Elsewhere each refuses with `scope.not_held` before it writes
  anything, naming the holder's seat and label. The assignment message names
  the seat its lane reports to, whose session accepts its hand-offs.
- **Handing over delivery.** `run-delivery collab give --scope delivery --to
  SEAT [--wait SECONDS]` waits for no tracker post in flight and no hosted
  publication pending. Then, holding the tracker ledger's lock, it stops this
  machine's hosted publisher, keeps the hosted identity and the ledger's
  position (`trackerThrough`, each seat's last seq the ledger covered through)
  in this seat's partition, and journals `scope.transferred`. Busy past
  `--wait`, it refuses with `scope.handover_busy`, naming what is busy. The
  seat taking delivery writes them as its own before it publishes anything,
  and resumes the hosted session with the same identity, so the public link
  stays. Each machine that may hold delivery needs the publishing token and
  the tracker's access in its own environment.
- **Handing over a lane.** `collab give --scope lane:<lane>` refuses with
  `scope.handover_busy` while the lane has a merged or settled story whose
  checkout is still on this machine, naming it; `lead-cleanup` removes it
  first.
- **The publishers.** The tracker and hosted publishers run only on the
  machine whose seat holds `delivery`, once it has taken what the seat before
  it carried. On a shared record a tracker marker names an entry by its origin,
  `<seat>.<seq>`, and so does each ledger line, so moving `delivery` never
  posts an update twice.

Every file a supervisor step or lead command reads that lives on one machine
has one of three rules on a shared record: local, read only by that machine's
own steps; carried, by its holder's partition, which peers ingest; or
replaced, by the journal.

| Input | Rule |
| --- | --- |
| `state.json`, `journal.jsonl` | carried: the record itself, by each seat's partition |
| `state.lock`, `lane-ownership.lock`, `plan.lock`, `queue.lock`, `supervisor.lock` | local |
| flow logs `supervisor`, `prepares`, `suite`, `ship-gates`; `sessions.json`, `needs-you.json`, `parked.json`, `lane-changes.json`, `peer-waits.json`, `live.json` and `supervisor.json` with their writes' temporary `.live.json.{pid}` and `.supervisor.json.{pid}`, `snapshots`, `lane-runs`; the peer registry and the machine ledger | local |
| `flow-log` | local: the folder holding the flow logs, each by its own row here |
| `results` | local to the machine whose runner wrote them. `lead-integrate requested` reads its own machine's for passes that held only the listed files; another machine's reach it only by the queue's rows and the hand-offs in the record |
| flow logs `acceptance`, `app-checks`, `lane-starts` | carried by the lane's holder: `acceptance` keyed by subject and head, `lane-starts` by subject and the assignment it follows, `app-checks` keeping every entry. Every seat's entries are read in the order of the lane tenure each was written in, then its writer's own order |
| flow logs `{name}.peers` | local: each carried log's peers' entries as this machine took them from their partitions, with journal ids translated to its own |
| lane checkouts and `evidence_dir` | local to the lane's holder, whose partition carries `checkoutsLeft`, its lanes' merged or settled stories whose checkout is still there, and which journals each merged story's deferred findings once as `deferral.held` for the close's follow-ups |
| flow log `videos` | carried by the seat that recorded each entry, keyed by subject, clip and head; a lane's recordings never count for the close |
| flow log `tracker-marks`, and the tracker ledger | carried by `delivery`'s holder, keyed by `<seat>.<seq>` |
| flow log `full-health` | its `result` entries carried by `queue`'s holder, keyed by head; a rerun replaced by a `fullhealth.rerun` entry naming the result it reruns; `note_posture`'s dedupe replaced by the record's `posture.changed` and `fullhealth.skipped` entries |
| `closed.json` | local to the closer, whose partition carries the closing entry's origin once its archive lands; a peer counts the delivery closed only then |
| `evidence-page.json`, `evidence-notes.json` | written only by `delivery`'s holder, which carries the notes when it passes delivery on; the seat taking it sets its own earlier page and merged-base recordings aside |
| `friction.md` | carried by `delivery`'s holder |
| `friction-default.md` | local to `delivery`'s holder: the "What was hard" section the friction stub last wrote from the record. A seat taking delivery has none, so it keeps the carried section as written |
| `full-health.lock`, `full-health.give`, `full-health.log`, `supervisor.blockers.json`, `supervisor.jsonl`, `supervisor.live.log`, `supervisor.log`, `supervisor.{name}.log`, `supervisor.restart`, `supervisor.stop`, `wait.json`, `lead-wait.json`, `lead-woke.json`, `wakes.jsonl`, `wakes.read` | local |
| `assignments/{key}.md` | local to `delivery`'s holder, whose `assignments` step writes a queued assignment's message there when it gives it; the record's `lane.assigned` entry, which answers the `assignment.queued` one, is what reaches peers |
| flow log `resolutions` | carried by the resolving seat, keyed by the resolved entry's origin |
| flow log `targets`, `target-quiet.json`, `target-settle.lock` | local to `delivery`'s holder, whose `target` step alone reads them and who alone sets the window; a settle and a delivery handover hold the lock in turn, so the handover carries every settle made before it and none follows it; what it settles reaches peers as the record's `target.settled` entries. Passing delivery on carries the window and, for each target peer, the head of the last merge it settled: the seat taking it marks the merge its own reading of that peer's journal gives the head, and starts its quiet window at the take |
| flow log `finish` | replaced: by the record's `finish.met` entries, whatever their origin |
| flow log `peers` | local to `delivery`'s holder, how far it has read each peer; the record's `peer.merged` entries, whatever their origin, stop a merge being journalled twice |
| flow log `plan-changes`, `plan.json` | carried by `delivery`'s holder, whose built `plan.json` other seats use |
| `hosted-identity.json`, `hosted-status.json`, `hosted-owner.json`, `hosted-starting.json`, `hosted-retry.json`, `hosted-terminal.json` | carried by `delivery`'s holder: the identity; the owner, status, retry and terminal files are rebuilt by the publisher of the seat taking delivery |
| `card.json` | local: the last member card this machine pushed (`{key}.card.json` beside the flow logs, a preview's in its folder), kept so an unchanged card pushes nothing; the card itself is on the member's remote, where every machine reads it |
| `program-membership.json` | local: what the program's hub, as last built, says of this delivery's own line (`{key}.program-membership.json` beside the flow logs), kept by the card step so its "Needs you" item is kept or cleared; the hub itself is rebuilt from every member's remote |

No reader orders entries written on different machines by their `at`: a
tracker position is carried by origin, never by time.
