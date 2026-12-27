---
title: Bring the full suite inside a budget with headroom - Plan
type: perf
date: 2026-12-26
topic: suite-budget
reviewSlug: delivery-cost-suite-budget
execution: code
status: approved
---

# Bring the full suite inside a budget with headroom - Plan

## Goal

The full suite passes in 3,000s on Olorin with nothing else running, under a budget of 3,300s, and a story's acceptance
shows what it adds. No assertion is lost without a line saying where it went. This is epic 6 of the delivery-cost program
(`docs/plans/delivery-cost/plan.md`) and answers epic V26-4302.

The operator confirmed both numbers on 2026-12-26.

## Where it stands

The baseline is epic 1's idle run on Olorin at `66059cfc` (`baseline/README.md`): 4,021s for 6,307 tests, 15,858
unit-seconds at four workers. Epic 2 is on main since (`691e9385`). Its delivery reports the full suite at `b9c43825`,
the same content, at 3,901s for 6,669 tests; its unit-seconds and what else ran then aren't recorded here yet. At four
workers that is about 15,600 unit-seconds. A 3,000s wall needs about 12,000, so about 3,600 have to go.

Everything below was measured on 2026-12-26 on the program's other machine, 16 cores with other work running, at
`2fe43773`: main's epics plus three of epic 2's four stories. It shows where time goes. It isn't comparable with the
baseline, and its git calls went through macOS's launcher, which the suite's runner avoids, so git looks dearer here.

The six heaviest modules hold 9,547 of the baseline's 15,858 unit-seconds. Run one process each, they took 10,653s, and
8,411s of it was child processes the profile saw:

| Where | Measured |
| --- | --- |
| Starting `run_delivery.py` | 6,528 starts, 5,102s in all |
| `lead-init` alone | 947 starts, 600s |
| Classes that build three or more deliveries | 67. Their set-up commands take 2,297s, 1,933s of it in classes that don't use `kept_fixture()` |
| One start, compiled code cached as now | `run_delivery.py` 117 ms, `merge_queue.py` 129 ms, `render_state.py` 104 ms |
| The same start with a prebuilt bytecode folder too | 78 ms, 68 ms and 49 ms |
| `delivery_state.py` started by a tool | 627 for 414 tool commands in two classes, about 14% of those commands' time |
| `tests.test_merge_queue.CheckVisibilityTests` | 7,425 child processes in 67 tests, 185s of 255s |
| Repeated questions in that class whose answer can't change | 292 of 6,564 git calls, 5.6s of 283s, counted by a reviewer |

Three facts behind them:

- The set-up commands include some that a test exists to check, so the 1,933s is a ceiling, not a saving.
- `tests/cached_main.py` keeps the started script's code, but every module that script imports is compiled again on each
  start. The cache is also made afresh for each test process, and there are about 1,700 units.
- The queue profile's counter missed the queue's own git calls, which it reads through a selector. The class above was
  counted again at `run_process`.

The other 130 modules, and the class fixtures, hold about 6,300 of the baseline's unit-seconds. Nobody has profiled them
for this plan.

## What the stories can save

| Story | Estimate, unit-seconds | Rests on |
| --- | --- | --- |
| V26-4505, cheaper starts | 250 to 400 | about 40 ms on 6,528 starts, and one compile of a tool per suite rather than per unit |
| V26-4506 and V26-4507, shared set-up | 700 to 1,100 | a third to a half of the 1,933s |
| V26-4508, state calls inside the tool | 300 to 500 | the 14% above, less the calls that must stay a process |
| Overlap | -100 to -200 | a set-up that no longer runs saves no start and no state call |
| Total | 1,150 to 1,800 | |

**That is about half of the 3,600 needed.** So V26-4504 comes first and is a gate, not a formality. It measures again on
Olorin, profiles what this plan hasn't, and restates this table. If the upper end still misses the target, the lead
brings the operator the gap before tier 2 starts. The operator then adds the work V26-4504 found, changes the target, or says
to go on knowing it is expected to miss. After each tier merges, the whole suite's unit-seconds are compared with the
target again. The target isn't met by dropping assertions or by raising a limit.

### Restated from the run at `691e9385`

The idle run on Olorin at `691e9385`, main with epic 2, is checked in beside the baseline
(`baseline/timings-691e938.json`, `baseline/README.md`): 3,799s, 14,968 unit-seconds at four workers, 6,669 tests and
the baseline's two skips. Both runs took about 57s more than their unit-seconds over four, so a 3,000s wall needs about
11,770 unit-seconds: 3,200 have to go, not 3,600. The rows below are the table above, the other modules' profile
(`suite-budget.profile.md`) and the merge queue's own set-up, measured for this restatement, each saving counted once:

| Saving | Estimate, unit-seconds | Rests on |
| --- | --- | --- |
| The stories above, overlap taken out | 1,150 to 1,800 | the table above |
| The same small releases built for each test, with the core leakage scan inside them | 250 to 350 | the profile: two release builds a `lifecycle_support` test, about 1.1s, and 97 builds in `test_linear_qualification` |
| The installed release built once in each unit | 0 to 200 | the profile: 103 units, about 2.1s each. V26-4505 already counts the compile half of a unit's install |
| Other modules' deliveries set up by the real commands | 150 to 280 | the profile: `lead-init` 173s, `review-prepare` 111s, `review-reduce` 62s, `handoff` 51s, `lead-assign` 50s |
| Other modules' tool starts | 100 to 140 | the profile: the same 40 ms a start, for V26-4505 |
| The merge queue's adopters and candidates, built in each test body | 50 to 100 | below: 216s of the module's 2,009s |
| Overlap among the rows | -50 to -100 | a shared delivery set-up starts no tool and builds no release, and the installed release's build is a release build |
| Total | 1,650 to 2,770 | |

The merge queue's own set-up, profiled at `15bc246f` on Olorin, four workers, for all 641 tests: `setUp` is 1.2s and
`setUpClass` nothing. The fixture is built in each test body: 462 adopters in 46s (2,772 child processes), 793
candidates in 144s (7,403) and 330 kept copies in 27s (1,268), 216s in all. The other 1,783s of its bodies are the
queue's own commands. In a sample of three classes, 131 tests and 19,917 child processes, 71% are the queue's own git
calls: 3,885 `rev-parse --verify`, 2,706 `worktree add`, `remove`, `prune` and `list`, and 1,657 fetches. Fewer would
need a change to the merge queue itself, which no story here holds, so they are counted at nothing. Where the
candidates that two cases of a class build are the same, a class can build them once and restore them as decision 3
says, which is the 50 to 100 above.

**The upper end, 2,770, misses the 3,000s target.** It leaves 12,200 unit-seconds, about 3,107s, and the lower end leaves
13,320, about 3,387s, over the 3,300s budget. The target needs about 430 unit-seconds more than any saving found. The
merge queue's own git calls are the largest repeat left: 71% of the sample's child processes, in a module of 2,009s. Only
a change to the queue reaches them. The lead brings this to the operator before tier 2 starts.

## Decisions recorded here

1. **Unit-seconds decide a story, wall time decides the epic.** Each story records its modules' unit-seconds at its base
   and at its head, on one machine, in one session, with `run-tests.py --workers 4 --timings`. Only the last run, on
   Olorin with nothing else running, is held to the target.
2. **An id or an assertion leaves only through a list.** `docs/plans/delivery-cost/suite-budget.moved.json` names each id
   or assertion this epic removes, renames, changes or moves into a shared set-up, with where it is now, or the behaviour
   that was removed. V26-4504 adds the two checks that read it:
   - **Ids.** Every id in the baseline's `discoveredTests` or in V26-4504's own run is in the suite or in the list. An entry
     whose id is still in the suite, or whose target doesn't exist, is refused.
   - **Assertions.** `scripts/compare-test-assertions.py` reads the test modules at a base and a head, and compares each
     function's assertions, the tests' and their helpers'. It reads `self.assert*`, `self.fail`, a bare `assert`,
     `raise AssertionError`, and a call to a test helper that raises one, `expect()` included. It counts how many times
     each appears in a function. The header of every loop, condition and `with` around an assertion is part of its text,
     and so are the literal rows a loop runs over. One removed or changed is in the list or the script fails. One only
     added isn't a difference. A story whose comparison is empty says so. Reviewers read each listed target and confirm it
     holds the assertion.
3. **A shared set-up is restored, never reused as it was left.** Classes share through `kept_fixture()`, which copies the
   built folder back for each case. Each converted class passes in order, reversed and shuffled with three recorded seeds.
   A class that checks the set-up commands themselves keeps running them.
4. **Kept code is found by its source's content.** The runner makes one temporary folder for a run and removes it at the
   end. It serves every unit:
   - Repository code is kept under the sha256 of its source, as `tests/cached_main.py` does for a started script today,
     and that now covers the modules the script imports. A same-size edit with the same modification time is still seen,
     which Python's own check would miss.
   - Each unit installs its release at a new path, and today's key holds the path. The kept code drops it, and the loaded
     code takes the name of the file it was loaded for, so a traceback still names its own path.
   - The standard library's bytecode is found as today. Pointing Python at a new bytecode folder without it made starts
     slower.
5. **The proof that a tool leaves no bytecode stays real.** The kept code goes only through `tests/cached_main.py`, never
   through a `PYTHONPYCACHEPREFIX` that a tool inherits. With that variable set, a tool that lost its own guard would
   write into the folder rather than beside itself, and the tests that check it would pass. A test that starts a tool
   plainly on purpose keeps doing so.
6. **A tool calls the state module it has loaded only where a process adds nothing.** A call that relies on its own
   process, for its lock, its exit code, its timeout or its writer's identity, stays one. V26-4508 lists each call it moves and
   what that call's process gave it.
7. **The acceptance reports what a story adds, and refuses nothing.** `scripts/added-tests.py --base <commit> --timings
   <file>` counts the ids discovered at the head less those at the base, and takes seconds only for those the file ran. It
   prints one line: how many the story adds, the seconds measured, and how many weren't measured. A timings file records
   the commit it ran at, and one from another commit counts as not measured. The lane leaves its file in its checkout, the
   lead runs the script there, and `lead-accept --note <text>` puts the line in the notes `handoff.checked` already has,
   which the record and the line map already show. The tool knows nothing of this repository's runner, and no record shape
   changes.
8. **No limit rises.** `wallSeconds` and its ceiling in `tests/test_suite_budget.py` go from 3,900 to 3,300 in the
   last change, after a run on Olorin passes inside 3,000s. `serialSeconds`, `unitSeconds` and `serial` don't change.

## Out of scope

- More than four workers, a faster machine, or splitting units: none removes work.
- Removing a behaviour's only test.
- Keeping git answers in the queue. What can't change is about 2% of that class's time, near 50 unit-seconds for the
  module, and a stale answer there could merge the wrong thing.
- Fewer supervisor passes in the product, or a shorter pass interval.
- Windows, and the node and WebKit lanes.

## Docs response

Required. `AGENTS.md` takes the new budget wording, and the solution note on suite time takes how kept code
is found and what sharing saved. V26-4505 corrects that note, V26-4508 the run-delivery page, and V26-4509 the rest.

## Finish line

1. At the release commit the full suite passes on Olorin with nothing else running, in at most 3,000s, with
   `wallSeconds` at 3,300 and no limit raised.
2. That run holds every id in the baseline's `discoveredTests` and in V26-4504's run, apart from the ids in decision 2's list,
   and skips only the two tests the baseline skipped. Decision 2's assertion comparison passes from the epic's base to
   that commit.
3. A second full suite passes on Olorin while another occupies the machine, apart from the units `tests/suite-budget.json`
   lists as `serial`. Its time isn't held to the budget.
4. Every converted class passes in order, reversed and shuffled.
5. The acceptance of a story that adds tests shows how many, their seconds and how many weren't measured, in the lead's record and on the line map.
6. Each story's record holds its unit-seconds at the base and at the head.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4504, V26-4505 | `scripts/run-tests.py`, `scripts/compare-test-assertions.py`, `scripts/added-tests.py`, `tests/__init__.py`, `tests/cached_main.py`, `tests/test_run_tests.py`, `tests/test_suite_budget.py`, `tests/test_compare_test_assertions.py`, `tests/test_added_tests.py`, `tests/test_test_environment.py` |
| 2 | 2 | V26-4506 | `tests/test_run_delivery.py`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_pr_review.py` |
| 2 | 3 | V26-4507 | `tests/test_run_delivery_supervisor.py` |
| 3 | 2 | V26-4508 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md` |
| 4 | 1 | V26-4509 | `tests/suite-budget.json`, `AGENTS.md` |
| 4 | 4 |  |  |

Only V26-4508 edits a product script, and it refreshes `provenance.lock.json`. The two new test modules are catalogued in
`.agents/orchestration.json` and `tests/test_own_deliveries.py`, which V26-4504 owns for that line. A change V26-4507 needs in
`kept_fixture()` or `stop_supervisors()` goes through lane 2, whose file holds them. The lead takes the whole-suite
timing after each tier.

## Stories

### V26-4504. Measure again, find the missing savings, and guard the tests

Lane 1, tier 1, not blocked. Characterization-first. Files: `scripts/compare-test-assertions.py`,
`scripts/added-tests.py`, `scripts/run-tests.py`, `tests/test_compare_test_assertions.py`, `tests/test_added_tests.py`,
`tests/test_run_tests.py`, `tests/test_suite_budget.py`, `.agents/orchestration.json`,
`tests/test_own_deliveries.py`, `docs/plans/delivery-cost/baseline/`, `docs/plans/delivery-cost/suite-budget.md` and
`docs/plans/delivery-cost/suite-budget.moved.json`.

Decisions 1, 2 and 7.

Done when:

- an idle full suite on Olorin, at a main that holds epic 2, is checked in beside the baseline with its ids, its skips
  and its unit-seconds by module;
- the 130 modules this plan didn't profile, and the merge-queue tests' own set-up, are profiled, and each saving found is
  a line with its estimate and evidence;
- the table of estimates is restated from that run with the overlap taken out, and if its upper end misses the target,
  the operator has answered before tier 2 starts;
- removing an id that only the new run holds fails the id check, and so does a listed target that doesn't exist and an
  entry whose id is still there;
- in a test that keeps its id, the assertion check fails on one loss of each form decision 2 names, one deleted duplicate,
  one removed loop row, and one assertion moved into a helper without listing it, and an unchanged module passes;
- the added-tests script is right for a full run, a run of some of the new tests, a file from another commit, no file, and
  a base that already has tests;
- the ids already renamed or removed since `66059cfc` are listed, each with where its assertion went.

### V26-4505. Start the tools without compiling them again

Lane 1, tier 1, after V26-4504. Test-first. Files: `scripts/run-tests.py`, `tests/__init__.py`, `tests/cached_main.py`,
`tests/test_run_tests.py`, `tests/test_test_environment.py` and
`docs/solutions/best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md`.

Decisions 4 and 5.

Done when:

- two units, each with its own installed release of the same source, run one after the other, and the second compiles
  neither the tool nor a module it imports;
- each release's traceback names its own path;
- a same-length edit with the file's modification time put back is seen by the next start, for the started script and
  for a module it imports;
- `CachedMainTests` passes, with only the kept-file count of its two-path test changed, and listed under decision 2;
- a module imported through the kept code sees the same `__file__`, `__name__` and globals as under a plain start;
- the folder is gone after a pass, a failure and an interrupt, and two suites at once neither share nor remove each
  other's;
- every test that checks a tool leaves no bytecode is listed, those in `tests/test_run_delivery.py` included. Each one
  that checks a tool's own guard fails, run through the runner, when that guard is removed, and the list says which only
  look for leftovers;
- a single module run without the runner still passes;
- the unit-seconds at the base and the head are recorded.

### V26-4506. Share the built delivery in the run-delivery tests

Lane 2, tier 2, after V26-4505. Characterization-first. Files: `tests/test_run_delivery.py`,
`tests/test_run_delivery_tracker.py` and `tests/test_run_delivery_pr_review.py`.

Decision 3. The classes that build most and share nothing come first: `LaneCommandTests` (72 deliveries for 40 tests),
`RunDeliveryPlanTests` (99 for 47), `LaneStartAndReadinessTests` (58 for 28), `RunDeliverySetupTests` (36 for 14),
`SilentReviewerTests` (28 for 14) and `LiveLeadChangesTests` (22 for 8).

Done when:

- each converted class builds a set-up once for each set of settings;
- decision 2's id and assertion checks pass, and the story's record holds their output, an empty one included;
- each converted class passes in order, reversed and shuffled, and the record gives the command and the three seeds;
- a case that changes its delivery leaves nothing for the next one, shown by a case that breaks its fixture on purpose;
- a class left unconverted is named with the reason;
- the unit-seconds at the base and the head are recorded.

### V26-4507. Share the built delivery in the supervisor tests

Lane 3, tier 2, after V26-4505. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Decision 3, for the supervisor's classes: `HandOffNamesChecksTests`, `RegionOwnershipTests`, `SupervisorTrackerTests`,
`SupervisorProcessTests`, `NoSupervisorOutlivesItsCaseTests` and the rest that share nothing.

Done when:

- V26-4506's conditions hold for this module;
- planted cases each leave a supervisor, a queue and a live view running. Each is seen running before the next restore,
  and is gone by its recorded pid before the folder is copied back;
- that check finds processes by the case's folder, as `case_processes` does, not by the locks the cleanup reads, and
  removing the stop makes it fail;
- no wait is shortened to save time, since epic 1 set each on a condition.

### V26-4508. Read and write state inside the tool, and show what a story's tests add

Lane 2, tier 3, after V26-4506. Characterization-first for the calls, test-first for the note. Files:
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`,
`tests/test_orchestration_render.py` and `tests/test_delivery_views_render.py`.

Decisions 6 and 7.

Done when:

- the state-tool processes that one `lead-init`, one `handoff` and one `lead-accept` start are counted at the base, and
  the head's counts are the base's less the calls decision 6 lists;
- each moved call is listed with what its process gave it, and a refusal, a stale version and a held lock read the same to
  the caller as before;
- a test accepts a story with `--note` and reads the note from the lead's record, the built-in page and the line map, and
  an acceptance without one reads as before;
- decision 2's id and assertion checks pass;
- an adopter that passes no note sees no new failure and no new step.

### V26-4509. Judge the target, then lower the budget

Lane 1, tier 4, after V26-4507 and V26-4508. Sensor-only. Files: `tests/suite-budget.json`, `tests/test_suite_budget.py`,
`AGENTS.md` and `docs/solutions/best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md`.

Done when:

- an idle full suite on Olorin at the integration head is recorded, its skips are the baseline's two, and decision 2's
  checks pass from the epic's base;
- a second full suite at that head passes on Olorin while another occupies the machine, apart from the `serial` units,
  and the load and any failure are recorded;
- inside 3,000s, `wallSeconds` and its ceiling go to 3,300 in this change;
- over 3,000s, nothing is lowered: the lead records the gap and the heaviest remaining classes, and asks the operator.

### V26-4510. Build the lifecycle tests' small releases once per class, not per test

Lane 4, tier 4, not blocked. Added mid-delivery: The operator's ruling at V26-4504's gate (2026-12-27): add the savings its profile found, keep the 3,000s target

### V26-4511. Build the installed run-delivery release once per suite run, not once per unit

Lane 1, tier 4, after V26-4505. Added mid-delivery: The operator's ruling at V26-4504's gate (2026-12-27): add the savings its profile found, keep the 3,000s target

### V26-4512. Share the real-command delivery set-ups in the smaller run-delivery test modules

Lane 3, tier 2, after V26-4507. Added mid-delivery: The operator's ruling at V26-4504's gate (2026-12-27): add the savings its profile found, keep the 3,000s target

## Shared resources

- **Olorin.** V26-4504 and V26-4509 need it with nothing else running, each for about an hour. V26-4509 needs it again, busy, for finish
  line 3. No lane runs a timed suite there on its own.
- **`tests/test_run_delivery.py`** is V26-4506's until it merges, then V26-4508's.

## Record shape and release

No record, binding or journal shape changes: decision 7 uses notes the hand-off check already has. V26-4508 changes the
run-delivery runtime, so the release still goes out as a candidate first, as `AGENTS.md` says.

## Sensors

- V26-4504: `tests.test_suite_budget`, `tests.test_compare_test_assertions`, `tests.test_added_tests`,
  `tests.test_run_tests` and `tests.test_own_deliveries`.
- V26-4505: `tests.test_run_tests`, `tests.test_test_environment`, `tests.test_suite_budget`, `tests.test_run_delivery`,
  `tests.test_update_provenance`, `tests.test_orchestration_state` and `tests.test_delivery_views_history`.
- V26-4506: the three modules it edits, in order, reversed and shuffled, and `scripts/compare-test-assertions.py`.
- V26-4507: `tests.test_run_delivery_supervisor`, the same way.
- V26-4508: `tests.test_run_delivery`, `tests.test_run_delivery_supervisor`, `tests.test_collab_colead_runtime`,
  `tests.test_orchestration_render` and `tests.test_delivery_views_render`.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite on Olorin twice, once idle and once on a busy machine.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator decides after V26-4504, before tier 2 starts, if the restated estimates miss the target.
3. The operator decides at V26-4509 if the target isn't reached.
4. The operator approves the release that carries it.

## Risks

- **The target may be out of reach.** The estimates cover about half of what is needed. V26-4504 is where that is settled,
  before most of the work is spent.
- **A shared set-up can hide a fault.** A case could pass on what another left behind. Restoring the folder for each case
  and running shuffled are the guards.
- **Kept code could hide a changed source.** Decision 4 finds it by content, and V26-4505 tests the edit Python's own check
  would miss.
- **Comparing assertions by text is strict.** A renamed variable reads as a change and has to be listed. That is cheaper
  than missing a dropped one.
- **New tests eat the saving.** V26-4508 shows each story's addition, and the lead weighs it at acceptance.
