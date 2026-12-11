---
title: Close a delivery cleanly, and keep the lead's wait heard - Plan
type: feat
date: 2026-12-08
topic: close-and-wait
reviewSlug: delivery-commands-close-and-wait
execution: code
status: approved
approved: 2026-12-10
---

# Close a delivery cleanly, and keep the lead's wait heard - Plan

## Goal

A delivery closes without waiting on the tracker and without leaving a checkout, a branch or a duplicate follow-up
behind. A blocker on a subject that isn't a ticket reaches the epic. The lead starts its wait once and it keeps
listening, and a wake nobody read holds the lead's stop.

This is epic 8 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4118.
Its stories are V26-3806, V26-3437, V26-3762, V26-3615 and V26-3646.

## How it works today

These facts were read from main at `e7ab22a3`. Every function is in `skills/run-delivery/scripts/run_delivery.py`
unless another file is named.

**The close and the tracker (V26-3806).** The close waits on the tracker publisher in three places, as the item says.

- `tracker_publisher.needs_you` (`skills/run-delivery/scripts/tracker_publisher.py`) lists a lagging ledger as one
  item with `holding: True`. `tracker_item` gives it the kind `trackerLag` and the source `tracker publisher`.
  `close_holds` adds every holding item to what holds the close. `clears_by_itself` and `finishing_command` treat that
  item as one a resumed supervisor clears.
- `followups_step` journals a `followup.filed` for each deferred finding and each repo gap, and writes the follow-up
  into the record. Under a publisher it then returns not done while a marked entry is missing from the ledger.
- `closed_step` journals `delivery.closed`, then returns not done while `tracker_owed` names an entry the ledger
  doesn't cover.
- `close_out` runs those steps in order and stops at the first that is not done, so the archive never starts.
- `lead_close` already does not wait: it puts what `tracker_owed` names in its `left:` lines and archives.
- The delivery views already draw a holding `trackerLag` as not holding (`NEEDS_QUIET` in
  `skills/delivery-views/scripts/render.py`).
- The archive (`archive_delivery`) holds the record's folder, with the ledger `tracker-published.jsonl` in it, and the
  flow log, with the marks in it. The publisher's `main` takes `--state-dir` and reads the flow log beside it, so the
  archive already has the layout a publisher run needs. No command runs the publisher against an archive.
- A post is made once by two guards: the ledger, and the marker each comment, move and follow-up carries on the
  tracker (`marker`, `followup_label`), which `Publisher.publish` and `Publisher.followup` look for before they post.
- The messaging channel, new on main, already holds nothing. `messaging_needs` lists each post the messaging loop
  could not make as a `messagingLedger` item that does not hold, and no close-out step waits on its ledger
  (`messaging.jsonl` in the record). It has no command that posts from an archive.
- `tests/test_run_delivery_tracker.py` asserts the lag item holds:
  `test_a_refused_token_raises_needs_you_until_it_is_fixed`, and the transient rows of
  `LinearPublisherTests.test_each_failure_class_has_its_publisher_outcome`.

**A blocker's subject (V26-3437).** `Publisher.decide` reads where a kind posts from the registry of kinds
(`skills/orchestrate-work/references/journal-kinds.json`). Six kinds post on `ticket-or-epic`: `blocker.recorded`,
`blocker.resolved`, `decision.recorded`, `check.retried`, `lease.granted` and `lease.released`. For these, `decide`
takes the entry's subject as the ticket whenever the entry has one, and the epic only when it has none. A subject
that is a finish line's id is posted to as a ticket. The adapter refuses it, `Publisher.run` writes a `failed` ledger
line, and "Needs you" shows "Tracker update for journal entry N was refused". Nothing is posted anywhere.
`lead_block` and `lead_decide` pass `--subject` through unchecked, beside the `--because` causes they now take. The
state tool does not check it either. The kinds main added since (`question.asked`, `question.answered`,
`message.received`, `message.sent`, `review.granted`) post on no tracker or on `ticket` only, and each kind gained a
`messaging` member; the six `ticket-or-epic` kinds are unchanged. The source the item cites,
`docs/delivery/v26-3306-friction.md`, is not in the repository.

**What a close leaves (V26-3762).**

- `clean_story` removes a merged story's lane checkout and local branch, and its remote branch only when
  `cleanup.deleteRemoteBranches` is true in `.agents/run-delivery.json` and no change request is open from it. It
  finds them by the delivery file's patterns, not by a record of what was made.
- `retire_lead` (`lead-retire`, which `lead_close` runs last) removes the lead's checkout once the archive holds the
  record. It deletes the local base branch when the remote holds the same tip. It never deletes a remote branch.
- `lead_close` also removes the runner's checkouts under the work folder and the ship checkout.
- Nothing removes the integration base branch, locally once the lead's checkout keeps it or on the remote.
- `integration_checkout` (`lead-setup --integration`, which epic 1 gave `--stacked-on` and `--merge`) makes the
  integration branch with the lead's checkout when neither the local nor the remote branch exists, makes only the
  local branch tracking the remote one when only the remote exists, and adopts an existing local branch. A
  `--stacked-on` branch is another epic's candidate, which the delivery file records as `stackedOn`.
- No command makes the integration review's branch. Epic 4's `lead-integrate review-prepare` runs the review in the
  lead's checkout at its clean head, and gives each lens a checkout at
  `<lead checkout>/<work folder>/lens/<key>-integration-<lens>` (`lens_checkout`), which `review-reduce` removes once
  the review is aligned or bounded. One left by a review that stopped unresolved sits inside the lead's checkout, so
  `retire_lead` keeps the lead's checkout for it; `lead_close`'s sweep covers only the binding's `workRoot`, which is
  one folder below. The orchestration guide still tells the lead to make an integration-review branch by hand
  ("Reviewing an integration base for the default branch"). Nothing removes it.
- No command makes the plan's branch for a plan nobody shares. `plan_branch` only names it. Nothing removes it.
- `adopt_plan_review` moves the plan's review store into `.orchestration/review/<key>/plan` and leaves
  `adopted.json` in `.orchestration/plan-review/<slug>/`, naming the delivery. `archive_plan_review` copies the store
  into the archive. Nothing removes either folder.
- There is no ledger of what a delivery made. The nearest things are the registry entry
  `<git-common-dir>/agent-skills/deliveries/<key>.json` (`register_delivery`) and plan-sync's record of its own pushes
  (`pushed_record` in `skills/run-delivery/scripts/plan_sync.py`).
- `followups_step` files one follow-up for every finding `deferred_findings` (or `held_deferrals`, on a shared record)
  still holds deferred. A lead's decision to carry a finding into a later story is prose in a `decision.recorded`, so
  the step cannot see it.
- **Half done: the close-out reason.** The close-out summary (`record_focused`), `closed.json`
  (`closed_full_health`) and the plan chapter's close-out line already name the posture and the source it was
  declared on. The `fullhealth.skipped` entry's words, which the tracker post on the epic and the journal views use,
  are only "At <head>. <reason>". That is where a standing posture's old reason reads as this delivery's.

**The lead's wait (V26-3615).** `lead_wait` starts `delivery_state.py wait` once and passes its arguments through.
`hold_lease` keeps `<state>/lead-wait.json` while that one wait runs, rewriting it every 60 seconds, and removes it
when the wait ends. The wait ends on the first event, pressure, long claim wait or its timeout (`WAIT_TIMEOUT_SECONDS`,
30 minutes), with `restart` arguments in its result. `listener_lines`, `lead_wait_command` and `last_restart` print the
next wait to start from that result. Since operator messaging landed, `message.received` is one of the kinds a wait
ends on (`WAIT_KINDS` in `skills/orchestrate-work/scripts/delivery_state.py`), so an operator's reply in the channel
wakes the lead. `main` lifts `--delivery` out of `lead-wait`'s arguments and passes the rest to the wait. A held load
or disk signal is marked seen in `restart`, and wakes the lead again only once it has cleared 10% inside its limit
and returned.

**A wait nobody hears (V26-3646).** `lead_listener` counts a lease live while its pid is alive and it is under 180
seconds old. The lease holds `pid`, `startedAt`, `updatedAt`, `after` and `checkout`. `missing_listener` and
`lead_may_stop` ask only whether a lease is live. Nothing records which session started the wait, whether that
session can still be told, or whether the last wake was read. `record_session` already writes the host's session id
(`SESSION_VARIABLE`) into `sessions.json` when the host exports one. The messaging loop reads the lease on its own:
`lease_live` in `skills/run-delivery/scripts/messaging.py` keeps a copy of the same rule and constants, and decides
from it when the lead "isn't listening" and the loop sends its one automatic `not-listening` reply. "Needs you"
already lists each `message.received` no answer, reply or decision names as an `unansweredMessage` item that does not
hold. `process_started` and `same_group` already tell a reused pid apart for the supervisor's full-health run.

## Scope

**V26-3806: the close never waits on tracker posts.**

- The lagging-ledger item in "Needs you" stops holding. It keeps its kind, source and words, and names the unposted
  entries and the publisher's last error.
- `followups_step` is done once the follow-ups are in the record. Its line names the ones the tracker has not filed.
- `closed_step` journals `delivery.closed` and goes on.
- Both close paths write what the tracker lacked at the close into `closed.json`, into a copy of it in the archive,
  and into the archived friction note, with the command that posts it.
- A new command, `tracker-retry --archive PATH`, runs the publisher against an archived record (decision 1).
- Out: what the publisher posts and how; the V26-3805 fix.

**V26-3437: a blocker on a subject that isn't a ticket.**

- An entry of a `ticket-or-epic` kind whose subject is not a work item of the record posts on the epic, and the post
  names the subject (decision 2).
- `lead-block` and `lead-decide` say where the update will go when the subject is not a work item.
- Out: the state tool's `journal`; kinds that post on `ticket` only.

**V26-3762: nothing left behind.**

- A resource ledger records each checkout and branch the delivery makes, as it is made (decision 3), the integration
  review's lens checkouts included, which epic 4 added since this plan was drafted.
- `lead-retire` removes what the ledger lists once that is safe, and lists the rest with the command that removes it.
- The close removes the local review store and the plan-review store's pointer once the archive holds them.
- A deferred finding the lead carried into a later story, which merged, is not filed. The friction note lists it.
- The `fullhealth.skipped` entry's words name the posture and its source.
- Out: the Docker VM the item mentions; any change to which stories `clean_story` counts as merged.

**V26-3615 and V26-3646: one listener, and a wake that is read.** Designed together (decisions 5 to 8).

- `lead-wait --follow` keeps one process and one lease across wakes and timeouts. Each wake goes into a wake log and
  one line on its output. The one-shot form stays.
- A new command, `lead-wake`, shows the wakes not yet read and marks them read.
- The lease also records the session and the process that started the listener.
- `lead.may-stop` holds a stop when the listener cannot reach this session, or when a wake is unread. The status line
  and "Needs you" say the same, and the messaging loop's own reading of the lease agrees.

## Decisions recorded here

Each is proposed, the operator's to rule on at approval, unless it says the operator or the lead already ruled.

1. **Unposted entries are listed in `closed.json`, and posted from the archive by `tracker-retry --archive PATH`.**
   Proposed. The close adds one member, `tracker`, to `closed.json`: the journal ids the ledger did not cover at the
   close, the follow-up ids not yet filed, and the publisher's last error. The same object is written into the archive
   as `closed.json`, where today it arrives only at `lead-retire`. The journal and `state.json` do not change. The
   command is named after `hosted-retry --archive`, which does the same for the hosted view. It needs no lead
   checkout: it reads the archive, and the tracker settings of the checkout it runs in. Why not a list in the journal:
   an entry journalled after the archive is one the archive lacks, which `retire_lead` refuses on.
2. **A subject that is not a work item posts on the epic, naming the subject.** Proposed, settling V26-3437's
   either-or. A subject is a ticket when it is the epic or a story the record holds in `planned` or `queue`. Anything
   else, a finish line's id included, posts on the epic with one added line naming the subject. Refusing up front was
   the other option. It is turned down because the supervisor and `lead-block` journal blockers to hold the close, and
   a refusal there would lose the blocker to protect a mirror. This agrees with V26-3806: a post never holds or
   refuses the work. The rule covers all six `ticket-or-epic` kinds, so a `blocker.resolved` follows its blocker.
3. **The resource ledger is a file beside the repository, not part of the record.** Proposed. It is
   `<git-common-dir>/agent-skills/resources/<key>.jsonl`, beside the registry of deliveries. Reasons: the lead's
   checkout and the integration branch are made by `lead-setup`, before a record exists; the ledger must outlive the
   lead's checkout, which holds the record; and every checkout of the repository on the machine must reach it. It is
   local to the machine, as the checkouts are. On a shared record each seat removes what its own machine recorded.
4. **A branch or checkout the lead made by hand is recorded with `lead-made`.** Proposed, name included.
   `lead-made (--branch NAME | --checkout PATH) --why TEXT` writes a ledger line for the integration review's branch
   and checkout and for the plan's branch, which no command makes today. It refuses the base, the integration target,
   the default branch, the main checkout, the `stackedOn` branch the delivery file records, and anything another
   delivery's ledger lists. Without a ledger line the
   close deletes nothing: it lists the branch and the command.
5. **Remote branches are deleted only where the configuration already allows it.** Proposed.
   `cleanup.deleteRemoteBranches` governs every remote branch the close deletes, not only a story's. Where it is not
   true the close lists each remote branch with its delete command. No new key.
6. **A carried finding is two optional facts on `decision.recorded`.** Proposed. `lead-decide --subject STORY
   --carries FINDING --into KEY` journals the decision with `carries` and `into`. No new kind: it is the lead's
   decision, and it posts as decisions do. This changes a journal kind's data, so the epic goes out as a candidate.
7. **The long-lived listener is `lead-wait --follow`, not a lease the supervisor keeps.** Proposed, settling
   V26-3615's either-or. The supervisor has no way to tell the lead's session anything. A wake has to come from a
   process the session started and can still read. A supervisor-kept lease would read as "listening" exactly when
   nobody is, which is V26-3646's failure.
8. **How a wake reaches the host: one line on the listener's output, and a wake log.** Proposed. Each wake is one
   line of JSON on standard output, naming the wake's number, what woke it and the wake log. A host that passes a
   running background command's lines to its session hears each wake as it happens. A host that only tells the
   session when a background command ends keeps the one-shot form. Whether each supported host does the first is not
   proven in this repository: see Risks.
9. **V26-3646 takes all three options, as one rule.** Proposed. The lease says who listens: its pid, the process that
   started it, with that process's start time so a reused pid is told apart, and the host's session id. A lease
   counts as listening for a session only while that listener can still reach it. A wake is unread until
   `lead-wake` shows it.
   - *Detached* (option 1): a listener whose starting process is gone ends itself and removes its lease, and
     `lead.may-stop` treats a live lease whose starting process is gone as no listener. A detached wait cannot be
     refused at its start, because its shell is still alive then; nobody would read the refusal either. This is the
     case seen in this repository's own deliveries: a lead that started the wait with a shell `&` inside its command
     never heard it wake. The command the host tracked was the shell, which ended at once, and the wait ran on with
     nobody to tell.
   - *Session* (option 2): where the host names its sessions, a lease another session started is no listener for
     this one.
   - *Unread* (option 3): a wake nobody read holds the stop and shows in the status line and "Needs you".
   This does not conflict with decision 7, because no lease is kept by a process outside a session.
10. **Only `lead-wake` reads a wake.** Proposed. Reading `<delivery>.wait.json` by hand no longer counts. `lead-wake`
    prints each unread wake and, for a one-shot wait, the exact `lead-wait` to start next.
11. **An unread wake is shown under the existing `listener` kind.** Proposed. It adds one template to the `listening`
    table in `wait-words.json`, whose text is chosen today by the count of lanes, not a "Needs you" kind, so no view
    changes. It stands apart from `unansweredMessage`: reading a wake that an operator's message caused does not
    answer the message, which stays listed until a reply, an answer or a decision names it.
12. **Order.** Proposed. V26-3806 goes first in the close lane: it comes from the operator's ruling of 2026-11-24 that
    a close never waits on tracker posts, and the other two build on that close. V26-3437 follows it, since both edit
    `tracker_publisher.py`. V26-3762 is last: it rewrites the close-out's `followups_step` again and its removal step.

The lead's rulings of 2026-12-09 and 2026-12-10, under the operator's standing delegation of judgement calls for this
program:

13. **`--follow` is used only on a host whose transcript proves it, and the proof comes first.** The lead's ruling of
    2026-12-09. Lane 2 records the in-host proof before it builds the `parent` rule or prints any `--follow` advice:
    a transcript, kept in V26-3615's evidence, in which this repository's host runs `lead-wait --follow` as its own
    background command and shows (a) a wake line reaching the session while the command runs, and (b) the process
    that started the listener, the one the lease records as `parent`, still alive after the start. The skill's text
    names no host. The printed `--follow` advice appears only on a proven host: lane 2 adds it once the proof is
    recorded, and prints it only where that host runs the command, which it tells by `SESSION_VARIABLE`. Only the
    printed default may wait: the command the tools print stays the one-shot form. If (a) fails, `--follow` has no
    reader, and the story stops and returns to the operator (see Risks).
14. **If the proof's (b) fails, the `parent` rule is dropped inside this epic.** The lead's ruling of 2026-12-09. The
    lead records it with `lead-decide`, and the plan and tracker items lose exactly these: the "ending the process
    that started it" clause of finish line 7; the parent clause of V26-3615 c3, and its scenario 6; V26-3646 c1, and
    its scenarios 1 and 13; and the parent row of `messaging.lease_live`. V26-3646 then rests on the session and
    unread rules, which still catch a wake nobody read, and its remaining criteria are c2 to c5. A `--follow`
    listener whose session is gone is then ended by the next lead session's `lead-wait`, which replaces a live
    listener of another known session (V26-3646's "Replacing another session's listener").
15. **A wake caused only by pressure still holds the stop.** One `lead-wake` reads a run of them. When the wait wakes
    on pressure stays out of scope: it is the state tool's rule, and V26-3952's subject.
16. **Replacing another session's listener belongs to V26-3646, where `session` enters the lease.** The lead's ruling
    of 2026-12-10, under the operator's standing delegation. V26-3615 keeps the plain one-listener refusal: a second
    `lead-wait` that finds another process's live lease refuses, naming its pid. V26-3646 adds the replace rule and
    its rows, with the listener's own start time, `pidStarted`, that the rule checks before it signals.

## Out of scope

- The V26-3805 publisher fix, and what the publisher posts and how.
- The lead's stop hook beyond the listener check: V26-3635 and V26-4032. Waking the lead for load: V26-3952. A lane
  working on an unstarted story: V26-4031. The program plan leaves these out.
- A command that makes the integration review's branch. Epic 4's `lead-integrate` review commands, now on main,
  review in the lead's checkout and make no branch; this plan only records and removes what they leave.
- A supervisor that posts a closed delivery's entries on its own. `tracker-retry` is run by hand.
- A retry from the archive for the messaging channel. Its posts already hold nothing.
- When a wait wakes on machine pressure. That is the state tool's rule (and V26-3952's subject); `--follow` carries
  whatever the wait decides.
- A new binding key, a new key in `.agents/run-delivery.json`, a new journal kind, a new test module or a new script.
- The state tool's `wait`: `--follow` is built around it, in `lead-wait`.
- Windows.

## Finish line

All of these hold on the integration candidate.

1. With a tracker that refuses every call, a fixture delivery whose other holds are clear closes, archives and stops
   its supervisor. Its close-out summary, `closed.json` and the archive's `closed.json` list the unposted journal ids
   and unfiled follow-ups.
2. `tracker-retry --archive` against that archive, with the tracker answering, posts each listed entry once and files
   each follow-up once. A second run posts nothing.
3. With a healthy tracker, the same close posts what it posts today and lists nothing.
4. A `blocker.recorded` on a finish line's id produces one comment on the epic that names the id, and no `failed`
   ledger line.
5. After `lead-close` on a landed integration fixture, `git worktree list` shows the main checkout alone, and no
   branch the ledger listed remains locally. With `cleanup.deleteRemoteBranches` true, none remains on the remote.
   A branch the ledger does not list is still there.
6. A finding carried into a merged story files no follow-up, and the archived friction note names it and the story.
7. One `lead-wait --follow` keeps its lease live across three events and a simulated 31 minutes, and writes three
   wakes. Stopping it, or ending the process that started it, removes the lease.
8. `lead.may-stop` under `enforce` blocks while a wake is unread, and allows after `lead-wake`.
9. V26-3615's evidence holds the in-host transcript decision 13 asks for, recorded before the `parent` rule was built
   or any `--follow` advice printed: a wake line reaching the session while `lead-wait --follow` ran as the host's own
   background command, and the recorded `parent` alive after the start. Where (b) failed, decision 14's removals are
   made and recorded instead.
10. The full local suite passes on macOS with Python 3.11 inside `tests/suite-budget.json`.
11. Catalog, profiles and provenance are current for `run-delivery` and `orchestrate-work`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3806 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/scripts/tracker_publisher.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py`, `docs/solutions/` |
| 1 | 2 | V26-3615 | `tests/test_lead_wait.py` |
| 2 | 1 | V26-3437 | `skills/orchestrate-work/references/journal-kinds.json`, `tests/test_journal_kinds.py` |
| 2 | 2 | V26-3646 | `skills/orchestrate-work/references/wait-words.json`, `skills/run-delivery/scripts/messaging.py`, `tests/test_waits.py`, `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_messaging.py` |
| 3 | 1 | V26-3762 | `tests/test_run_delivery_finish.py`, `tests/test_run_delivery_compounding.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json` |

Lane 1 is the close. Lane 2 is the wait. The two lanes change different functions of `run_delivery.py` and different
sections of three documents, which lane 1 owns as whole files. Lane 2 works in them through regions the lead grants at
assignment: see Shared resources. Every story refreshes `catalog.json`, the selected `profiles/` and
`provenance.lock.json` for the skills it changes. Every path in the table exists at `e7ab22a3`. The only new files
in the tree are `docs/solutions/` notes; the resource ledger, the wake log and its read mark are local files outside
it.

## Stories

### V26-3806. The close never waits on tracker posts

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/tracker_publisher.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py` and
`docs/solutions/`.

Capture today's close with a healthy publisher first, as the item says, then remove the three waits.

- **Needs you.** `tracker_publisher.needs_you` returns the lag item not holding, with a mark that tells it from a
  ledger line, since `tracker_item` tells the two apart by `holding` today. The item keeps the kind `trackerLag` and
  the source `tracker publisher`. `clears_by_itself` and `finishing_command` lose the case they kept for it.
- **Follow-ups.** `followups_step` returns done once every follow-up is in the record. Under a publisher its line
  says how many are filed and names the journal entries not filed yet.
- **The closing entry.** `closed_step` journals `delivery.closed`, renders and returns done.
- **The lists.** `archive_step` and `lead_close` write `tracker` into `closed.json` (decision 1) and the same
  `closed.json` into the archive. `archived_stub` lists the unposted entries and unfiled follow-ups under "What the
  close-out left to you", with the `tracker-retry` command. With nothing unposted, `tracker` is absent and nothing is
  listed.
- **`tracker-retry --archive PATH`.** New. It finds the archived record as `view --archive` does (`archived_record`),
  shows it, and runs `tracker_publisher`'s publisher over it with the archive's own ledger, marks and delivery key.
  It prints what it posted, what the tracker already had, and what still fails. It exits non-zero while an entry is
  unposted. On a shared record it runs only where the archive's seat held delivery, as the live publisher does.
- **Twice is once.** The archive's ledger can be behind the tracker: `lead-close` renders after it archives, and a
  render runs the publisher on the live record. The markers on the tracker cover that. A comment whose marker is
  there is written to the archive's ledger as found, not posted, and a follow-up whose label is there is found.
- **Documents.** The `lead-close` and `lead-run` rows of `SKILL.md`, the tracker section of `config.md` and the
  guide's close-out section stop saying the close waits for the tracker, and name `tracker-retry`.
- **Compounding.** One note in `docs/solutions/`: mirrors (the tracker, the hosted view, the messaging channel) never
  hold a close; only proof does. No note there covers it yet.

Pins to re-derive in this change:
- `SupervisorTrackerTests` in `tests/test_run_delivery_supervisor.py`:
  `test_a_failing_publisher_holds_the_close_and_the_fake_jira_gets_delivery_closed_once_it_clears`,
  `test_a_follow_up_whose_filing_fails_once_holds_the_close_and_is_filed_once` and
  `test_the_close_waits_until_the_publisher_has_posted_delivery_closed` each assert a wait this story removes. Each
  becomes its opposite in place, so the class starts no more supervisors than it does now.
- `CloseStoppedPartwayTests` in the same module asserts close-out lines that start "waiting for the tracker
  publisher", a list that holds the close on the publisher, and `lead-close`'s "the tracker hasn't had every update".
- `test_every_command_the_guide_names_exists` in `tests/test_run_delivery.py` reads the commands table: the new row
  and the new command land together.
- In `tests/test_run_delivery_tracker.py`, `test_a_refused_token_raises_needs_you_until_it_is_fixed` and the
  transient rows of `LinearPublisherTests.test_each_failure_class_has_its_publisher_outcome` assert the lag item
  holds. They keep the item and assert it does not hold.
- The lag sentence is unchanged, so `tests/test_collab_colead_runtime.py`, which reads only the items' text, stays as
  it is. `tests/test_waits.py` and the delivery views' fixtures and page tests, which hold a holding `trackerLag`,
  stay too. They now stand for a record an older supervisor wrote, which `NEEDS_QUIET` still serves.
Acceptance criteria: as written under Tracker changes before setup.

Test scenarios:
1. A healthy publisher: the close posts as today, and `closed.json` has no `tracker`. Written first, green before and
   after.
2. A tracker that refuses every call: the supervisor closes, archives and stops; "Needs you" showed the lag not
   holding; the summary, both `closed.json` files and the archived friction note list the entries.
3. A follow-up whose filing fails: the close does not wait, and the follow-up is listed as unfiled.
4. `tracker-retry --archive` with the tracker answering: each listed entry posts once and each follow-up is filed
   once; a second run posts nothing and exits 0.
5. The archive's ledger behind the tracker: an entry whose marker the tracker already has is not posted again.
6. `tracker-retry --archive` with the tracker still refusing: nothing is written as posted, and it exits non-zero.
7. Interrupted: a retry stopped between the tracker's answer and the ledger line posts nothing twice on the next
   run. The publisher's `crash_seam` and the markers already give this; one row holds it for an archive.
8. `tracker-retry --archive` on a folder with no record, or with two: refused, naming the folder.
9. A manual tracker (`mode` other than `publisher`): the close and its lists are unchanged.
10. A shared record's archive whose seat did not hold delivery: `tracker-retry --archive` posts nothing and says so.

### V26-3437. Post a blocker whose subject isn't a ticket to the delivery's epic, not nowhere

Lane 1, tier 2, after V26-3806. Test-first. Files: `skills/run-delivery/scripts/tracker_publisher.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery_tracker.py` and
`tests/test_journal_kinds.py`.

`Publisher.decide` applies decision 2. The publisher already holds the record's work items (`Publisher.held`) and
the epic. For a `ticket-or-epic` kind whose subject is neither, the ticket is the epic, and the post gains one line:
that it is about the named subject, which is not a ticket of this delivery. With no epic either, the entry is skipped
with its reason, as an entry with no subject is today.

`lead_block` and `lead_decide` print, when `--subject` is not a work item, that the update will post on the epic and
name it. Nothing is refused.

The registry's tracker instruction for the six kinds, and the same sentence in the guide's tracker table, say the
epic also takes a subject that is not a ticket. `tests/test_journal_kinds.py` pins that the instruction agrees with
where a kind posts, and the guide's table must match the registry: both move in this change.

Acceptance criteria: as written under Tracker changes before setup.

Test scenarios:
1. A `blocker.recorded` whose subject is a finish line's id: one comment on the epic, naming the id; the ledger line
   is `comment`, not `failed`; "Needs you" shows no refused update.
2. Its `blocker.resolved`: posts on the epic too.
3. A blocker whose subject is a story of the record: posts on that story's ticket, as today.
4. A blocker with no subject: posts on the epic, as today, with no added line. A blocker whose subject is the epic's
   key: on the epic, with no added line.
5. A `decision.recorded` on a subject that is not a work item: on the epic, naming it.
6. No epic and a subject that is not a work item: skipped with a reason, never `failed`.
7. Replayed: a second publisher run posts nothing, by the same marker.
8. `lead-block --subject main-pr` prints where the update will go; `lead-block --subject <a story>` prints nothing
   new.

The scenarios are rows in `Scenarios` in `tests/test_run_delivery_tracker.py`, which runs each against the fake
trackers the class already starts.

### V26-3762. Close an integration delivery without leaving its checkouts, branches or already-carried follow-ups behind

Lane 1, tier 3, after V26-3806 and V26-3437. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/references/adopting.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_finish.py`,
`tests/test_run_delivery_compounding.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`,
`tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json` and `docs/solutions/`.

**The ledger (decision 3).** One line per resource: what it is (a checkout, a local branch or a remote branch), its
path or name, the command that made it and when. A removal is a line too. The command that makes a resource writes
its line at that moment, and only for what it made: a branch that already existed is not recorded.

| Made by | Recorded |
| --- | --- |
| `lead-setup --integration` (`integration_checkout`) | the lead's checkout; the integration branch, when it made it, from the start or tracking the remote; never a `--stacked-on` branch |
| `lead-push` | the integration branch on the remote, when the push made it |
| `lead-integrate review-prepare` | each lens checkout it makes; `review-reduce` writes the removal line when it removes one |
| `lane-start` | the lane's checkout; the story's branch, when it made it |
| the lane's push (`push`, `open-pr`) | the story's branch on the remote, when the push made it |
| `ship` | the ship checkout and branch |
| `lead-made` (decision 4) | a branch or checkout the lead made by hand |

A delivery started before this release has no ledger. For its stories `clean_story` works as it does today, by the
delivery file's patterns, and `retire_lead` still removes the lead's checkout. Its other branches are listed with
their commands and not deleted. This is the only fallback, and the close says it is using it.

**Removal.** `lead-retire` does it, so `lead-close` does it last, and the supervisor's own close leaves it to
`lead-retire` as it leaves the lead's checkout today. For each ledger line still standing:

- **A checkout** goes by its recorded path, when it is a worktree of this repository, holds no change and no
  untracked file, has no other checkout inside it, has its head on a remote branch or merged, and no process works
  inside it (`cwd_holders`). A lens checkout is a detached copy of a reviewed head and holds nothing to keep: it goes
  when it holds no change and no process works inside it, before the checkout it sits in. The lead's checkout goes
  after every other checkout, under the rules `retire_lead` has now.
- **The order** is other checkouts, then the lead's checkout, then local branches, then remote branches. A local
  branch a checkout still has checked out cannot be deleted, and the lead's checkout's pushed-head test
  (`git branch -r --contains`, kept from `retire_lead`) needs the remote branches still standing.
- **A local branch** goes when its tip is merged into the integration target, or into a branch that was, or its
  recorded change request is merged with the tip at or below the merged head, as `squash_merged` judges a story.
  If epic 3's `landedSha` has landed by then, a story's branch is judged as the queue's other readers judge it then.
- **A remote branch** goes under the same test, when `cleanup.deleteRemoteBranches` is true and no change request is
  open from it (decision 5).
- **Not yet.** Before the change request into the target has landed (`integration.landed`, or the target holding the
  base's tip), the integration and review branches are not merged, so they stay and are listed. The ledger stays
  with them. `lead-retire --delivery KEY`, run later from the main checkout, finishes from the ledger alone: it needs
  git, the forge and the ledger, not the record.
- **Left.** Whatever it could not remove is printed as a `left:` line with why and the exact command, and written
  into the archived friction note. The ledger is copied into the archive, and removed once nothing in it stands.

**Stores.** Once the archive is written, the close removes `.orchestration/review/<key>/` in the main checkout and
`.orchestration/plan-review/<slug>/` when its `adopted.json` names this delivery. Each file is compared with the
archive's copy first. A file the archive lacks, or holds differently, keeps its folder, and the close names it. A
lens checkout left in a store is removed as a worktree first, when it holds no change. `archive_delivery` copies
only the record, the flow log, the evidence and the plan review today, so it also copies the integration review's
store, `review/<key>/integration`, without its lens checkouts, as `archive_plan_review` does for the plan review.

**Carried findings (decision 6).** `lead-decide --subject STORY --carries FINDING --into KEY` refuses a finding the
story's review does not hold deferred and a KEY that is not a story of the delivery. `followups_step` leaves out a
deferred finding that such a decision carries into a story that has merged. A finding carried into a story that was
removed, or is still in the record but not merged, is filed as today. `write_friction_stub` gains a generated
section, "Carried, not filed", naming each finding and its story. Under `noDeferrals` nothing changes: a finding
still deferred at merge is a breach.

**The close-out reason.** The `fullhealth.skipped` words in `journal-kinds.json` say the run was skipped under the
named posture, declared on the named source, and give the reason as that declaration's. The entry's facts already
hold all three. No other reader changes.

**Documents.** The `lead-retire`, `lead-close`, `lead-cleanup` and `lead-decide` rows of `SKILL.md`, a `lead-made`
row, `cleanup.deleteRemoteBranches` in `config.md` (its comment there names only a merged story's branch), the guide's
"Reviewing an integration base for the default branch" (record the review branch with `lead-made` when it is made),
and its close-out section.

Pins to re-derive in this change:
- `test_every_command_the_guide_names_exists`: the `lead-made` row and command land together.
- `tests/test_journal_kinds.py` holds a table row for `decision.recorded` and `fullhealth.skipped`, and checks that
  the vectors in `tests/fixtures/journal-kinds/vectors.json` reach every part of each kind's words, so the new words
  need vectors there; `tests/test_journal_shape.py` holds each writer's facts. All three move with the registry.
- The friction note's sections are listed in `GENERATED`; `tests/test_run_delivery_compounding.py` and
  `tests/test_run_delivery_gaps.py` read the note. A new generated section must still end what the lead wrote.
- `RunDeliveryLeadWorktreeTests` in `tests/test_run_delivery.py` pins what `lead-retire` prints and keeps.
- Corpus pins on the `lead-retire` and `lead-close` rows' wording.

Acceptance criteria: as written under Tracker changes before setup.

Test scenarios:
1. An integration fixture whose change request has landed: `lead-close` leaves the main checkout alone in
   `git worktree list`, and no ledger branch locally; with `deleteRemoteBranches` true, none on the remote.
2. `deleteRemoteBranches` not true: each remote branch is listed with its delete command, and none is deleted.
3. A branch of the same naming pattern that no command recorded: still there, and listed with its command.
4. `lead-made --branch` for a hand-made review branch, then the close: the branch goes. `lead-made --checkout` for a
   hand-made review checkout, then the close: the checkout goes. `lead-made` naming the base, the target, the default
   branch, the main checkout, the `stackedOn` branch, or another delivery's branch: refused.
5. A checkout with an uncommitted file, a process working inside it, or a checkout nested in it: kept, each named. A
   ledger checkout on a detached head with a local commit that is neither pushed nor merged: kept, and named with the
   reason. A ledger checkout path that is no longer a worktree of this repository (an ordinary directory at that
   path): kept and named, and nothing under it is deleted.
6. A branch whose tip is past the merged head: kept, named.
7. Not landed yet: the integration and review branches stay and are listed; after the landing, `lead-retire` from the
   main checkout removes them from the ledger alone.
8. Interrupted: `lead-retire` stopped after the first removal, then run again, removes the rest and removes nothing
   twice. A ledger whose last line a crash cut short is read without it.
9. A record with no ledger: stories clean up as today, the lead's checkout goes, and the close says the other
   branches are unlisted.
10. Stores: both go when the archive holds every file, the review store's `plan/` and `integration/` both present; a
    file changed after the archive keeps its folder, named.
11. A carried finding whose story merged: no `followup.filed`, and the friction note lists it. Carried into a removed
    story: filed. Carried into a story still in the record but not merged: filed. An unknown finding or story:
    `lead-decide` refuses, journalling nothing.
12. `fullhealth.skipped`'s words name the posture and the source; an entry of the older words still reads.
13. A lens checkout an unresolved integration review left inside the lead's checkout: removed first, and the lead's
    checkout then goes. The same with a change in it: kept, named, and the lead's checkout kept for it.
14. A ledger story branch whose change request the forge reports merged by squash, its tip at the merged head:
    deleted locally, and on the remote with `deleteRemoteBranches` true.
15. With `deleteRemoteBranches` true, a merged ledger remote branch that still has an open change request: kept, and
    listed with its delete command.

Scenarios 1 to 10 and 13 are in-process cases over plain git fixtures made with `tests/quiet_git.py`, in
`RunDeliveryLeadWorktreeTests`. Scenarios 14 and 15 use the forge fake that
`test_cleanup_takes_a_story_its_forge_merged_by_squash_only_at_or_below_the_merged_head` already uses, beside it in
`RunDeliveryCharacterizationTests`. Scenario 11 joins `FixedDeferralTests` in `tests/test_run_delivery_finish.py`,
which calls `followups_step` without a supervisor.

### V26-3615. Keep the lead's wait listening across wakes, instead of restarting it after each one

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_lead_wait.py` and `tests/test_run_delivery.py`.

**The in-host proof, first (decision 13).** Before the lane builds the rule that ends a listener whose starting
process is gone, or prints any `--follow` advice, it runs `lead-wait --follow` as this repository's host's own
background command in a real session, and records the transcript in the story's evidence: (a) a wake line reaching
the session while the command runs, and (b) the process that started it, which the lease will record as `parent`,
still alive after the start. If (a) fails, the story stops and returns to the operator. If (b) fails, decision 14
applies, and the listener ends only by a signal, the close or its record's removal.

**The listener.** `lead-wait --follow` takes the wait's own arguments. It starts the state tool's `wait`, and each
time that ends it starts the next one itself, with the arguments the result's `restart` names. One lease stands
across all of them; its `after` moves with each restart.

- **A wake.** An inner wait that ends on an event, a blocked lane, pressure or a long claim wait is a wake. So is an
  expiry that carries a newly quiet lane. The listener appends the result document, with a wake number, to a wake
  log beside the flow logs, `<delivery>.wakes.jsonl`, and prints one line (decision 8). The document's fields are
  today's: the events, blocked and quiet lanes, pressure, claim waits and the machine reading. An operator's
  `message.received` is an event like any other.
- **Pressure.** On a loaded machine the wait wakes on pressure often: in this repository's own deliveries a lead's
  wait woke every few minutes with load above twice the cores and no lane event, and each wake cost the lead a
  restart. `--follow` restarts with the result's own `restart`, so a held signal stays marked seen exactly as for a
  one-shot wait restarted by hand, and the lead pays no restart. Each pressure wake the wait reports is still a wake,
  logged and printed: when the wait wakes on pressure is the state tool's rule, not the listener's.
- **An expiry with nothing to say** is no wake. The listener restarts and prints nothing.
- **A failed inner wait** (a malformed journal, say) is written as a wake with its error, and the listener ends with
  that exit code. It does not loop on a failure.
- **It ends** when it is stopped by a signal, when the process that started it is gone, when the delivery's close has
  finished, or when its record is gone. Each way removes the lease. The tool already turns SIGTERM and SIGHUP into an
  exit that runs the lease's cleanup.
- **One listener.** A second `lead-wait`, in either form, that finds another process's live lease refuses, naming
  its pid. Today two waits overwrite each other's lease. V26-3646 adds the replacement of another session's listener
  (decision 16).
- **Arguments.** `main` lifts `--follow` out of `lead-wait`'s arguments as it lifts `--delivery`, so the wait never
  sees it. The lease keeps the shape `messaging.lease_live` reads, refreshed every 60 seconds, so the messaging loop
  counts a follow listener as listening.

**The one-shot form** stays, for a host that hears only a command's end. It also appends its one result to the wake
log before it exits, when that result is a wake by the rule above, so `lead-wake` serves both forms. An expiry with
nothing to say is not logged, so a quiet timeout holds no stop.

**`lead-wake`.** New. Prints each wake not yet read, oldest first, in the lead's words, or as documents with
`--json`, and records the last one shown in a read mark beside the wake log. For a one-shot wait it ends with the
exact `lead-wait` to start next; while a follow listener runs it says so. With nothing unread it says that.

**What the commands print.** `listener_lines` and `lead_wait_command` keep printing the one-shot command, the printed
default. They say to start it as the host's own background command, not with a shell `&`, which the host does not
track. Only on a proven host (decision 13) do they add one line: add `--follow` and start it once. That line is added
once the proof is recorded, is printed only where `SESSION_VARIABLE` shows the proven host runs the command, and is
not added at all if (a) fails. `lead.may-stop`'s reason says the same, under the same condition. While a follow
listener runs, they say it keeps listening and that `lead-wake` reads each wake, in place of "start it again".

**Documents.** The `lead-wait` row and a `lead-wake` row in `SKILL.md`, and "The lead's wake" in the orchestration
guide. The adoption guide's text may name no host (`host_terms` in `tests/test_run_delivery.py`); the guide's and
skill's text stay host-neutral here too.

Pins to re-derive in this change:
- `LEASE_FIELDS` in `tests/test_lead_wait.py`, and the guide sentence that module pins ("holding its `pid`,
  `startedAt`, `updatedAt`, `after` and `checkout`"). The lease gains `follow`; V26-3646 adds three more.
- `OutputTests.test_the_guide_tells_the_lead_to_read_the_output_file`: the guide now sends the lead to `lead-wake`.
- `test_every_command_the_guide_names_exists`: the `lead-wake` row and command land together.
- `SupervisorLineListenerTests` in `tests/test_run_delivery.py`, and the hook tests' `wait_command`, read the printed
  command. The one-shot command's own text does not change.

Acceptance criteria: as written under Tracker changes before setup.

Test scenarios:
1. One start, three events in turn: three wakes in the log, three lines, one lease throughout, its pid unchanged.
2. Past 30 minutes with no event, on an injected clock: the lease is still live, the inner wait was restarted, and no
   wake was written.
3. An event written between one inner wait's end and the next one's start is in the next wake: the restart's
   `--after` is the last result's.
4. Each wake's document has the fields a one-shot result has today; a pressure wake and a claim wake carry theirs.
5. SIGTERM, and SIGHUP: the listener ends and the lease is gone.
6. The process that started it ends: the listener ends within one check and the lease is gone.
7. The delivery's close finishes: the listener ends and the lease is gone. The record's folder removed: the same.
8. A failed inner wait: one wake with the error, exit non-zero, no loop.
9. A second listener while one is live: refused, naming the pid. After the first ends: it starts. A lease whose pid
   has ended, and a lease whose `updatedAt` is past `LEAD_WAIT_LIVE_SECONDS` on the injected clock: in both cases a
   new `lead-wait --follow` starts and writes its own lease. A one-shot `lead-wait` while a follow listener is live:
   refused, naming its pid.
10. The one-shot form: its arguments, output file and exit code are what they are today, and its result is in the
    wake log when it is a wake. A one-shot expiry with nothing to say writes no wake.
11. `lead-wake` with two unread wakes prints both in order and marks them; run again it prints none.
12. Interrupted: a wake log whose last line a crash cut short is read without that line.
13. A pressure wake: the next inner wait starts with that result's `restart` whole, its seen marks included, so a
    steady load wakes nothing more until it clears and returns. A `message.received` wakes it as one event.
14. On the injected clock and the `RecordCase` record, a lane passes the quiet threshold and the inner wait expires
    with that lane in `quietLanes`: one wake in `<delivery>.wakes.jsonl` and one printed line. The next inner wait
    starts with that result's `restart`, its `--seen-quiet` included.

The in-host proof is a recorded transcript, not a suite row (finish line 9). The lifetime rows use `FakeWait` and
the injected clock `LeaseTests` already has, and the event rows use the `Record` fixture `RecordCase` builds. No row
waits on a real minute.

### V26-3646. Notice a lead's wait that runs with nobody listening

Lane 2, tier 2, after V26-3615. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/messaging.py`, `skills/orchestrate-work/references/wait-words.json`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_lead_wait.py`,
`tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery_messaging.py`
and `tests/test_waits.py`.

**Who listens.** `hold_lease` writes three more fields into the lease: `pidStarted`, the listener's own start time
as `process_started(os.getpid())` reads it, the field epic 6's V26-4156 uses for `lead-suite`; `parent`, the pid of
the process that started the wait with its start time as `process_started` reads it; and `session`, the host's
session id when the host exports one (`SESSION_VARIABLE`). A parent counts as gone when its pid has ended or now
names a process that started at another time: the start-time comparison `process_started` gives, not `same_group`'s,
which also requires the pid to lead its own process group. Both forms of `lead-wait` write them. A lease without
them, from an older generation, is read as it is today.

**Replacing another session's listener (decision 16).** V26-3615's one-listener refusal stands when the lease's
`session` matches the starting session or either id is unknown. When both ids are known and differ, the new
`lead-wait` compares the lease's `pidStarted` with `process_started(pid)`. If they match, it stops the old listener
with SIGTERM to the lease's pid, takes the lease and says which listener it replaced. On a mismatch, or with no
`pidStarted` (a lease from an older generation), the lease is treated as stale and taken without a signal, and the
output says why.

**Whether it can reach this session.** One function, beside `lead_listener`, answers for a stop: is there a live
lease, and can its listener still tell this session? It is no listener for the session when:

- its `parent` is gone: it was started detached, or its session died without stopping it; or
- its `session` and the stopping session's id are both known and differ.

`lead_listener` itself, which the supervisor and the views read with no session in hand, also counts a lease whose
`parent` is gone as absent. So the status line and "Needs you" say nobody listens, as they do for a dead pid. The
messaging loop's `lease_live` keeps its own copy of the rule, and takes the `parent` test too, so a detached wait
does not stop its `not-listening` reply.

**Unread.** A wake in the wake log past the read mark is unread. An unread wake:

- holds the stop: `lead_may_stop` returns its verdict as for an absent listener, and its reason names the wake, what
  woke it, and `lead-wake`. It journals `hook.held` with the facts it has today.
- shows in every lead command's status line (`listener_words`), with `lead-wake`.
- shows in "Needs you" as a `listener` item that does not hold the close, in a new sentence of the `listening` table
  (decision 11).

`lead_may_stop` checks unread wakes whether or not anything still needs a listener: the last merge's wake is the one
most easily missed. A run of pressure wakes on a loaded machine is read at once: `lead-wake` marks every wake it
shows, and the reason counts the unread ones and names the latest, so the lead reads them in one step, not one stop
each. A wake an operator's message caused is read by `lead-wake` like any other; the message stays an
`unansweredMessage` item until the lead answers, replies or decides because of it (decision 11).

**Documents.** "Host hooks" in `config.md`, the `hook` and `lead-wait` rows of `SKILL.md`, and "The lead's wake" in
the guide.

Pins to re-derive in this change:
- `LEASE_FIELDS` and the pinned guide sentence in `tests/test_lead_wait.py`, again, with `pidStarted`, `parent` and
  `session`.
- `tests/test_waits.py` holds the `listening` table's sentences, and `wait-words.json` is canonical JSON.
- `LeadMayStopTests` and `HookDocumentationTests` in `tests/test_run_delivery_hooks.py` pin the hook's reason and
  `config.md`'s wording.
- `LeadListenerTests` in `tests/test_run_delivery_supervisor.py` pins the "Needs you" item.
- `tests/test_run_delivery_messaging.py` pins `messaging.lease_live` (a stale lease, a dead pid); it gains the parent
  row.

Acceptance criteria: as written under Tracker changes before setup.

Test scenarios:
1. A wait started detached, its starting process gone: within one check it has ended and removed its lease; before
   that, `lead.may-stop` already blocks, saying the wait runs detached and how to start it.
2. A lease with a live pid and a live parent, same session: the stop is allowed, as today.
3. A lease another session started, both ids known: the stop is held, naming the other listener's pid.
4. A lease with no `session`, or a payload with none: judged by pid and parent alone.
5. A lease with neither new field: live while its pid is, as today.
6. A wake written and not read: `lead.may-stop` blocks under `enforce` and warns under `warn`; the status line and
   "Needs you" show it; the item does not hold the close.
7. After `lead-wake`: the stop is allowed, and both lines are gone.
8. Unread with nothing left to listen for: the stop is still held until `lead-wake`.
9. Two unread wakes: the reason counts both and names the latest.
10. A wake that arrives while the hook runs: the next stop holds. The hook reads the log once.
11. The second stop of one turn (`stop_hook_active`): a warn, and no second `hook.held`, as today.
12. Mode `off`: nothing is said. Two open deliveries in one checkout: a warn naming each, as today.
13. A lease whose `parent` pid now names a process that started at another time: no listener, for the hook, for
    `lead_listener` and for `messaging.lease_live` alike.
14. Replacing another session's listener, in `LeaseTests` with the injected session ids and the start-time check
    injected: a live follow lease from another known session whose `pidStarted` matches, then `lead-wait --follow`
    from this session: the old listener is stopped by its pid, the new one writes its own lease, and the output names
    the listener it replaced. (a) The same, but the pid's current start time differs from `pidStarted`: no signal is
    sent, and the lease is taken as stale, saying why; a lease with no `pidStarted` likewise. (b) A live lease from
    the same known session: refused, naming its pid. (c) A live lease with no `session`, or a starter with none:
    refused, naming its pid.

Every row is a case in `LeadMayStopTests`, `LeaseTests` or `LeadListenerTests`, on the fixtures those classes build,
and row 13's messaging case joins the `lease_live` tests in `tests/test_run_delivery_messaging.py`.

### V26-4128. Don't call the lead not listening while it restarts its wait after a wake

Lane 2, tier 2, after V26-3646. Added mid-delivery: Filed under epic V26-4118 as a stopgap beside V26-3615 after the operator saw a false 'lead isn't listening' during V26-4119; it edits the same lease code as V26-3615 and V26-3646, so it joins lane 2 after them

## Tracker changes before setup

`lead-setup` reads each story's Acceptance Criteria from its tracker item, and epic 2 makes it stop on a story that
lacks any of the ticket template's eight sections: Summary, Scope, Acceptance Criteria, Test Scenarios, Execution
Posture, Expected Sensors, Compounding Opportunity and Dependencies. No story here carries a closed duplicate. Edit
each item as follows before setup.

**V26-3806.** Every section is present.

- Scope item 4: name the command. "…and `tracker-retry --archive PATH` posts them from the archive afterwards, with
  the same markers, so nothing posts twice."
- Replace Acceptance Criteria with:
  1. With the tracker publisher failing on every pass, a delivery whose other holds are clear closes, archives and
     stops its supervisor.
  2. While the ledger lags, "Needs you" shows it as an item that does not hold the close, naming the unposted entries
     and the publisher's last error.
  3. The close-out summary, `closed.json`, the archive's copy of `closed.json` and the archived friction note list
     the unposted journal entries and the unfiled follow-ups, with the command that posts them.
  4. `tracker-retry --archive PATH` against that archive posts exactly those entries once and files each follow-up
     once, and a second run posts nothing.
  5. An entry the tracker already holds under its marker is recorded as found and not posted again.
  6. With the publisher healthy, the close posts as today, and the summary and `closed.json` list nothing unposted.
- Expected Sensors item 1: add `tests.test_run_delivery`.

**V26-3437.**

- Scope: remove item 2 (refuse up front), and add "The rule covers every kind that posts on the ticket or the epic.
  `lead-block` and `lead-decide` say where the update will go. Out of scope: the state tool's `journal`."
- Replace Acceptance Criteria with:
  1. A `blocker.recorded` whose subject is not a work item of the record, a finish line's id included, results in
     one comment on the delivery's epic that names the subject, and no `failed` ledger line.
  2. Its `blocker.resolved`, and a `decision.recorded` on such a subject, post on the epic the same way.
  3. An entry whose subject is a story of the record posts on that story's ticket, as today.
  4. With no epic to post on, the entry is skipped with its reason; it is never a failed post.
  5. `lead-block` and `lead-decide` print where the update will go when the subject is not a work item.
  6. A second publisher run posts nothing.
- Add Test Scenarios: the eight in this plan's story section.
- Add Execution Posture: `test-first`.
- Replace Expected Sensors with: `.venv/bin/python -m unittest tests.test_run_delivery_tracker
  tests.test_journal_kinds`; `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- Add Compounding Opportunity: "None expected."
- Add Dependencies: "After V26-3806, which edits the same file."
- Remove the Source line: `docs/delivery/v26-3306-friction.md` is not in the repository.

**V26-3762.**

- Add Scope: the ledger beside the repository, the integration review's lens checkouts included; `lead-made`; removal
  in `lead-retire`; the stores; `lead-decide --carries --into`; the `fullhealth.skipped` words. Out of scope: the
  Docker VM; which stories count as merged.
- Replace Acceptance Criteria with:
  1. Each command that makes a checkout or a branch for a delivery, the integration review's lens checkouts
     included, records it in the delivery's resource ledger when it makes it, and `lead-made` records one the lead
     made by hand.
  2. Once the change request into the target has landed, `lead-retire`, which `lead-close` runs last, removes every
     checkout the ledger lists, by its recorded path, when it holds no change, has its head pushed or merged, has no
     checkout inside it and no process working inside it. It removes the other checkouts, then the lead's checkout,
     then local branches, then remote branches.
  3. It deletes each local branch the ledger lists once its tip is merged into the target, or into a branch that
     was, or its recorded change request is merged with the tip at or below the merged head.
  4. It deletes each remote branch the ledger lists under the same test, when `cleanup.deleteRemoteBranches` is true
     and no change request is open from it. Otherwise it lists the branch with its delete command.
  5. It never removes a checkout or a branch the ledger does not list, and it lists whatever it could not remove
     with the reason and the command that would.
  6. Run again, from the main checkout after the lead's checkout is gone, it finishes from the ledger alone.
  7. The close removes the local review store and the plan-review store's folder after confirming the archive holds
     every file in them; a file the archive lacks keeps its folder.
  8. A deferred finding that `lead-decide --carries FINDING --into KEY` carried into a story that merged is not
     filed as a follow-up. The friction note lists it as carried, naming the story. Carried into a story that did not
     merge, it is filed.
  9. The words of a skipped close-out full suite name the posture and the source it was declared on, and give the
     reason as that declaration's.
  10. A delivery with no ledger cleans up its stories and its lead's checkout as today, and the close says its other
      branches are unlisted.
- Add Test Scenarios: the fifteen in this plan's story section.
- Expected Sensors item 1: replace with `tests.test_run_delivery`, `tests.test_run_delivery_finish`,
  `tests.test_run_delivery_compounding`, `tests.test_run_delivery_supervisor`, `tests.test_journal_kinds` and
  `tests.test_journal_shape`.
- Add Dependencies: "After V26-3806 and V26-3437, in one lane: all three rewrite the close-out. It changes a journal
  kind's data, so its release is a candidate first."

**V26-3615.**

- Scope item 1: settle it. "A long-lived listener the lead starts once, `lead-wait --follow`, which keeps one lease
  and reports each wake as one line on its output and one entry in a wake log, without ending. `lead-wake` shows the
  wakes."
- Replace Acceptance Criteria with:
  - c1: One start of `lead-wait --follow` keeps the lead's lease live through several events and past 30 minutes.
  - c2: Each event reaches the lead as a wake with today's fields: one line on the listener's output, one entry in
    the wake log, and `lead-wake` shows it.
  - c3: Stopping the listener, or the end of the process that started it, ends the listener and removes its lease.
    So does the delivery's close.
  - c4: The one-shot form's arguments, output and exit code are unchanged.
  - c5: A second `lead-wait`, in either form, is refused while another process's lease is live, naming its pid; a
    stale lease is taken. Replacing another session's listener is V26-3646's (decision 16).
- Add Test Scenarios: the fourteen in this plan's story section.
- Add Dependencies: "None. V26-3646 follows it in one lane."

**V26-3646.**

- Replace Scope with: the lease records the process and the session that started the wait; a lease whose listener
  cannot reach the stopping session is no listener, for the messaging loop too; a wake is unread until `lead-wake`
  shows it; an unread wake holds the lead's stop and shows in the status line and "Needs you". Out of scope: the stop
  hook's other rules.
- Replace Acceptance Criteria with:
  - c1: A `lead-wait` started detached from its session ends itself and removes its lease once the process that
    started it is gone, and `lead.may-stop` holds the stop meanwhile.
  - c2: Where the host names its sessions, a live lease another session started is no listener for this one.
  - c3: A wake nobody read shows as unread in the status line and in "Needs you", where it does not hold the close.
  - c4: A woken, unread wait holds the lead's stop like an absent one does, until `lead-wake` reads it.
  - c5: A lease written by an older generation, with none of the new fields, is read as today.
  - c6: A `lead-wait` that finds a live lease another known session started replaces it, signalling the old listener
    only when the lease's `pidStarted` matches `process_started` of its pid; on a mismatch or with no `pidStarted`
    it takes the lease as stale without a signal. With the same known session, or either id unknown, it refuses.
- Add Test Scenarios: the fourteen in this plan's story section.
- Add Execution Posture: `test-first`.
- Add Expected Sensors: `.venv/bin/python -m unittest tests.test_lead_wait tests.test_run_delivery_hooks
  tests.test_waits tests.test_run_delivery_messaging`, and `LeadListenerTests` in
  `tests.test_run_delivery_supervisor`; `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- Add Compounding Opportunity: "A note: a liveness check asks whether the listener can still be heard, not only
  whether its process runs."
- Add Dependencies: "After V26-3615, which adds the wake log and `lead-wake`."

## Shared resources

- **`run_delivery.py`.** Lane 1 owns the file. Lane 2 changes only the listener's functions (`lead_wait`,
  `hold_lease`, `lead_listener`, `write_lease`, `drop_lease`, `listener_lines`, `listener_words`,
  `lead_wait_command`, `last_restart`, `missing_listener`, `lead_may_stop`, `listening_words`), the listener item
  inside `needs_you`, the parser lines for `lead-wait` and `lead-wake`, and `main`'s `lead-wait` branch, which lifts
  `--delivery` out of the wait's arguments today. It reads `process_started` and `same_group` without changing them.
  The lead grants lane 2 those spans with `lead-own --region` at assignment, one line wider than each edit, as
  `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md` says. Lane 1 stays out of them:
  V26-3806 changes `tracker_item`, not the body of `needs_you`. The parser block and `main`'s `lead-wait` branch are
  the two places both lanes add lines; the queue lands one story at a time and the second rebases.
- **`SKILL.md`, `config.md` and the orchestration guide.** Lane 1 owns the files. Lane 2 is granted the `lead-wait`
  and `hook` rows, "Host hooks" and "The lead's wake".
- **`tests/test_run_delivery.py` and `tests/test_run_delivery_supervisor.py`.** Lane 1 owns them. Lane 2 is granted
  `SupervisorLineListenerTests` and `LeadListenerTests`. The commands-table pin is one test both lanes satisfy.
- **`journal-kinds.json` and `tests/fixtures/journal-kinds/vectors.json`.** Lane 1 only: V26-3437, then V26-3762.
- **`wait-words.json`, `messaging.py` and `tests/test_run_delivery_messaging.py`.** Lane 2 only, in V26-3646:
  `messaging.lease_live` and its tests.
- **Epics beside this one.** Epic 7 (`lane-checks.md`) runs in the same wave and changes `lane_start`, where
  V26-3762 adds a ledger line. Epic 2 (setup content), still on `integrate/setup-content`, changes
  `integration_checkout` and `lead_push`, where V26-3762 adds ledger lines too. Epic 6, being planned for wave 3,
  changes `stale_suite_checkout` beside `cwd_holders`, which V26-3762 calls, and the state tool's `wait`. Whichever
  lands second takes the other's merge, and V26-3762's lane reads the merged functions before adding its lines.
- **`catalog.json`, `profiles/` and `provenance.lock.json`.** Every story changes them. On a conflict confined to the
  lock, take either side and run `scripts/update-provenance.py`, as AGENTS.md says. No story adds or removes a listed
  output: no script and no test module is added.
- **The machine.** Lane 1's supervisor tests start real supervisors and are marked `run_quietly`. Each lane's gate
  and check runs claim machine slots through the delivery, which serializes them. Epic 7 runs beside this epic and
  shares the machine the same way.
- **Processes and ports.** No new fixed port. A test stops only a process it started, by the pid it recorded.
- **Sensors that compare to the base.** Lane 2's region grants are made against a base commit. A base edit that
  crosses a span is refused at `review-prepare`: re-grant against the current base, or grant the whole file once
  lane 1 has finished.

## Record shape and release

- **Journal kinds:** none added. `decision.recorded` gains two optional facts, `carries` and `into` (V26-3762).
  `fullhealth.skipped`'s words change; its facts do not.
- **`state.json`:** no field.
- **The delivery file:** no field.
- **The binding and `.agents/run-delivery.json`:** no key. `cleanup.deleteRemoteBranches` covers more branches.
- **`closed.json`:** gains the member `tracker`, and is written into the archive at the close (V26-3806).
- **The archive:** gains `closed.json` at its top, a copy of the resource ledger, and the integration review's store.
- **The lease `lead-wait.json`:** gains `follow`, `pidStarted` (the listener's own start time), `parent` (the
  starting process's pid and start time) and
  `session`. An older lease is still read, by `run_delivery.py` and by `messaging.py`.
- **New local files, not part of the record:** the resource ledger beside the repository; the wake log and its read
  mark beside the flow logs.
- **The "Needs you" list:** the `trackerLag` item is written not holding.

`decision.recorded`'s new facts are a record-shape change. So this epic goes out as a release candidate first, is
applied in this repository, and is promoted on the same commit, as the program plan says for epic 8. The version is
minor: an adopter gains the behaviour by applying it and has nothing to change. A record written by this release and
read by an older generation is the case the candidate proves.

## Sensors

Discovered from AGENTS.md and the tests the stories name.

- **V26-3806:** `.venv/bin/python -m unittest tests.test_run_delivery_tracker tests.test_run_delivery_supervisor`,
  and the close-out and commands-table tests of `tests.test_run_delivery`.
- **V26-3437:** `.venv/bin/python -m unittest tests.test_run_delivery_tracker tests.test_journal_kinds`.
- **V26-3762:** `.venv/bin/python -m unittest tests.test_run_delivery tests.test_run_delivery_finish
  tests.test_run_delivery_compounding tests.test_run_delivery_supervisor tests.test_journal_kinds
  tests.test_journal_shape tests.test_run_delivery_gaps`.
- **V26-3615:** `.venv/bin/python -m unittest tests.test_lead_wait`, and `SupervisorLineListenerTests` and the
  commands-table test of `tests.test_run_delivery`.
- **V26-3646:** `.venv/bin/python -m unittest tests.test_lead_wait tests.test_run_delivery_hooks tests.test_waits
  tests.test_run_delivery_messaging`, and `LeadListenerTests` of `tests.test_run_delivery_supervisor`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python tests/test_registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`.
- **The epic, on the integration candidate:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json` on macOS with Python 3.11, then `scripts/cut-release.py`, after clearing bytecode under
  `skills/`.

**The budget.** No number in `tests/suite-budget.json` is raised. The epic adds no test module and no class that
starts a process of its own. V26-3806 turns three supervisor tests into their opposites in place. V26-3762's cases
are in-process, over git fixtures, and its two forge rows reuse the fixture the squash cleanup test builds. Lane
2's cases use the fakes and the injected clock `tests/test_lead_wait.py` has. `tracker-retry` is tested by calling
the publisher over a copied record, against the fake trackers `tests/test_run_delivery_tracker.py` already starts.

## Approval handoffs

1. The operator rules on decisions 1 to 12 when approving this plan. Decisions 13 to 16, the questions the Risks
   raised, are recorded as the lead's rulings of 2026-12-09 and 2026-12-10 under the operator's delegation.
2. The plan's review runs to alignment before approval.
3. The tracker items are edited as "Tracker changes before setup" says, before `lead-setup`.
4. The operator grants lanes their authority at setup, as for every delivery.
5. The operator approves cutting the candidate, applying it here, and promoting it.

## Risks

- **Whether a host delivers a running command's lines is not proven here.** Decision 8 rests on it for `--follow`.
  The repository installs hooks for one host and has no test of any host's background reader. V26-3615's lane proves
  it first, in a real session of that host, and records the transcript as evidence (decision 13, finish line 9),
  before it builds the `parent` rule or prints any `--follow` advice. If no supported host does it, `--follow` has no
  reader: the story stops there and returns to the operator. What this repository's own deliveries
  show so far: a one-shot wait started as the host's own background command reaches the session when it ends, and
  one started with a shell `&` inside the command does not. Which hosts `--follow` is used on, and the printed
  default, are settled by decision 13.
- **Whether a tracked background command keeps its starting process alive is not proven here.** Decision 9's
  detached rule assumes it: a host that starts a background command through a shell that exits at once would make
  every listener end itself, and every stop would be held. The shell `&` case above is the one the rule is for, and
  shows that a shell which exits at once loses the wake whatever the rule says. The same in-host proof covers it,
  before the rule is built. If it fails, the `parent` rule is dropped inside this epic (decision 14), and with it the
  "ending the process that started it" clause of finish line 7, the parent clause of V26-3615 c3 and scenario 6,
  V26-3646 c1 and scenarios 1 and 13, and the parent row of `messaging.lease_live`.
- **A loaded machine makes many wakes.** The lead's wait woke every few minutes on pressure with no lane event in this
  repository's own deliveries. Under V26-3646 each is an unread wake that holds the stop until `lead-wake`, as
  decision 15 rules. The guide already has the lead act on every pressure wake before taking more work, and
  `lead-wake` reads a run of them in one step.
- **`lead_may_stop` is also changed by items outside the program.** V26-3635 and V26-4032 are about the stop hook,
  and V26-3952 about what wakes the lead. This plan changes only what counts as a listener and adds the unread hold.
  Whichever lands second re-reads the hook.
- **Epic 6 changes what the wait hears.** Its plan, now being brought up to `e7ab22a3` for wave 3 (`check-failures.md`
  on `claude/wave-3-epic-plans`), makes a standing base break a condition the state tool's `wait` wakes on once,
  carried in `restart`, and edits `tests/test_lead_wait.py` and `wait_for_lead`. Its V26-4156 records a `lead-suite`
  run's process start time (`pidStarted`) beside its pid through the same `process_started` test V26-3646 uses.
  Epic 6 is planned for the wave before this one, so this epic is cut from a base that holds it if it has merged by
  then; if not, lane 2 rebases onto it. `--follow` restarts each inner wait with the result's own `restart`, so it
  carries whatever that wait adds. Lane 2 re-reads `needs_you` and the wait at its base.
- **Epic 4, merged, makes the lens checkouts but not the integration review's branch.** `lead-integrate
  review-prepare` reviews in the lead's checkout and makes the lens checkouts V26-3762 now records; the guide still
  has the lead make the review branch by hand, so `lead-made` is how it reaches the ledger.
- **Epic 2 changes `integration_checkout` and `lead-push`.** V26-3762 adds ledger lines in both. Epic 2 is still
  running on `integrate/setup-content`; V26-3762's lane adds its lines to the merged functions.
- **Removing branches is destructive.** The rules above remove nothing that is not in the ledger, not merged, or not
  clean, and the remote needs the existing setting. The ledger is local, so a second machine's branches are that
  machine's to remove, and a remote branch another machine pushed is never in this ledger.
- **`tracker-retry` on a shared record's archive.** The publisher decides whether this seat posts from files beside
  the record (`posts_here` asks the collaboration layer's `delivery_taken` of the record's folder and journal).
  Whether an archived copy holds all it reads was not checked. V26-3806's lane checks it; if it does not, the command
  refuses a shared archive and says so, and that becomes a follow-up.
- **A journal fact an older generation does not know.** An older state tool may refuse a `decision.recorded` that
  carries `carries`. The candidate, applied here before any delivery uses the option, is what shows it.
- **This repository's own lead meets the change mid-delivery.** A delivery running here when the release is applied
  has no ledger and no wake log. Both fall back to today's behaviour, and the scenarios above hold that.
- **One file.** Both lanes edit `run_delivery.py`. The spans in Shared resources keep them apart; a span a base edit
  crosses is re-granted, which costs a round-trip to the lead.
