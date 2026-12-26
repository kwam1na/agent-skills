---
title: Bring the full suite inside a budget with headroom - Plan
type: perf
date: 2026-12-26
topic: suite-budget
reviewSlug: delivery-cost-suite-budget
execution: code
status: draft
---

# Bring the full suite inside a budget with headroom - Plan

## Goal

The full suite passes in 3,000s on Olorin with nothing else running, under a budget of 3,300s, and a story's hand-off
shows what it adds. No test loses an assertion. This is epic 6 of the delivery-cost program
(`docs/plans/delivery-cost/plan.md`) and answers epic V26-4302.

The operator confirmed both numbers on 2026-12-26.

## Where it stands

The baseline is epic 1's idle run on Olorin at `66059cfc` (`baseline/README.md`): 4,021s for 6,307 tests, 15,858
unit-seconds at four workers. A 3,000s wall needs about 12,000, so about 3,900 have to go, plus whatever the tests added
since then cost. The suite held 6,592 tests at `50b5984c`.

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
| `rev-parse` in that class | 2,041 calls from `tree`, `rev` and `checkout` |

Three facts behind them:

- The set-up commands include some that a test exists to check, so the 1,933s is a ceiling, not a saving.
- `tests/cached_main.py` keeps the started script's code, but every module that script imports is compiled again on each
  start. The cache is also made afresh for each test process, and there are about 1,700 units.
- The queue profile's counter missed the queue's own git calls, which it reads through a selector. The class above was
  counted again at `run_process`.

## What the stories can save

| Story | Estimate, unit-seconds | Rests on |
| --- | --- | --- |
| S2, cheaper starts | 400 to 600 | about 40 ms on 6,528 starts, and one compile per suite, not per unit |
| S3 and S4, shared set-up | 700 to 1,100 | a third to a half of the 1,933s |
| S5, fewer queue git calls | 300 to 500 | `rev-parse` and `worktree` calls that repeat an answer |
| S6, state calls inside the tool | 400 to 700 | the 14% above, less what must stay a process |
| Total | 1,800 to 2,900 | |

**That doesn't reach the 3,900 needed.** Epic 2's effect on the suite isn't in it, since only its own finish line
measures that. S1 measures again on Olorin once epic 2 is on main, and S7 is the checkpoint: if the stories' measured
savings don't reach the target, the lead brings the operator the gap and the choices before anything else is cut. The
target isn't met by dropping assertions or by raising a limit.

## Decisions recorded here

1. **Unit-seconds decide a story, wall time decides the epic.** Each story records its modules' unit-seconds at its base
   and at its head, on one machine, in one session, with `run-tests.py --workers 4 --timings`. Only the last run, on
   Olorin with nothing else running, is held to the target.
2. **An assertion moves only with its name.** A test that is merged, renamed or removed is listed in
   `docs/plans/delivery-cost/suite-budget.moved.json` with the test that now holds its assertion, or the behaviour that
   was removed. S1 adds the test that reads the list against the baseline's `discoveredTests`: an id missing from the
   suite and from the list fails, and so does a listed target that doesn't exist.
3. **A shared set-up is restored, never reused as it was left.** Classes share through `kept_fixture()`, which copies the
   built folder back for each case. Each converted class passes in order, reversed and shuffled with three recorded seeds.
   A class that checks the set-up commands themselves keeps running them.
4. **Bytecode never lands beside a skill or in a checkout.** The runner builds one temporary folder for a run and removes
   it at the end. It holds the standard library's bytecode too: with only the repository's, starts got slower, because
   Python looks for its own library there as well. A changed source is compiled afresh, by the check Python already makes.
   A test that starts a tool plainly on purpose, to check a real start, keeps doing so.
5. **The queue keeps an answer only when it can't change.** `<commit>^{tree}` for a full commit id is kept for one run.
   A ref, `HEAD` or a worktree list is read each time, as epic 2's decisions 1 and 2 say.
6. **A tool calls the state module it has loaded only where a process adds nothing.** A call that relies on its own
   process, for its lock, its exit code, its timeout or its writer's identity, stays one. S6 lists each call it moves and
   what that call's process gave it.
7. **The hand-off reports, and refuses nothing.** It gives the count and summed seconds of the test ids the story adds,
   from the lane's own timed run, and says "not measured" when there is none.
8. **No limit rises.** `wallSeconds` and its ceiling in `tests/test_suite_budget.py` go from 3,900 to 3,300 in the
   last change, after a run on Olorin passes inside 3,000s. `serialSeconds`, `unitSeconds` and `serial` don't change.

## Out of scope

- More than four workers, a faster machine, or splitting units: none removes work.
- Removing a behaviour's only test.
- Fewer supervisor passes in the product, or a shorter pass interval.
- Windows, and the node and WebKit lanes.

## Docs response

Required. `AGENTS.md` takes the new budget wording, and the solution note on suite time takes the bytecode folder and what
sharing saved. S2, S6 and S7 carry them.

## Finish line

1. At the release commit the full suite passes on Olorin with nothing else running, in at most 3,000s, with
   `wallSeconds` at 3,300 and no limit raised.
2. That run holds every id in the baseline's `discoveredTests`, with no new skip, apart from the ids in decision 2's
   list.
3. A second full suite passes on Olorin while another occupies the machine, apart from the units `tests/suite-budget.json`
   lists as `serial`. Its time isn't held to the budget.
4. Every converted class passes in order, reversed and shuffled.
5. A hand-off from a story that adds tests shows how many and their seconds, in the lead's record and in the views.
6. Each story's record holds its unit-seconds at the base and at the head.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | S1, S2 | `scripts/run-tests.py`, `tests/__init__.py`, `tests/cached_main.py`, `tests/test_run_tests.py`, `tests/test_suite_budget.py` |
| 2 | 2 | S3 | `tests/test_run_delivery.py`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_pr_review.py` |
| 2 | 3 | S4 | `tests/test_run_delivery_supervisor.py` |
| 2 | 1 | S5 | `skills/orchestrate-work/scripts/merge_queue.py`, `tests/test_merge_queue.py` |
| 3 | 2 | S6 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md` |
| 4 | 1 | S7 | `tests/suite-budget.json`, `AGENTS.md` |

S1, S3 and S4 only edit tests and records. S2 edits the runner, and S5 and S6 edit product scripts.

## Stories

### S1. Measure again after epic 2, and hold the baseline's test ids

Lane 1, tier 1, not blocked. Characterization-first. Files: `tests/test_suite_budget.py`,
`docs/plans/delivery-cost/baseline/` and `docs/plans/delivery-cost/suite-budget.moved.json`.

Done when:

- an idle full suite on Olorin, at a main that holds epic 2, is recorded beside the baseline with its unit-seconds by
  module, and the table of estimates above is checked against it;
- a test fails when a baseline id is missing from the suite and from the list, and when a listed target doesn't exist;
- the ids already renamed or removed since `66059cfc` are listed, each with where its assertion went.

### S2. Start the tools without compiling them again

Lane 1, tier 1, after S1. Test-first. Files: `scripts/run-tests.py`, `tests/__init__.py`, `tests/cached_main.py`,
`tests/test_run_tests.py` and `docs/solutions/best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md`.

Decision 4.

Done when:

- one folder of bytecode and kept code serves every unit of a run, and it is gone after a pass, a failure and an
  interrupt;
- a run leaves no `__pycache__` under `skills/`, `scripts/` or `tests/`;
- a source changed during a run is compiled afresh by the next start;
- two suites running at once don't share or remove each other's folder;
- a single module run without the runner still passes;
- the unit-seconds at the base and the head are recorded.

### S3. Share the built delivery in the run-delivery tests

Lane 2, tier 2, after S2. Characterization-first. Files: `tests/test_run_delivery.py`,
`tests/test_run_delivery_tracker.py` and `tests/test_run_delivery_pr_review.py`.

Decision 3. The classes that build most and share nothing come first: `LaneCommandTests` (72 deliveries for 40 tests),
`RunDeliveryPlanTests` (99 for 47), `LaneStartAndReadinessTests` (58 for 28), `RunDeliverySetupTests` (36 for 14),
`SilentReviewerTests` (28 for 14) and `LiveLeadChangesTests` (22 for 8).

Done when:

- each converted class builds a set-up once for each set of settings, and every test keeps its id and assertions;
- each passes in order, reversed and shuffled;
- a case that changes its delivery leaves nothing for the next one, shown by a case that breaks its fixture on purpose;
- a class left unconverted is named with the reason;
- the unit-seconds at the base and the head are recorded.

### S4. Share the built delivery in the supervisor tests

Lane 3, tier 2, after S2. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Decision 3, for the supervisor's classes: `HandOffNamesChecksTests`, `RegionOwnershipTests`, `SupervisorTrackerTests`,
`SupervisorProcessTests`, `NoSupervisorOutlivesItsCaseTests` and the rest that share nothing.

Done when:

- S3's conditions hold for this module;
- no supervisor, queue or view started by one case is running when the next one's fixture is restored;
- no wait is shortened to save time, since epic 1 set each on a condition.

### S5. Ask git once for what can't change in a queue run

Lane 1, tier 2, after S2. Characterization-first. Files: `skills/orchestrate-work/scripts/merge_queue.py` and
`tests/test_merge_queue.py`.

Decision 5.

Done when:

- a test counts one candidate's git calls by command, with the numbers at the base recorded, and the head's are lower;
- a commit's tree is asked for once in a run, and a ref moved between two reads is seen by the second;
- a checkout added or removed by another process mid-run is seen by the next worktree read;
- every existing queue test passes unchanged.

### S6. Read and write state inside the tool, and show what a story's tests add

Lane 2, tier 3, after S3. Characterization-first for the calls, test-first for the hand-off. Files:
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md` and `tests/test_run_delivery.py`.

Decisions 6 and 7.

Done when:

- the state-tool processes one `lead-init`, one `handoff` and one `lead-accept` start are counted at the base and are
  fewer at the head;
- each moved call is listed with what its process gave it, and a refusal, a stale version and a held lock read the same to
  the caller as before;
- a hand-off with a timed run shows the ids it adds and their seconds, and one without says "not measured";
- an adopter that times nothing sees no new failure and no new step.

### S7. Judge the target, then lower the budget

Lane 1, tier 4, after S4, S5 and S6. Sensor-only. Files: `tests/suite-budget.json`, `tests/test_suite_budget.py` and
`AGENTS.md`.

Done when:

- an idle full suite on Olorin at the integration head is recorded;
- inside 3,000s, `wallSeconds` and its ceiling go to 3,300 in this change;
- over 3,000s, nothing is lowered: the lead records the gap and the heaviest remaining classes, and asks the operator.

## Shared resources

- **Olorin, idle.** S1 and S7 need it with nothing else running, each for about an hour. Finish line 3 needs it once
  more. No lane runs a timed suite there on its own.
- **Epic 2** owns `merge_queue.py` and `run_delivery.py` until it is on main. S5 and S6 start after that. S1's
  measurement does too.
- **`tests/test_run_delivery.py`** is S3's until it merges, then S6's.

## Record shape and release

S6 may add an optional field to a hand-off's evidence. If it does, the release goes out as a candidate first. Nothing else
changes a record, binding or journal shape.

## Sensors

- S1: `tests.test_suite_budget`.
- S2: `tests.test_run_tests`, `tests.test_suite_budget`, and `scripts/cut-release.py` after a run, which fails if bytecode
  is left under `skills/`.
- S3: the three modules it edits, in order, reversed and shuffled.
- S4: `tests.test_run_delivery_supervisor`, the same way.
- S5: `tests.test_merge_queue` and `tests.test_orchestration_state`.
- S6: `tests.test_run_delivery`, `tests.test_run_delivery_supervisor` and `tests.test_collab_colead_runtime`.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite on Olorin.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator decides at S7 if the target isn't reached.
3. The operator approves the release that carries it.

## Risks

- **The target may be out of reach.** The estimates fall short by 1,000 to 2,100 unit-seconds before epic 2 is counted.
  S1 and S7 exist so that is known early and decided by the operator.
- **A shared set-up can hide a fault.** A case could pass on what another left behind. Restoring the folder for each case
  and running shuffled are the guards.
- **A stale answer in the queue could merge the wrong thing.** Decision 5 keeps only what a commit id fixes.
- **Kept bytecode could hide a changed source.** Decision 4 keeps Python's own check of the source, and S2 tests it.
- **New tests eat the saving.** S6 shows each story's addition, and the lead weighs it at acceptance.
