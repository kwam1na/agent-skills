---
title: Show what is running and what it waits for - Plan
type: feat
date: 2026-12-24
topic: show-running
reviewSlug: delivery-cost-show-running
execution: code
status: approved
approved: 2026-12-24
---

# Show what is running and what it waits for - Plan

## Goal

Anyone looking at a delivery can see which check is running, how far it has got and what it is waiting for:

- a lane's gates and checks show while they run, with a count, an estimate and the check in hand;
- a run that advances is never called quiet, and one that has stopped is named;
- a lane's line says the latest thing the record holds about its story;
- the line map and the hub show the machine: its load, its slots, what runs and what waits, and a story held up by it
  gives its place in line;
- a page that is out of date stops its clocks.

This is epic 5 of the delivery-cost program (`docs/plans/delivery-cost/plan.md`) and answers epic V26-4423.

## How it works today

Read from main at `fafc5cf7`.

- **A lane's runs leave nothing in the record.** `gate` and `check` in `run_delivery.py` write to `gates.json` and
  `checks.jsonl` in the story's review folder when they end. `check_runs` reads one JSON document from `run-checks` after
  the last check, so nothing says which check is in hand.
- **Quiet is judged by the lane's row alone.** `quiet_lanes` in `delivery_state.py` compares `focusAt` and `since` with a
  limit. The lead's wait and `quiet_lane_needs` both call it.
- **A lane's line is its last announcement.** `drawWho` and the story's section in `line-map.js` print `lane.focus`.
- **A running suite already shows its progress.** `lead-suite` keeps `suite-progress.json` beside the record,
  `read_suite_block` cuts it for the page, and the live view redraws when it changes. The hosted page doesn't carry it,
  because its logs are paths on the lead's machine.
- **One view shows the machine.** `machine_view` in `render_state.py` reads the ledger for the built-in page and the
  markdown. The line map and the hub don't call it, and the live view doesn't redraw when a claim changes.
- **A lane's check claims name nobody.** `run-checks` claims slots with a label and a repository, but no delivery and no
  story. So the ledger can't say which story a waiting check belongs to.
- **The limits live in the wait.** The load multiple and swap growth are arguments of the lead's wait, and its lease,
  `lead-wait.json`, doesn't record them.
- **Clocks read the reader's clock.** `line-map.js` calls `Date.now()` in 40 places. A cut days old still counts a run's
  time up from its start.

## Scope

- The stories below, with the journal kinds, progress file, claim fields and hosted schema they need.

## Decisions recorded here

1. **A lane's run is two journal entries and one local file.**
   - `lane.run.started` holds the run's id, whether it is `gate` or `check`, the head, and how many checks it has.
     `lane.run.finished` answers it with each check's id, result, seconds and at most ten failing test ids, and how many
     more there are. A run of 52 checks writes two entries, not 52.
   - On a shared record the start entry also names the seat that runs it. A page on another machine draws what the entry
     says, without a count, because the file below never leaves its machine.
   - `lane-runs/<KEY>.json` beside the record holds what moves. It is written whole, by rename, and holds:
     - the run's id, kind and head, and the pid and start time of the `gate` or `check` process;
     - done and total, and each finished check's id, result, seconds and failing test ids, cut as in the entry;
     - the check in hand with its start and usual time, or that the run is preparing;
     - the wait for slots if there is one, and `advancedAt`.
   - The count in the file is never the evidence. The hand-off still reads `gates.json` and `checks.jsonl`.
2. **`run-checks` reports its own progress.** It gains `--progress FILE` and writes the file as each check claims,
   starts and ends. `gate` updates the same file around each gate it runs itself. A progress file that can't be written
   never fails the run.
3. **What counts as advancing.** `advancedAt` moves when a check starts or ends, when a claim is admitted, and when
   preparation ends. Output alone doesn't count, because a hung check can still print.
   - A run has stopped advancing when nothing has moved for the caller's own quiet limit, or for twice the usual time of
     the check in hand if that is longer. The supervisor's limit is `attention.laneQuietSeconds` and the wait's is its
     `--quiet-seconds`, as today. The `laneQuiet` item then names the check and how long it has stood, or says the run
     stopped while preparing, and says it clears when the run advances or ends.
   - A run waiting for slots isn't quiet. Its row says it is waiting, and the lead's existing wake for a long claim wait
     covers it.
   - **A run moves its lane's clock.** Once a run has ended, its lane is judged from the later of its row and that run's
     `lane.run.finished`. A run whose process is gone with no finish entry counts up to its last `advancedAt`, and
     closing it with `stopped: true` moves nothing further. The process is matched by pid and start time.
   - Only the seat that started a run matches its process. Another seat calls that lane neither advancing nor quiet while
     its latest run is unanswered, because it can't tell.
   - A lane with no run since its row last moved is judged exactly as today, in today's words. `quiet_lanes` stays the one
     function both callers use.
4. **A run that was killed is closed in the record.** The next `gate` or `check` of that story, its hand-off, or a
   supervisor pass that finds the process gone writes `lane.run.finished` with `stopped: true` and the results the file
   holds. The check that it is still unanswered and the write happen under the record's lock, so it is written once. Only
   the seat that started the run closes it, and a seat with no progress file for a run leaves it alone.
5. **A lane's line comes from the journal.** It shows the latest entry about the lane's current story, in the words the
   journal-kinds registry gives it, with its time. The latest is by journal order, not by clock.
   - A run in progress takes the line, with its count: "Checking before hand-off · 31 of 52 · on
     tests.test_run_delivery_supervisor".
   - The lane's own words stay, as a second line, only when they are newer than that entry.
   - Entries that say nothing about the story's progress, such as tracker posts, are left out by a flag in the registry,
     not by a list in the page.
6. **One reading of the machine, for every view.** `machine_view` stays the only function that reads the ledger. The line
   map's and the hub's renderers call it, and draw what the built-in page draws. The live view also watches the ledger's
   claim files and `lane-runs/`, and redraws for them at most once every five seconds. The hosted watcher watches both
   too. No view starts a process beyond the swap reading `machine_reading` already makes.
7. **Claims say whose they are.** A lane's check claim carries its delivery and story. The queue's turn claim carries
   every story it lands, in a new `stories` list, so a story landing in another's batch can say so. A claim without them
   is drawn as it is today.
8. **The chip shows only what the ledger proves.** A story has a chip when a live claim of this repository and delivery
   names it. "2nd in line" is its place among the waiting claims in the ledger's own order. A later claim that is allowed
   to pass doesn't change the words, and the opened reason says that short runs may go first.
9. **Limits are shown only when a wait reports them.** The lead's wait writes its load limit, swap limit and swap baseline
   into its lease. The panel draws a figure over its limit as held. With no live lease it shows the figure alone and
   calls nothing over.
10. **What the canvas left open.**
    - **Dark mode:** the working wash is `linear-gradient(100deg, #22304d, #45293a 55%, #203a2c)`. The story that builds it
      checks that text on it has a contrast of at least 4.5 to 1 in both themes, and adjusts the wash if not.
    - **Narrow pages and many slots:** under 560px, or with more than 16 slots, the grid becomes one bar per claim, as
      wide as its share of the slots. The words don't change.
    - **A long wait** turns the wait colour after 15 minutes, the same limit that wakes the lead.
11. **What leaves the machine.** The hosted page carries slots in use and capacity, load, cores and swap, its own
    delivery's story keys, and places in line. Any other claim is "another run". It carries no machine name, claim label,
    repository, reason, pid or path, and says "The lead's machine" where the local page names it.
    - Of a lane's run it carries counts, check ids, results and failing test ids, never a log's path.
    - A journal entry publishes at once, as today. A change only in progress or in the machine publishes at most every 30
      seconds.
12. **A stale page stops its clocks at its last update.** One function gives the page's "now": the reader's clock while
    the page is current, and the time of the last update once the page says it may be out of date. The last update is the
   latest of `meta.updatedAt`, the supervisor list's `at`, a run's `advancedAt` and, on the hosted page, the publisher's
   last confirmation. The 90-minute rule reads that time, not `meta.updatedAt` alone, so a page with a running supervisor
   and a current list never goes stale under a long run. Every running time on
    the line map and the hub reads it. A run then says "running when last updated", its mark is still, and the sentence
    under Now agrees. The page's own age keeps the reader's clock, and the clocks resume when an update arrives.
13. **A call names the plan decision it acts on.** Added on 2026-12-25 with V26-4447, whose canvas left the record open.
    - `decision.recorded` gains three optional facts: `decides`, the plan decisions' numbers; `outcome`, one of `settled`,
      `changed`, `not-met` and `widened`; and `by`, `lead` or `operator`. `lead-decide` takes them as `--decides N`,
      `--outcome` and `--by`, and refuses a number the plan doesn't have. An entry with no `by` names no decider.
    - A decision was kept for the operator when an item under the plan's `## Approval handoffs` names it as "decision N".
      The plan's data says so, and no view parses the prose.
    - The view attaches a call only through `decides`, never by reading its text. A record from before these facts shows
      its decisions with no tags, and its superseded headings with what, why and when.
    - "Changed since you approved it" has a row for each superseded heading and each plan decision with a `changed` call.
    - Amended during delivery (plan change c33): `decision.recorded` gains a fourth optional fact, `titles`: the titles of the decisions in `decides`, in the same order. `lead-decide` fills it in, so a plan renumbered after a call doesn't hand that call to another decision; an entry without it goes by number. The approved words are the plan's at the commit the record started from, or, for a record opened to plan, at the last commit its seats endorsed before the first story was approved.

## Out of scope

- Making the watcher, the supervisor's pass or the renders cheaper (epic 2).
- Changing how the machine admits a claim, and the claim timeline the canvas calls C.
- Progress inside a single check, beyond its elapsed and usual time.
- Showing a peer machine's ledger. On a shared record each machine draws its own, and the hosted page draws the one that
  publishes it.

## Docs response

Required. The orchestration guide documents the two journal kinds, the progress file, the wait's limits and the machine
panel; the run-delivery page and `references/config.md` document `laneQuiet`'s new rule; and orchestrate-work's table of
local files gains `lane-runs/`. The hosted service's data rules gain decision 11. Each story carries its own part.

## Finish line

1. While a lane's `gate` or `check` runs, the line map and the hub show its count, the check in hand, its estimate and any
   wait for slots, and a failed check shows before any hand-off.
2. A run that advances raises no `laneQuiet`; one that stops raises it naming the check; and a lane that ran nothing raises
   it exactly as at `fafc5cf7`.
3. After each journal entry about a story, its lane's line says that entry and its time, with no announcement by the lane.
4. With every slot held and a story waiting, the line map and the hub show the load, swap, slots, claims and waiters, and
   the story's chip gives its place in line and what holds the room. On the local pages the panel names its machine. A load
   or swap figure over a limit the live wait reports is drawn as held; with no live wait the figures show and nothing is
   called over. A ledger with no claim, waiter or recorded override draws nothing, and one that can't be read says so.
5. The hosted page shows the same within decision 11: a planted label, reason, machine name, repository, pid,
   path and foreign story key appear nowhere in its snapshot.
6. On a cut days old, no running time on the line map or the hub exceeds the time from the run's start to that cut, and
   nothing is drawn as live.
7. A run of 52 checks adds two journal entries.
8. An adopter that upgrades with no change of configuration still renders, and an older record without the new kinds, file
   or claim fields draws as before.
9. A lead whose wakes reach nobody is never counted as listening, and a wake left unread past its limit reaches the
   operator.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4300, V26-4415, V26-4446, V26-4457, V26-4460 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/scripts/machine.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/orchestrate-work/references/wait-words.json`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery_hooks.py`, `tests/test_merge_queue.py`, `tests/test_lead_wait.py`, `tests/test_lane_rows.py`, `tests/test_waits.py`, `tests/test_machine.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json` |
| 1 | 2 | V26-4414, V26-4299, V26-3685, V26-4270, V26-4458, V26-4459, V26-4447 | `skills/delivery-views/`, `skills/orchestrate-work/scripts/render_state.py`, `hosted/delivery-viewer/`, `tests/delivery_views_page/`, `tests/test_delivery_views_page.py`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_hosted.py`, `tests/test_orchestration_state.py`, `tests/test_orchestration_render.py`, `tests/test_program_state.py`, `tests/test_program_view.py`, `tests/test_delivery_views_snapshots.py` |

`provenance.lock.json` is refreshed by whichever lane changes a listed file, as the binding's regenerable files allow.

## Stories

### V26-4300. Record a lane's gate and check runs as they start and finish

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/machine.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`,
`tests/test_merge_queue.py`, `tests/test_machine.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py` and `tests/fixtures/journal-kinds/vectors.json`.

It writes the entries, the progress file and the claim fields that every other story reads (decisions 1, 2, 4 and 7), and
the registry flag decision 5 names.

Done when:

- `gate` and `check` each journal one start and one end, and a run of 52 checks adds two entries;
- the file names the check in hand, the count, the usual time and a wait for slots, at each point of a held run;
- a run killed after its tenth check failed is closed once, by whichever of decision 4's three finds it first and with two
  of them racing, and the closing entry holds the ten results, the failed one among them;
- on a shared record, the other seat's supervisor pass closes nothing;
- a row lists exactly the kinds the registry flag leaves out of a lane's line;
- a check claim names its delivery and story, and a turn's claim names every story it lands;
- a progress file that can't be written, or a journal append that fails, doesn't change the run's result or exit code.

Scenarios:

- a guard that fails before any gate runs; a failing check with 25 failing tests; two stories running at once; a run at a
  head that has moved on by the time it ends.

### V26-4415. Judge a lane quiet by its run, not only by its row

Lane 1, tier 1, after V26-4300. Test-first. Files: `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/references/wait-words.json`, `tests/test_lead_wait.py`, `tests/test_lane_rows.py`,
`tests/test_waits.py` and `tests/test_run_delivery.py`.

It also writes the wait's limits into its lease (decision 9).

Done when:

- a run that advances for two hours raises nothing, from the wait or from "Needs you";
- a lane whose two-hour run ended a minute ago raises nothing, and raises one item once the limit has passed since that
  end;
- a run stopped on a check raises one item whose drawn words name the check, how long it has stood and that it clears when
  the run advances or ends;
- a check that usually takes 50 minutes isn't called stopped at 61 or 99 minutes and is at 101; one with no usual time is
  called stopped just past the limit and not just before;
- a run that stops while preparing raises one item that says so;
- a run waiting for slots, a process that is gone, and a pid reused by another process are each judged as decision 3 says;
- on a shared record, the other seat raises nothing for a live run, and the lane's own seat still does when it stops;
- a lane that ran nothing gives the same items, in the same words and at the same moments, as before this story;
- the lease holds the limits a wait was started with.

### V26-4414. Stop a stale page's clocks at its last update

Lane 2, tier 1, not blocked. Test-first. Files: `skills/delivery-views/assets/line-map.js`,
`skills/delivery-views/assets/program.js`, `tests/delivery_views_page/` and `hosted/delivery-viewer/`.

Done when:

- a cut far older than its run's usual time shows the time from the run's start to that cut, a still mark and "running when
  last updated", and the sentence under Now agrees;
- a page that turns stale while open stops its clocks, and one that gets an update starts them again;
- a current page whose record hasn't been written for two hours, with a running supervisor, keeps its clocks running;
- one stale fixture holding every kind of running time (a suite, a queue check, an open review, an open span and the hub's
  quiet age) is drawn on the line map and the hub under two reader clocks a day apart. Every running time reads the same
  in both and equals its start to the cut, the page's own age differs, and they still agree after ticks are advanced.

V26-4299, V26-3685 and V26-4270 each add the clocks they draw to that fixture.

### V26-4299. Take a lane's line from its story's latest entry

Lane 2, tier 1, after V26-4414 and V26-4300. Test-first. Files: `skills/delivery-views/scripts/render.py`,
`skills/delivery-views/assets/line-map.js`, `skills/delivery-views/scripts/program_state.py`,
`skills/delivery-views/assets/program.js`, `skills/delivery-views/scripts/public_projection.py`,
`skills/delivery-views/scripts/hosted.py`, `skills/orchestrate-work/scripts/render_state.py`,
`hosted/delivery-viewer/`, `tests/delivery_views_page/`, `tests/test_delivery_views_render.py`,
`tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_hosted.py`,
`tests/test_program_state.py` and `tests/test_program_view.py`.

It draws the lane's run on the line map, the hub and the hosted page, as well as the line.

Done when:

- a test takes a story through review into a base merge and reads the drawn line after each entry, one of
  them dated earlier than the entry before it;
- the line, the story's section and the progress file agree on a held run's count;
- a failed check is readable on the page before any hand-off, with its failing tests;
- the lane's own words show only when newer, and a tracker post never takes the line;
- a change to a progress file alone, with no journal entry and no claim, redraws an open page within ten seconds, and
  publishes the hosted page within 60 seconds and at most once in 30;
- the hosted snapshot of a held run carries its count, check in hand, results and failing test ids, and the hosted page
  draws them, with no path;
- a run two hours in, with no entry since its start and a progress file that moved a minute ago, is drawn live with its
  clock running, with or without a supervisor's list; with no list and a file unmoved for over 90 minutes, the page is out
  of date and the clock stops at the file's last move;
- a run started on another seat is drawn from its entry, without a count;
- a record with no `lane-runs/` draws as before.

### V26-3685. Draw the machine on the line map

Lane 2, tier 1, after V26-4299. Test-first. Files: `skills/orchestrate-work/scripts/render_state.py`,
`skills/delivery-views/scripts/render.py`, `skills/delivery-views/assets/line-map.js`,
`skills/delivery-views/assets/line-map.css`, `tests/delivery_views_page/`, `tests/test_delivery_views_render.py`,
`tests/test_orchestration_render.py` and `tests/test_orchestration_state.py`.

It builds the panel the program plan's "The machine's design" describes, with decisions 6, 9 and 10.

Done when:

- a ledger whose lock another process holds is shown as unavailable after one try, and never holds up a render;
- a ledger with no claim, waiter or override draws nothing and leaves existing goldens unchanged; an unreadable one says it is unavailable;
- two claims, a waiter and seven overrides draw both claims, the waiter and the last five overrides;
- a claim with no expected end says so in the wait colour, and a figure over a reported limit is drawn as held;
- the panel names its machine, and with no live lease it shows load and swap and calls neither over;
- a claim without decision 7's fields draws as it does today;
- a claim that starts or ends redraws an open page within ten seconds, and a burst of changes redraws it at most once every
  five;
- both themes, 390px and a 24-slot machine are each pinned.

### V26-4270. Say when a story waits for the machine, there and on the hub

Lane 2, tier 1, after V26-3685 and V26-4415. Test-first. Files: `skills/delivery-views/`,
`skills/orchestrate-work/scripts/render_state.py`, `hosted/delivery-viewer/`, `tests/delivery_views_page/`,
`tests/test_delivery_views_page.py`, `tests/test_delivery_views_hosted_projection.py`,
`tests/test_delivery_views_hosted.py`, `tests/test_program_state.py`, `tests/test_program_view.py` and
`tests/test_orchestration_render.py`.

It adds the chip, the hub's panel and the hosted figures (decisions 8 and 11). It also orders the line map's lane rows,
which the operator added on 2026-12-25: they followed the queue's first hand-off, so Lane 2 stood above Lane 1.

Done when:

- a waiting story shows "Waiting for the machine · 2nd in line", and one in another's batch names it;
- the chip opens by keyboard, announces its state, and says what it needs, what holds the room and what is ahead;
- a story whose claims are running shows the slots it holds, and one with no claim shows no chip;
- the hub shows the same panel as the line map from one reading;
- on one fixture, the hosted snapshot and page show slots, capacity, load, cores, swap, this delivery's story and its
  place, and a foreign claim as "another run", while finish line 5's planted values appear nowhere;
- a machine-only change publishes within 60 seconds and at most once in 30, and a journal entry inside that window
  publishes at once;
- the line map's lane rows stand in lane-number order, then lanes with no number in the record's order, and each row's
  name starts with its lane number, while the merge order still shows in the main line's ticks and each lane keeps its
  colour.

### V26-4446. Don't count a lead as listening when its wakes reach nobody

Lane 1, tier 1, after V26-4415. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `skills/orchestrate-work/references/wait-words.json`, `tests/test_lead_wait.py`,
`tests/test_waits.py`, `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery.py` and
`tests/test_run_delivery_supervisor.py`.

Added on 2026-12-25 by the operator. In V26-4422 a ready story stood unstarted for two hours: the lead's follow
listener logged each wake, the host never passed them on, and every check said the lead was listening.

Done when:

- on a host known to report only a command's end, `lead-wait --follow` refuses or falls back to the one-shot form, and
  says why and what to run;
- on such a host, a live follow lease doesn't count as a listener for the status line, "Needs you", the live view or
  `lead.may-stop`;
- a wake unread past a configured limit is an item in "Needs you" and is marked overdue at the operator's level, even
  while a listener's lease is live, and `lead-wake` clears it;
- on a host that passes a running command's lines on, `--follow` behaves as it does today;
- the guide and the skill say which form Claude Code uses, and the printed commands match.

### V26-4457. Read a member's hosted page under a client name of its own, and say on its row when the read is refused

Lane 1, tier 1, after V26-4446. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/delivery_views_page/`, `tests/test_program_state.py`, `tests/test_program_view.py` and
`tests/test_delivery_views_page.py`.

Added on 2026-12-25 by the operator. The program page showed epic 1, which runs on another machine, at 0 of 18 and
stale since its start, while its own page said 5 of 18. `hosted_read` sends Python's default client name, which the
service in front of the hosted page answers with 403, so the row stood on the card written at the start.

Done when:

- a member's page is read from a server that refuses Python's default client name, and its row shows the page's own
  count and state;
- the client name is the same on every machine and holds no user, host or repository name;
- a read refused with a status names that status in `program-view`'s warning;
- a row standing on its member's card, or on an earlier copy, because the page couldn't be read says so on the hub, with
  the reason and the time its facts are from.

### V26-4458. Take a program's forge snapshot while some of its rows have no key

Lane 2, tier 1, not blocked. Test-first. Files: `skills/delivery-views/scripts/snapshot.py`,
`tests/test_delivery_views_snapshots.py` and `tests/test_program_view.py`.

Added on 2026-12-25 by the operator. The snapshot sorts its members' keys, and a Proposed line has none, so a program with
one stops with a `TypeError` and its lines' release states never change.

Done when:

- a program with keyed and keyless member lines gets a forge snapshot that covers each keyed one;
- a program whose lines all lack a key gets a valid snapshot with no ships, and starts no forge request for them;
- a keyed member that has reached the default branch reads so on the hub while other lines have no key.

### V26-4459. Don't list a program plan as one of its own epics

Lane 2, tier 1, after V26-4458. Test-first. Files: `skills/delivery-views/scripts/program.py`,
`tests/test_program_view.py` and `tests/test_program_state.py`.

Added on 2026-12-25 by the operator. Previewing a program plan publishes a planning card whose plan and program are both
that plan, and `match_claims` reads it as a delivery no row names. Both hubs of this program showed it as a "plan.md" row.

Done when:

- a program whose own planning card claims it draws only its table's rows and its real members, and counts only those;
- with nothing else unplaced, that program's membership reads complete;
- a member's plan or delivery that claims the program and has no row is still drawn, marked not in the Epics table.

### V26-4447. Show the plan's decisions, and every change and call made on them, on the plan chapter

Lane 2, tier 1, after V26-4270 and V26-4460. Test-first. Files: `skills/delivery-views/`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`hosted/delivery-viewer/`, `tests/delivery_views_page/`, `tests/test_delivery_views_page.py`,
`tests/test_delivery_views_render.py`, `tests/test_delivery_views_hosted_projection.py`,
`tests/test_orchestration_render.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py` and
`tests/fixtures/journal-kinds/vectors.json`.

Added on 2026-12-25 by the operator. A changed part of the plan reads "Superseded by decision 7", a journal number, and
the plan's own decisions stop showing once it is approved. It comes after lane 1's last story, whose files it edits.
Decision 13 settles the record. The ticket's canvas settles the page, in the Line Map's own tokens:

- **On landing:** under the title, one line names a call kept for the operator that the lead made, with "Review it".
  "Changed since you approved it" follows: a row for each part, with its name, what is true now, why beneath it, and the
  date. A row that moved an operator's call to the lead carries a 7px dot in the wait colour.
- **A row, opened:** "Plan said", "Why" and "Then", the later calls that act on it, and last who, when and "in the story".
- **The Decisions fold:** a count, how many have calls since approval, and "Open all" or "Close all". A closed decision
  shows its number, title and tag, such as "Settled · Dec 25". An open one shows its rule, then each call on a 2px ink
  rule at its left.
- **A call kept for the operator and made by the lead** starts open, in a panel with a wait-colour rule and wash, headed
  "Kept for you in the plan · made by the lead".
- **Type:** the title in the display serif, all else in the sans face. Names and calls are 15px and 14px, rules and
  reasons the quieter ink at 14px, and tags, dates and bylines the muted ink at 12px or 13px.

Done when:

- a superseded part of the plan shows what changed, why, who decided and the date, and no bare journal number;
- every plan decision appears on the chapter after approval, closed by default, and opens by click and keyboard with its state announced;
- a call on a plan decision appears under that decision, with what, why, who and when, and links to its entry in the story;
- a call the lead made on a decision kept for the operator opens by default, is marked in the wait colour, and is named in the line under the title;
- routine tool-recorded decisions do not appear on the plan chapter;
- every case is pinned in the delivery views' page tests, with the Line Map tokens.

### V26-4460. Show a delivery on main from its own record, whatever its last branch was called

Lane 1, tier 1, after V26-4457. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/delivery-views/scripts/program.py`,
`skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/SKILL.md`, `tests/test_program_state.py`,
`tests/test_program_view.py`, `tests/test_run_delivery.py` and `tests/test_run_delivery_supervisor.py`.

Added on 2026-12-25 by the operator. The hub reads "On main" only from a merged pull request named `ship/<KEY>`, and an
epic with its own integration base merges through a branch its lead names by hand. `integration.landed` states the fact in
the record, but `copy_latest` runs only in the supervisor's pass, which ends at the first close, before that merge. So the
archive's `latest` copy, which the hub reads, never holds it.

Done when:

- a closed member whose record says it landed on the repository's default branch reads On main, whatever its branch
  was called and with no ship pull request;
- a landing on any other target doesn't read On main;
- a landing recorded after the supervisor stopped, and each later close, bring the archive's `latest` copy up to date;
- a member whose `latest` copy is older than its newest archive is read from that archive, so one closed before this
  change reads right;
- a member with ship pull requests reads as it does today, In QA and waiting ones included.

## Shared resources

- **With epic 4, in the same wave.** Epic 4 owns what a check's record says it read, and this epic owns what a run says
  while it goes. Both edit `run-checks` in `merge_queue.py`. Whichever integrates second takes the first's lines.
- **With epic 3.** Its `run_delivery.py` changes land first, and this epic's base is cut from main after them.
- **Browsers and ports:** the hosted browser tests run under the check lease, one lane at a time.

## Record shape and release

Two journal kinds, one local file, two claim fields and new fields in the hosted snapshot. The wave goes out as a candidate,
applied here first. The hosted service is redeployed from that candidate before any page carries the new fields, because an
older service refuses them. The release notes give adopters with their own hosted service the same order.

## Sensors

- V26-4300: `tests.test_run_delivery`, `tests.test_run_delivery_supervisor`, `tests.test_merge_queue`, `tests.test_machine`, `tests.test_journal_kinds` and
  `tests.test_journal_shape`.
- V26-4415: `tests.test_lead_wait`, `tests.test_lane_rows`, `tests.test_waits` and `tests.test_run_delivery`.
- V26-4446: `tests.test_lead_wait`, `tests.test_waits`, `tests.test_run_delivery_hooks`, `tests.test_run_delivery` and
  `tests.test_run_delivery_supervisor`.
- V26-4414, V26-4299, V26-3685 and V26-4270: `tests.test_delivery_views_page`, `tests.test_delivery_views_render`,
  `tests.test_orchestration_state`, `tests.test_delivery_views_hosted_projection`, `tests.test_delivery_views_hosted` and
  the `hosted.*` checks.
- V26-4299 and V26-4270 also: `tests.test_program_state` and `tests.test_program_view`. V26-3685 and V26-4270 also:
  `tests.test_orchestration_render`.
- V26-4457: `tests.test_program_view`, `tests.test_program_state` and `tests.test_delivery_views_page`.
- V26-4458: `tests.test_delivery_views_snapshots` and `tests.test_program_view`.
- V26-4459: `tests.test_program_view` and `tests.test_program_state`.
- V26-4460: `tests.test_program_state`, `tests.test_program_view`, `tests.test_run_delivery` and
  `tests.test_run_delivery_supervisor`.
- V26-4447: `tests.test_delivery_views_page`, `tests.test_delivery_views_render`, `tests.test_orchestration_render`,
  `tests.test_delivery_views_hosted_projection`, `tests.test_run_delivery` and `tests.test_journal_kinds`.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator approves redeploying the hosted service with the wave's candidate.

## Risks

- **More redraws before epic 2 makes them cheaper.** Decisions 6 and 11 bound them at one in five seconds here and one in
  30 for the hosted page.
- **The ledger's lock.** Reading it takes the lock every claim takes. Today's reading retries for as
  long as the lock is held. V26-3685 gives the views a reading that tries once and shows the ledger as unavailable.
- **One large page script.** Lane 2's four stories all edit `line-map.js`, so they run one after another.
