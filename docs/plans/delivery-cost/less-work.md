---
title: Make the delivery tools do less work - Plan
type: perf
date: 2026-12-26
topic: less-work
reviewSlug: delivery-cost-less-work
execution: code
status: draft
---

# Make the delivery tools do less work - Plan

## Goal

An idle delivery costs close to nothing, and a working one doesn't repeat its own reads:

- an idle hosted watcher reads its record only when a file it watches has changed, and a watcher with nothing left to send
  exits;
- a supervisor pass and a queue run each read a fact once, and the pass draws its views only when an input changed;
- a command that names no delivery doesn't ask the tracker again about one it has already seen closed.

What each does stays the same, and so does how soon it notices. This is epic 2 of the delivery-cost program
(`docs/plans/delivery-cost/plan.md`) and answers epic V26-4421.

## How it works today

Read from main at `f8966a50`, which holds epics 1, 3 and 5 and epic 4's first three stories.

- **The watcher reads everything before it asks whether anything changed.** In `hosted.py`, a monitor thread wakes every
  0.1 s. Each time, `read_terminal` reads the terminal file and `record_document` parses the whole state and journal. The
  main loop wakes about four times a second. Each time, `requested()` parses both again, and `selected_files` reads them
  through `delivery_state.read_state` and `read_journal`, which also validate them. Only then does `watch` compare
  file times and sizes, the change test. An idle watcher still sends a confirmation cut every 30 s (`CONFIRM_SECONDS`),
  through a `collect` child and a `request` child.
- **A watcher with nothing to send never exits.** It stops when its final cut publishes, its retry window ends, or its
  record or generation goes. `within_window` leaves the window open forever when the request can't be read for any
  reason but a corrupt sidecar or terminal file. `archive_status_once` counts an archive whose record holds a finished
  entry but no `hosted-terminal.json` as pending, whatever its receipt says, so `hosted-retry --pending` starts a watcher
  for it.
- **A supervisor pass reads the same facts many times.** In `one_pass` and what it calls, counted from the code:
  - the whole record is read through `load_state` about 13 times;
  - `state.json` is read about 8 more times for seat roles;
  - the binding is read 5 times and the full-health log 3 or 4 times;
  - the base head is read 5 times;
  - the base is fetched once for each merged or settled story in `clean_story` on every pass, including stories
    cleaned long ago, then twice more in `post_merge_step` and `delivery_posture`. `needs_you` reads the posture again;
  - `render_views` runs twice on every pass, once for the publishers and once for the renderers, each through a
    `render_state.py` child, whether or not any input changed.
- **A queue run does the same.** In `merge_queue.py`, `load` runs once in `prepared` and again inside each step, about
  seven times per candidate. Each run of `load` runs `guard_work_root`: two `rev-parse`, `worktree list`, `ls-files`
  twice and `check-ignore`. `load` then fetches the base and shows the binding at it. `merge` fetches the base again a
  few lines after its own `load`. Every `read_state` validates against a schema that `load_schema` reads and checks
  again on each call.
- **The tracker is asked about closed deliveries on every command.** When a command names no delivery and the branch
  and open records don't settle it, `pick_delivery` asks the tracker about each delivery file without a local
  `closed.json`, one at a time. `tracker_closed` keeps an answer only for the length of the command.

## What it costs

On Olorin on 2026-12-26, at `a39e022d` for the reads and on the installed generation for the command. Between
`a39e022d` and `f8966a50` only epic 4's sealed checkouts changed these files, and none of the reads below.

| Cost | Evidence |
| --- | --- |
| One parse of a record | V26-4253's archive, 1,861 entries (state 2.9 MB, journal 1.6 MB): `read_state` 112 ms and `read_journal` 256 ms of CPU, `record_document` 20 ms. V26-4420's record, 492 entries: 23 ms, 35 ms and 4 ms. |
| An idle watcher | About four validated reads and fourteen unvalidated parses a second. That is roughly 29% of a core on a 492-entry record, and the whole loop on V26-4253's. It's worked out from the parse times, not timed live: V26-4366 measured 35 to 52%. The three program-hub watchers running now average about 1% of a core over 32 hours. |
| A retry | V26-4366's comment: one `hosted-retry --pending` started twelve watchers at 13 to 54% of a core each, and none exited. |
| A supervisor pass | V26-4281's profile: about 5.3 s a pass, 164 child processes, 77 of them `git`, and `render_views` at 0.26 s a call. |
| A queue run | V26-4281's profile: about 13 s and 160 `git` calls a run. `load` took 28.7 s of 80.7 s, 12.9 s of it in `guard_work_root`. `read_state` ran 684 times and `load_schema` 1,521 times. |
| A command that names no delivery | `run_delivery.py lead-hints` from the main checkout took 61.6 s, 16.2 s of it CPU, only to refuse: five deliveries aren't known to be closed. 70 delivery files, 12 with a local closed marker, so up to 58 tracker calls in a row. |

## Scope

- The stories below. They change no record shape, binding key or journal kind.
- The watcher's own cost, and which archives a retry starts a watcher for.
- Not the pages or what they show.

## Decisions recorded here

1. **What a read is keyed by.** A file read that is kept is kept under the file's `(st_ino, st_mtime_ns, st_size)`,
   taken with `fstat` on the descriptor it is read from, before the read, so a key never names a newer file than the
   parse it keeps. It is read again when any of them differs. The state and the sidecars are replaced on every write, and
   the journal and the lane changes are appended to, which always changes the size, so every write changes the key. A
   kept parse is handed out as a copy, so no caller sees another's changes. A git answer that is kept is kept under the
   commit it names, never under a ref. Each lane that adds a cache tests these three properties for it: a replace with
   the same size and time but a new inode is read again, a replace between taking the key and the read's return is read
   again next time, and a caller that changes what it was handed leaves the next caller's copy untouched.
2. **Two reads are never kept across a wait or a write: the base head and the state about to change.** The base head is
   read again after any wait, any child process that may move it, and any write. Within a step with neither, one read
   serves. The state a step is about to change is read under the same rule as today, at the step that changes it.
   Decision 1 doesn't widen this: a key that hasn't changed lets the copy stand only where today's code has no wait or
   write between the two reads.
3. **The watcher asks first, then reads.** Each pass compares the keys of the files `selected_files` names, plus the
   terminal file, the notice file and the retry file, and reads only those whose key changed. The key is taken with
   `lstat`, and `selected_files`' link and containment checks, which cost no read, still run on every pass, so a file
   swapped for a link is refused with `source_path` on the next pass, as today. The monitor thread does the
   same for the terminal check. The timers stay at 0.1 s and 0.25 s, so it notices a new entry, a stop, a retry or a
   removed record no later than today. The confirmation cut every 30 s stays, because the lane run file and the machine
   reach the page only through it. If the story's measurement shows it alone keeps the watcher over 2% of a core, the
   lane stops and the lead decides.
4. **A watcher with nothing to send exits.** An archive's watcher exits when its final cut has published, its window has
   ended, or its request can't be read for any reason, and the window's end no longer depends on reading the request. An
   archive with a terminal file is pending only when that file says its final cut is owed and not published. A finished
   entry with no terminal file is not pending only when the identity's `receipt` holds a cut of the finished record, taken
   after its finished entry. One taken before the close stays pending, and `retry_archive` creates its request as it
   does today. A live delivery's watcher keeps running while its record is open, whether or not its request can be read.
5. **A pass reads its facts into one place.** `one_pass` holds the pass's reads in one object, which each step asks
   instead of reading:
   - the binding and the plan, kept under decision 1;
   - the record, kept under decision 1, so a step sees what an earlier step wrote;
   - seat roles, read again under the lock where `target_settles` reads them today;
   - the base head, under decision 2;
   - the posture, worked out once per base head;
   - the full-health log, read again after `start_full_health` returns.
   The step names and their order stay the same.
6. **A story already cleaned isn't cleaned again.** `clean_story` skips a story the journal shows as `cleanup.done`
   whose branch is still gone: its checkout, read from the file system, its local branch, read for every cleaned story
   through one `git for-each-ref refs/heads` per pass, so a packed ref counts, and its remote branch, read through one
   `git ls-remote` per pass. The stories it does clean share one base fetch. A story whose
   checkout, local branch or remote branch came back is cleaned again, and reported as today.
7. **A pass draws its views only when an input changed.** The render step's key is what the live view's
   `record_key`, `paced_key` and `store_key` in `render_state.py` return, which it already redraws on, plus the
   binding's `state` member and the generation. The step calls the same code, moved out of the live server's class where
   it has to be, rather than keeping a second list, so a file the renderers come to read is keyed with it.
   - Three files the pass itself rewrites on every pass, `peer-waits.json`, `lane-changes.json` and `needs-you.json`,
     are keyed by their content without `at`, `pass` and `staleAfter`. `needs-you.json` joins the key, because the line
     map draws its "Needs you" list from it.
   - A draw is forced when the `staleAfter` of the "Needs you" list last drawn falls before the next pass is due, so a
     drawn page never shows a running supervisor as out of date.
   - The render key otherwise keys files by size and time, as the live view does, without decision 1's inode; the forced
     draws bound what that can miss.
   - The step skips the child when the key matches the last draw and no draw is forced, and its log line says it skipped.
   - The publish step's inputs are `state.json`, `journal.jsonl` and each publisher's retry file. It runs whenever they
     changed, the last publisher run did not exit 0, or a publisher left its retry file, such as `tracker-publisher.json`,
     so a retry waits one pass, as today. A forced draw stays: `lead-run`
   before a close, `view` and any command that renders today on purpose. A pass draws at least once every ten minutes
   whatever the key says, which bounds what a page can lag if the key misses a change by mistake.
8. **A queue run guards once and checks again before each delete.** A run is one serve turn's `Runner`.
   `guard_work_root` runs in full at the run's first `load`, and again when a binding read at a new base names another
   `workRoot`. Before each delete, of `workRoot/checkouts`
   in `start()` and of the hooks folder, the two conditions another process can change are checked again: no foreign
   checkout under `workRoot`, and no link in its place. Every refusal it has today stays.
9. **A queue run keeps what can't change.** The schema is read and checked once per file key, a binding once per commit
   with its errors, branch-name validity once per name, and the top level once per run. `prepared` runs `load`, then
   `start()`, then the step. `start()` writes only under `workRoot`, not the base or the state, so it counts as neither a
   wait nor a write, and the step's own `load` reuses the one `prepared` just did. A base that moves after that load is
   caught where a move during the step is caught today: the push is refused unless it fast-forwards, and the candidate
   syncs again. `release` pushes nothing, so it loads again rather than reuse. Any other wait, or a write to the state, between the two loads makes the step load again. A base fetch
   with no wait or write since the last one, in the same step, isn't repeated.
10. **A closed tracker answer is kept until the delivery reopens.** When the tracker says a delivery is completed or
    cancelled, run-delivery keeps that in the repository's common git directory, at `run-delivery/tracker-closed/<key>.json`,
    which every checkout of the repository shares and none tracks. It holds the answer, when it was asked and the blob
    of the delivery file. Writing it never creates a record folder or a lead checkout path, so a delivery that reopens
    can still have its lead checkout made. `not_known_closed` treats a kept answer as known closed. It asks
    again when the delivery file's blob differs, the record holds a reopening after the close, or the command names the
    delivery. An open answer and a failed ask are never kept.

## Reads removed, and what a stale one would break

| Read | Where | Kept under | If it were stale |
| --- | --- | --- | --- |
| Record parse in the watcher's monitor | `read_terminal` | decision 1 | A close would publish as an ordinary cut and the window would not start. A changed file always changes the key. |
| Record parse in `requested()` and `selected_files` | `watch` | decision 1 | A new entry or review artifact would not reach the page. The key changes with every append. |
| `load_state` in each pass step | `one_pass` | decision 1 | A step would miss what an earlier step journalled: a `lane.assigned` twice, a `finish.met` missed, a settled need still listed. |
| Seat roles | `seat_roles`, `shared_seat` | decision 1, and under the lock as today | A machine could run a step for a delivery handed over mid-pass. `target_settles` keeps its read under the lock. |
| Binding and plan | every step | decision 1 | An edit would show one pass later. |
| Posture | `delivery_posture` | the base head | A focused posture would skip or run fullHealth wrongly, or the base-broken item would hold the close wrongly. It's worked out again when the head moves. |
| Base fetch per cleaned story | `clean_story` | one per pass | A story cleaned on a stale base would leave its branch for another pass. |
| Full-health log | `post_merge_step`, `needs_you` | read again after any launch | "fullHealth at head" would name a stale result. |
| The render children | publish and render steps | decision 7 | A page would lag. The ten-minute draw bounds it. |
| `load` repeated in a step | `prepared` then the step | decision 9 | The step would act on a binding or base from before a wait. It is reused only with no wait or write between. |
| `guard_work_root` in every `load` | `load` | decision 8 | `start()` could delete through a link planted mid-run, or miss a checkout added under `workRoot`. Both are checked again before each delete. |
| `load_schema` | `read_state`, `read_journal`, `binding_errors` | file key | A schema swapped mid-run would validate against the old one. |
| Binding at a commit | `read_binding` | commit | None: a commit can't change. |
| Branch-name validity | `valid_branch` | name | None: it's a pure function of the name. |
| Tracker answer for a closed delivery | `tracker_closed` | decision 10 | A reopened delivery would be skipped. The kept answer is dropped when its file or record shows a reopening, and naming the delivery always works. A delivery reopened only in the tracker, with no record here and an unchanged file, stays known closed until a command names it, as `closed.json` already does. |

The base head, the candidate branch, `item()` in each step, `write`'s version check, the refused-stop and overtaken
reads, serve's reads while it waits, `require_queue`, the tracker parent, the live flakes and known failures, the lane
ownership and regions are all still read where they are today.

## Out of scope

- What any page shows, and how often a browser asks.
- The confirmation cut's 30 s, unless decision 3's measurement fails.
- The sealed checkouts epic 4 adds, and the cost of the checks themselves.
- Caching across processes, except decision 10's tracker answer.
- Asking the tracker about several deliveries at once.
- Hosted publishing faults: V26-4392 and V26-4413.

## Docs response

Required. The run-delivery page says what a pass reads once and when it skips a draw, and with `references/config.md`
where a closed tracker answer is kept and how to make a command ask again. The orchestration guide says what a queue
run reads once and when it guards the work folder. The delivery-views page says when a watcher exits and what a retry
counts as pending. Each story carries its own part.

## Finish line

1. On a record of at least 900 journal entries, an idle delivery's watcher averages under 2% of a core over ten minutes.
   The same watcher, on the same record, notices a new journal entry, a stop, a retry and a removed record no later than
   the watcher at `145d96fb`, measured in the same session. Both publish to a stub endpoint, not the hosted service.
2. `hosted-retry --pending` over archives of which some owe a final cut starts a watcher only for those. Each one exits
   when its cut publishes or its window ends, including one whose request can't be read, and none runs longer than its
   window.
3. A supervisor pass over a record that hasn't changed starts no publish child, and starts a render child only when the
   drawn "Needs you" list would go stale before the next pass. A pass after a change draws. The
   pass's `git` and child-process counts at the base and the head are recorded, and the head's are lower.
4. `tests.test_run_delivery_supervisor` and `tests.test_merge_queue` each take fewer unit-seconds at the head than at the
   base, with `--workers 4` and `run-tests.py --timings`, and the change records both numbers.
5. A queue run runs `guard_work_root` once, and every refusal it has holds. A checkout or link planted under `workRoot`
   after the first guard is refused before the next delete.
6. In the pass and in the queue, each read that decision 2 and the paragraph after the table keep fresh has a test where it
   changes between two reads and the second sees it: the base head across the full-health wait and across a queue
   merge, the state after an earlier step's write, the seat roles after a hand-over, the posture after a base move, the
   full-health log after a launch, the state between `prepared` and its step when a write lies between, the base at
   `release`, and a lane's hand-off during serve's wait.
7. From the main checkout, the command that took 61.6 s asks the tracker about no delivery it has seen closed. Its second
   run makes no tracker call for one, and a reopened delivery is asked about again.
8. Every existing test passes, with only the pins each story lists re-derived, and no assertion is lost: each story's
   hand-off lists every test it changed with what that test asserted before and after, and the lead checks the list
   against the diff.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4366 | `skills/delivery-views/scripts/hosted.py`, `skills/delivery-views/SKILL.md`, `tests/test_delivery_views_hosted.py`, `tests/test_run_delivery_hosted.py` |
| 1 | 2 | V26-4281, V26-4258 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py`, `tests/test_lane_changes.py` |
| 1 | 3 | V26-4480 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py`, `tests/test_orchestration_state.py` |

`provenance.lock.json` is refreshed by whichever lane changes a listed file.

## Stories

### V26-4366. Read the record only when it changed, and let a watcher with nothing to send exit

Lane 1, tier 1, not blocked. Characterization-first. Files: `skills/delivery-views/scripts/hosted.py`,
`skills/delivery-views/SKILL.md`, `tests/test_delivery_views_hosted.py` and `tests/test_run_delivery_hosted.py`.

Decisions 1, 3 and 4.

Done when:

- before the change, a test records how many times an idle pass parses the state and the journal, and the
  measurement of finish line 1 runs at `145d96fb` and at the base;
- after it, an idle pass parses neither, and finish line 1 holds against the same `145d96fb` run, in the same session;
- each of a new entry, a review artifact, a stop, a retry, a removed record, a removed generation, a changed config and
  a close reaches the watcher as fast as before, each in its own test;
- finish line 2 holds, with an unreadable request among the archives, and an archive closed without a final request,
  whose receipt predates the close, is still retried;
- an archive with a finished entry, no `hosted-terminal.json` and an identity `receipt` holding a cut of the finished
  record, taken after its finished entry, is not pending, and `hosted-retry --pending` starts no watcher for it;
- a live delivery's watcher whose request can't be read keeps running while its record is open;
- a canonical file swapped for a link to itself mid-watch is refused with `source_path` on the next pass;
- the existing schedule, collection, process and survival tests pass unchanged.

Scenarios:

- a file replaced with the same size and time but a new inode is read again;
- a caller that changes the parse it was handed leaves the next caller's untouched;
- a file replaced after its bytes are read but before the read returns is read again on the next pass;
- a journal append is published within the debounce, and an idle minute publishes only confirmations.

### V26-4281. Read each fact once in a supervisor pass, and draw only on a change

Lane 2, tier 1, not blocked. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py` and
`tests/test_lane_changes.py`.

Decisions 1, 2, 5, 6 and 7.

Done when:

- before the change, a test counts a pass's `git` calls, child processes and record reads on a fixture record, and its
  numbers at the base are recorded;
- after it, the same test shows each fact in the table read once per pass where no wait or write lies between, and
  finish lines 3 and 4 hold for the supervisor;
- a base moved by the queue during the full-health wait is seen by `needs_you`, a write by an earlier step is seen by a
  later one, and a seat handed over mid-pass stops the step it governs;
- a pass that launches fullHealth reports the log that launch wrote, and a base head moved mid-pass gives the posture at
  the new head, in a fixture where the two heads' postures differ;
- a story already cleaned costs no `git` call beyond the pass's one shared `for-each-ref` and `ls-remote`, and one whose
  checkout, local branch or remote branch came back is cleaned again, a local branch that came back packed by
  `git pack-refs --all` included;
- each input the render key covers, changed alone, `plan.json` and `suite-progress.json` among them, draws on the next
  pass; a test that records every file the render child opens under the state folder finds each in the key; an
  unchanged pass doesn't draw and logs that it skipped; and ten minutes without a draw forces one;
- on an idle delivery whose passes rewrite `peer-waits.json`, `lane-changes.json` and `needs-you.json` with only new
  times, the drawn line map never shows "Last update … ago" while the supervisor runs, and a pass whose needs items
  change draws;
- a publisher that failed, or left its retry file, runs again on the next pass;
- each cache the story adds under decision 1 has decision 1's three tests;
- the step table, the render halves and the lane-changes reuse tests pass unchanged.

### V26-4258. Keep a closed tracker answer until the delivery reopens

Lane 2, tier 1, after V26-4281. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md` and `tests/test_run_delivery.py`.

Decision 10.

Done when:

- a closed answer is kept, and the next command makes no tracker call for that delivery;
- an open answer and a failed ask aren't kept;
- a changed delivery file, a reopening in the record and a command naming the delivery each ask again;
- a cancelled answer is kept as a completed one is;
- a kept answer for a delivery with no record here creates no folder under the lanes folder;
- an answer kept from one checkout is read from a lane worktree of the same repository;
- finish line 7 holds from the main checkout;
- `RunDeliveryDefaultDeliveryTests` passes unchanged.

### V26-4480. Read each fact once in a merge queue run, and guard the work folder before each delete

Lane 3, tier 1, not blocked. Characterization-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_merge_queue.py` and `tests/test_orchestration_state.py`.

Decisions 1, 2, 8 and 9.

Done when:

- before the change, a test counts a run's `git` calls, `load` runs and schema reads for one candidate, and its numbers
  at the base are recorded;
- after it, finish lines 4 and 5 hold for the queue;
- every `WorkRootSafetyTests` refusal holds, and a checkout or a link planted after the first guard is refused before
  `start()` deletes and before the hooks folder is emptied;
- a base move mid-run whose binding names a new `workRoot` that fails one of the full guard's refusals, tracked or not
  ignored, is refused before `start()` deletes, and a new base whose binding names the same `workRoot` doesn't guard
  again;
- with nothing between `prepared` and its step, the step's `load` makes no `git` call; a base moved during `start()` is
  caught when the push is refused, and the candidate syncs again; and a state write between them makes the step load
  again;
- a lane's hand-off during serve's wait is seen by the next read;
- each cache the story adds has decision 1's three tests, and `release` after a base move sees the new base;
- a schema file replaced mid-run is read again, and a binding at a commit is read once;
- every existing queue test passes unchanged.

## Shared resources

- **With epic 6.** It cuts the suite's own time and starts after this epic. Its stories that only edit tests may run
  beside this one on the operator's word.
- **`run_delivery.py`** is lane 2's alone in this epic. Lane 1's retry fix stays in `hosted.py`, where `archive_status`
  lives, so no lane shares the file.
- **The watcher measurement** holds the machine while it runs: a ten-minute CPU average beside a full suite measures the
  suite. It runs under an exclusive claim.

## Record shape and release

No record, binding or journal shape changes. The kept tracker answer is a new local file beside `closed.json` and
leaves the repository untracked, as `flow-log/` is. A patch release carries the epic, with no candidate.

## Sensors

- V26-4366: `tests.test_delivery_views_hosted`, `tests.test_run_delivery_hosted`,
  `tests.test_delivery_views_hosted_projection` and `tests.test_siblings`.
- V26-4281: `tests.test_run_delivery_supervisor`, `tests.test_run_delivery`, `tests.test_lane_changes` and
  `tests.test_collab_colead_runtime`.
- V26-4258: `tests.test_run_delivery`.
- V26-4480: `tests.test_merge_queue`, `tests.test_orchestration_state`, `tests.test_shared_outputs`,
  `tests.test_collab_colead`, `tests.test_lane_rows` and `tests.test_run_delivery_peers`.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite on Olorin, and finish line 1's measurement.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator approves the patch release that carries it.

## Risks

- **A kept read that misses a change.** Decision 1 keys a read by inode, time and size, and every writer replaces the
  file. A writer that edits in place within one clock tick would be missed. The stories test the writers they rely on.
  Decision 7's ten-minute draw bounds what a page can lag.
- **Fewer reads, still slow.** The suite's time is mostly the processes tests start, so epic 6 measures what this epic
  leaves. Finish line 4 is judged on unit-seconds, not on the wall time of the suite.
- **New tests against the budget.** Each story adds counting tests. Each keeps its module's net unit-seconds level, or
  says why not. A miss of finish line 4 isn't excused this way: it stops the lane for the lead's ruling.
- **The confirmation cut.** If it alone costs over 2% of a core on a large record, decision 3 stops the lane for a
  ruling, rather than dropping it in passing.
