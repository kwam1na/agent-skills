---
title: Make every test hold on a busy machine - Plan
type: fix
date: 2026-12-24
topic: steady-tests
reviewSlug: delivery-cost-steady-tests
execution: code
status: draft
---

# Make every test hold on a busy machine - Plan

## Goal

No open load-sensitive test decides its verdict by how busy the machine is, and the program has one measured baseline:

- each open load-flake waits on a condition it controls, and closes on evidence taken under load;
- the hosted server handles a stop signal from the moment it says it is listening, and a full-health lock names the
  queue hand-over that holds it;
- one idle full suite on Olorin records its times and every test id it ran or skipped, for epics 2 and 6;
- tickets that later work overtook are closed with their evidence.

This is epic 1 of the delivery-cost program (`docs/plans/delivery-cost/plan.md`) and answers epic V26-4420.

## How it works today

Read from main at `145d96fb`.

- **Reads that come too early.** `SupervisorNodeTests` reads `lock_of(fx)["address"]` once, while `write_lock`
  truncates the file before writing it (V26-4328). `LiveViewAddressTests` reads the supervisor log as soon as
  `lead-run --resume` returns (V26-4267). `OwnedProcessTests` waits for a pid marker to exist, then reads it before
  the child has written it (V26-4407).
- **A second start that finds the first alive.** `LeadListenerTests` calls `stop_supervisors`, which kills a group and
  returns without waiting for the lock to be free. A later resume exited 2, "a supervisor already runs" (V26-4388).
  Which process held the lock isn't established.
- **An adopted run verified twice.** The killed-supervisor row saw two `base.verified` entries where it expects one
  (V26-4389). It already uses the `gated` run, so the cause is unknown and may be in the product.
- **A helper that acts when its wait expires.** `StoppedBaseRerunTests.when` calls its action at its deadline even when
  the condition never held (V26-4278).
- **Wall-clock bounds.** The hosted close row allows 2.5s and 1s (V26-4297), the upgrade-writer row 5s (V26-4280), the
  two-machine rows 10s, `REACH_SECONDS` (V26-4275, V26-4266). `EventTests` and `QuietLaneTests` give a real wait
  process a fixed time (V26-4264). The base-change row waits on real processes, with no recorded cause (V26-4405).
- **A minimum that goes unmeasured.** The skeleton-bar browser test skips the 400ms check when the page draws 395ms or
  more after the bar shows, and its result doesn't say so (V26-4277).
- **A lost count read as zero.** `scripts/measure-test-writes.py` reports a run as whole when FSEvents lost one unit's
  events (V26-4283).
- **Two product faults.** `main` in `hosted/delivery-viewer/src/node/main.ts` prints "listening" before it installs its
  signal handlers (V26-4391). `give_queue` in `run_delivery.py` takes the full-health lock and leaves the last run's
  record in it, so a pass reports that run as running, and `stop_full_health_run` waits 10s and refuses (V26-4303).
- **Already fixed.** V26-4273's fix (`aaf58f99`) gives the peers row limits no machine reaches and pins them. V26-4160
  reports the same row and cause.
- **The timings file has no skipped ids.** `scripts/run-tests.py --timings` writes each test's time and the number of
  tests, but keeps skips only as a count.

## Scope

- The stories below, their tests and fixtures, the two product faults, and the runner's record of skipped ids.
- Closing the overtaken and duplicate tickets.

## Decisions recorded here

1. **What closes a load-flake.** The rule is decision 4 of `docs/plans/workflow-hardening/suite-budget.md`. "Under
   load" means beside a load run: a full suite of the same commit at `--workers 6`, in a detached checkout, started
   under `run_delivery.py claim --slots 6 --label <KEY>-load`.
   - **Fixed:** the test fails at least once in up to ten runs at the base under load, then passes in a row under the
     same load at the fix. The number of passes is ten, or more when the base failed rarely: 10 for four or more
     failures in ten, 20 for two or three, 30 for one.
   - **Obsolete:** ten passes at the base, and a positive control failing in the same session at the same base.
   - **Neither:** the ticket stays open in the epic, with what was run.
   An idle run closes nothing. Neither does moving a unit to `serial`, or a wider bound alone. Each session records the
   commit, the load run's pid, and the five-minute load at its start and end, in the story's `load-evidence.md` and a
   ticket comment. A ticket's own stricter criterion still applies (V26-4264 and V26-4407: five runs in a row at load
   40 or more with `--workers 4`; V26-4389: ten beside `--workers 8`).
2. **A forced interleaving is the first proof.** Where the cause is an ordering, the story first makes it happen every
   time, with a held write, a delayed child or a gate, and shows the old test failing on it. That proof stands beside
   decision 1's evidence and doesn't replace it.
3. **The fix keeps its teeth.** Each changed test names, in its docstring or a comment, the defect it guards. The story
   runs a mutant with that defect and shows the test failing.
4. **A product cause is fixed in the product.** If a flake's cause turns out to be in a skill, the lane stops and tells
   the lead, who adds the file to the lane or files the fault. The test isn't changed to hide it.
5. **The baseline comes first.** The runner change merges, then one full suite runs on Olorin with nothing else running,
   before any other story merges. It runs at the integration base's head, `--workers 4`, with `--timings` and the
   budget. A failure in it is recorded, not rerun away. The operator is shown the wall time beside 3,000s and 3,300s.
6. **Two-machine convergence.** V26-4266 measures first and changes no bound. From its times the lead records one of two
   outcomes for V26-4275: the sync is as fast as its poll allows and the row waits on the entry it needs, with a bound
   derived from the measured tick; or the product is slow, which is filed as a finding and the row keeps failing on it.
7. **V26-4303 is confirmed first.** #716 may have narrowed it. If its two symptoms don't reproduce at the base, with the
   lock held by a give and an old record in the file, it closes with that test kept as a pin.
8. **V26-4283 reads its canaries before the per-unit filter,** so the `units/0` mutant still fails its case.
9. **Epic 1 runs on Olorin,** where its baseline and load evidence belong. One load session runs at a time.

## Out of scope

- Making the suite faster (epic 6), beyond splitting the class V26-4280 names.
- Raising any number in `tests/suite-budget.json`, or adding a unit to its `serial` list.
- V26-4392 and V26-4413, which the program plan leaves out.

## Docs response

Required. The solution note `docs/solutions/runtime-errors/tests-that-read-the-hosts-load-2026-11-18.md` gains the
patterns this epic settles: wait for content, not for a file; and don't act when a wait expires. The baseline story
carries `AGENTS.md`'s line on the timings file. The hosted service's behaviour matches its docs once V26-4391 lands.

## Finish line

1. The baseline is committed: the commit, machine, wall time, unit and serial times, and every test id run and skipped.
   It was taken on Olorin with nothing else running, before any other story merged.
2. The operator has confirmed or changed the 3,000s target and the 3,300s budget from it.
3. Every load-flake story is Done on decision 1's evidence, closed as obsolete with its control, or still open in the
   epic with what was run. None closed on an idle run, a wider bound alone, or a move to `serial`.
4. Every changed test names its defect and fails on a mutant with that defect.
5. A signal sent the moment the hosted server announces itself makes it exit 0.
6. While a give holds the full-health lock, a pass names the give, and `stop_full_health_run` doesn't stop or wait on a
   run that isn't there.
7. V26-4266's times are posted and V26-4275 follows decision 6.
8. A second full suite passes on Olorin at the integration candidate while a load run occupies the machine, apart from
   the units listed `serial` at `145d96fb`. A test left open under item 3 is named beside the result.
9. The overtaken and duplicate tickets are closed, each with its reason.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | BASE-1 | `scripts/run-tests.py`, `tests/test_run_tests.py`, `docs/plans/delivery-cost/baseline/`, `AGENTS.md` |
| 2 | 1 | V26-4388, V26-4389, V26-4328, V26-4267, V26-4303 | `tests/test_run_delivery_supervisor.py`, `skills/run-delivery/scripts/run_delivery.py`, `provenance.lock.json` |
| 2 | 2 | V26-4391, V26-4277, V26-4407, V26-4297, V26-4405 | `hosted/delivery-viewer/src/node/main.ts`, `hosted/delivery-viewer/test/`, `tests/test_run_delivery_hosted.py` |
| 2 | 3 | V26-4266, V26-4275, V26-4278, V26-4280, V26-4264, V26-4283, V26-4257 | `tests/test_collab_two_machines.py`, `tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `tests/test_lead_wait.py`, `scripts/measure-test-writes.py`, `tests/test_measure_test_writes.py`, `tests/delivery_views_page/`, `docs/solutions/runtime-errors/` |

## Stories

### BASE-1. Record the program's baseline, with every test id run and skipped

Lane 1, tier 1, not blocked. Test-first. Files: `scripts/run-tests.py`, `tests/test_run_tests.py`,
`docs/plans/delivery-cost/baseline/` and `AGENTS.md`.

`--timings` gains `skippedTests`, each skipped id with its reason; a class or module skipped whole is listed by its own
id. The lead then runs decision 5's suite on the merged base and commits the result.

Done when:

- the timings file lists every skipped id, and the ids run and skipped together match what `--list` discovers;
- a skipped test, class and module each appear in it, and a reader of today's keys reads the same values;
- the baseline is committed with its commit, machine, load at start and end, and exit code.

### V26-4388. Make the lead listener test wait for its first supervisor to stop before resuming

Lane 1, tier 2, after BASE-1. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Done when:

- the evidence names which process held the lock at the failing resume;
- the row waits until the supervisor it stopped is gone and its lock is free;
- it still fails when a resume succeeds beside a live supervisor, and keeps its wait-command assertions.

### V26-4389. Make the killed-supervisor adoption row steady

Lane 1, tier 2, after V26-4388. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Done when:

- the evidence says how two `base.verified` entries came about, in the fixture or in the product (decision 4);
- the row waits on the first supervisor's exit and the second's adoption;
- a mutant that verifies the adopted run again fails it.

### V26-4328. Wait for the supervisor lock's address before reading it

Lane 1, tier 2, after V26-4389. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Done when:

- a lock held empty between truncate and write no longer errors the row;
- a supervisor that never records an address still fails it.

### V26-4267. Wait for the live view's fallback line in the supervisor log

Lane 1, tier 2, after V26-4328. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Done when:

- a log line written late no longer fails the row;
- a supervisor that never writes the line, or names another holder, still does.

### V26-4303. Name the give that holds the full-health lock

Lane 1, tier 2, after V26-4267. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_run_delivery_supervisor.py` and `provenance.lock.json`.

Done when:

- decision 7's confirmation is recorded;
- during a give, a pass says the queue is being handed over and names no run;
- `stop_full_health_run` returns without signalling any process, and the last run's result stays readable after the
  give, whether it succeeds, is refused or is killed.

### V26-4391. Install the hosted server's signal handlers before it says it is listening

Lane 2, tier 2, after BASE-1. Test-first. Files: `hosted/delivery-viewer/src/node/main.ts` and
`hosted/delivery-viewer/test/`.

Carries V26-4284.

Done when:

- a signal sent on the "listening" line exits 0, for SIGTERM and SIGINT, with the announcement held open so that the old
  order fails every time;
- a signal during start-up closes what was opened and exits 0;
- a request in flight at the signal still finishes.

### V26-4277. Always measure the pending bar's 400ms minimum

Lane 2, tier 2, after V26-4391. Characterization-first. Files: `hosted/delivery-viewer/test/`.

Carries V26-4310. The test controls when the snapshot is released and when the page draws, through an exposed binding.

Done when:

- no run passes without measuring the minimum;
- a viewer that drops the bar at 300ms fails it, in Chromium and WebKit.

### V26-4407. Read the hanging child's pid only once it is written

Lane 2, tier 2, after V26-4277. Characterization-first. Files: `tests/test_run_delivery_hosted.py`.

Done when:

- the child writes its marker whole, by rename, or the row waits for a pid in it;
- a child left running past the terminal deadline still fails the row.

### V26-4297. Judge the hosted close by its receipt and its own budget

Lane 2, tier 2, after V26-4407. Characterization-first. Files: `tests/test_run_delivery_hosted.py`.

The row gives the close a clock or a receiver it controls, so a slow machine can't use up the budget it asserts on.

Done when:

- the published case waits on the receipt, and the unavailable case ends by its own deadline;
- a close that ignores its `seconds` budget still fails the row.

### V26-4405. Make the base-change restart row steady

Lane 2, tier 2, after V26-4297. Characterization-first. Files: `tests/test_run_delivery_hosted.py`.

Done when:

- the evidence names which wait expired;
- a restart that never hands the token over, or publishes no new cut, still fails the row.

### V26-4266. Measure how long the two machines take to converge

Lane 3, tier 2, after BASE-1. Characterization-first. Files: `tests/test_collab_two_machines.py`.

Done when:

- each convergence step's seconds, over ten runs under load, are posted on the ticket;
- decision 6's outcome is recorded.

### V26-4275. Follow the measured convergence in the first-draft row

Lane 3, tier 2, after V26-4266. Characterization-first. Files: `tests/test_collab_two_machines.py`.

Carries V26-4404.

Done when:

- the row follows decision 6's outcome;
- records that never converge, and a sync loop that stops after the merge, each still fail it.

### V26-4278. Act in the stopped re-run row only once its pid file is there

Lane 3, tier 2, after V26-4275. Characterization-first. Files: `tests/test_merge_queue.py`.

Done when:

- `when` fails the test, naming what it waited for, when its condition never holds, and never acts then;
- every other user of `when` still passes;
- a queue that journals a second break still fails the row.

### V26-4280. Judge the upgrade writer's wait by its cause, and split the characterization class

Lane 3, tier 2, after V26-4278. Characterization-first. Files: `tests/test_run_delivery.py`.

Done when:

- the row asserts the refusal, the holder it names and the bound it waited, and a writer that ignores its bound still
  fails;
- each unit of the split class fits under 450s in an idle run, and every test id it held is still run, listed old to new.

### V26-4264. Give the lead-wait rows a process that can't expire first

Lane 3, tier 2, after V26-4280. Characterization-first. Files: `tests/test_lead_wait.py`.

Done when:

- the rows wait for the wait process to say it is listening before they journal, and it lasts until the event;
- a wait that misses its event still fails them.

### V26-4283. Say when a unit's file events were lost

Lane 3, tier 2, after V26-4264. Test-first. Files: `scripts/measure-test-writes.py` and
`tests/test_measure_test_writes.py`.

Done when:

- a run that lost one unit's events carries a caveat naming that unit;
- the `units/0` mutant still fails the case, naming the module (decision 8);
- ten loaded runs hold passes and skips only.

### V26-4257. Close the last overtaken tickets on evidence

Lane 3, tier 2, after V26-4283. Characterization-first. Files: `tests/delivery_views_page/` and
`docs/solutions/runtime-errors/`.

Carries V26-4160, whose fix has landed, and the solution note.

Done when:

- the navigation page file has ten passes under load beside a failing control, or is fixed under decision 1;
- the peers row fails under load at `aaf58f99^` and passes in a row at the base;
- the solution note holds the patterns the Docs response names.

## Tracker changes before setup

- **File BASE-1** through the ticketing skill once this plan is approved, and put its key in place of `BASE-1` here.
- **Close as duplicates:** V26-4404 into V26-4275, V26-4284 into V26-4391, V26-4310 into V26-4277, V26-4268 into
  V26-4166. The story named carries the duplicate's criteria.
- **Close with the evidence their comments hold:** V26-4282 (fixed by #716), V26-4092 and V26-3705 (obsolete), V26-4166
  and V26-3929 (V26-4191's session: 20 of 20 under load at the fix, failing at the base).
- V26-4273 is Done already.

## Shared resources

- **Load runs** hold six machine slots. Lanes take turns through the claim, and nothing else timed runs beside one.
- **The baseline** needs the whole machine: no lane starts until it has recorded.
- **Browsers and fixed ports:** the hosted browser and node tests run under the check lease, as today.
- `tests/test_own_deliveries.py` and the binding belong to epic 3 this wave. This epic adds no test module.

## Record shape and release

`skippedTests` is an added key in a development file that no release carries. No record or binding changes shape. The
hosted service is redeployed with V26-4391 at the wave's release.

## Sensors

- By story: the test module it names, whole, plus decision 1's evidence.
- V26-4391 and V26-4277: the `hosted.*` checks in the binding's catalogue.
- V26-4303: `tests.test_run_delivery_supervisor` and `tests.test_run_delivery`.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: `scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on Olorin, idle, then
  finish line 8's run under load.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator confirms the suite target and budget from the baseline.
3. The operator decides any product finding that decision 4 or 6 raises and that would widen the epic.

## Risks

- **A flake that won't reproduce** stays open. The epic can finish with it open, but not claim it fixed.
- **Load evidence is slow:** each session needs a full suite beside it. One session can serve several stories of a lane
  that share a base.
- **The suite is over its budget today,** so exit 3 on the integration candidate is expected until epic 6.
