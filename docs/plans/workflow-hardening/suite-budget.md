---
title: Bring the full suite inside its budget, and keep it steady on a busy machine - Plan
type: feat
date: 2026-12-17
topic: suite-budget
reviewSlug: workflow-hardening-suite-budget
execution: code
status: approved
approved: 2026-12-17
---

# Bring the full suite inside its budget, and keep it steady on a busy machine - Plan

## Goal

The full suite runs inside every ceiling `tests/suite-budget.json` sets, on its reference machine with nothing else
running, without raising a number, and no test's verdict depends on how loaded the machine is:

- `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` exits 0: the run inside
  1,740s, the units that run alone inside 90s, and the slowest unit inside 450s;
- every load-flake this epic holds is fixed and proved under load, closed as obsolete on a positive control and ten
  repeated passes under that load, or left open in the epic with its evidence;
- every fixture Git repository turns off automatic maintenance, and a guard keeps it that way;
- an integration candidate that kept its integration base fails a documented local check;
- the shared-delivery tests fail on the mutants their review named.

This is epic 1 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4174.
It changes tests, their fixtures and one guide's recipe. It changes no skill, record, binding key or contract.

## How it works today

Read from main at `5dcc2dfd`, which differs from the program's base `faf58bc3` only in `docs/plans/workflow-hardening/`.

**Where the time goes.** One full suite, `.venv/bin/python scripts/run-tests.py --workers 4 --budget
tests/suite-budget.json --timings <scratch>`, on Olorin (the reference machine) on 2026-12-17, under a machine claim,
with no other delivery's suite running. Background processes were idle apart from `fseventsd` (up to 95% of a core,
from the suite's own file writes) and Spotlight. Its timings file is kept with the plan's review evidence.

| Measure | Took | Limit |
| --- | --- | --- |
| The run | 4,110s | 1,740s (2,370s over) |
| The units that run alone | 81s | 90s |
| The slowest unit, `tests.test_run_delivery.RunDeliveryCharacterizationTests` | 860s | 450s |

5,236 tests in 1,329 units; two failed (below). The units' times add up to 15,997 seconds, and 15,997 / 4 is 3,999:
the run is bound by the workers' throughput, not by its longest unit. To finish inside 1,740s at four workers, the
units must add up to about 6,600 seconds, 59% less than today. The last release's suite took 3,449s; since
2026-11-19 (`5a6cac32`, whose suite took 2,250s) the test modules went from 96 to 134 and `tests/` gained 87,000
lines.

Unit-seconds by module, the top twelve, with the part spent in tests of 30s or more:

| Module | Unit-seconds | Tests | In tests of 30s or more |
| --- | --- | --- | --- |
| `tests.test_run_delivery` | 3,327 | 478 | 1,073 |
| `tests.test_run_delivery_supervisor` | 3,073 | 241 | 1,174 |
| `tests.test_merge_queue` | 2,227 | 513 | 178 |
| `tests.test_run_delivery_pr_review` | 703 | 61 | 43 |
| `tests.test_run_delivery_tracker` | 434 | 200 | 0 |
| `tests.test_run_delivery_hosted` | 270 | 65 | 144 |
| `tests.test_run_delivery_pr_review_gates` | 249 | 71 | 0 |
| `tests.test_region_claims` | 243 | 38 | 38 |
| `tests.test_run_delivery_hooks` | 239 | 40 | 0 |
| `tests.test_lane_rows` | 238 | 82 | 0 |
| `tests.test_delivery_posture_vectors` | 209 | 21 | 156 |
| `tests.test_delivery_views_page` | 203 | 10 | 192 |

The five units over 300s: `RunDeliveryCharacterizationTests` 860s (77 tests; its `setUpClass`, which builds and
installs the release, costs about 3s), `SupervisorPassTests` 606s, `SupervisorPostMergeTests` 516s,
`RunDeliveryDoctorTests` 424s and `LeadAcceptChoosesChecksTests` 356s. The first three are over the 450s ceiling. Each
is one unit only because it has a class fixture (`setUpClass`).

The single slowest tests: the page lane (`PageLaneTests.test_page_lane_passes`, 192s, one Node run of every page
file), `TwoMachinesTests` (167s), `CrossReaderVectorTests` (156s),
`RunDeliveryCharacterizationTests.test_a_merge_authorized_after_it_was_made_and_lines_granted_at_its_base_hand_off`
(153s) and `HubTriggerTests.test_each_workflow_command_publishes_its_programs_hub` (144s). 67 tests of 30s or more
take 3,701 unit-seconds between them; 3,766 tests under 2s take 1,219.

**What a unit spends its time on.** A second, probed run of the `test_run_delivery*` modules (1,455 tests, 2,454s at
four workers), with a start-up hook logging every Python child, counted:

- 6,522 runs of `run_delivery.py` and 7,866 of `delivery_state.py`, each started as a script. A script is compiled
  from source on every start: `run_delivery.py` (25,743 lines) takes 202ms to compile, `delivery_state.py` 46ms.
  `python -B run_delivery.py --help` takes 281ms, of which a cached code object saves 173ms; `delivery_state.py
  --help` takes 94ms, and 49ms cached. The tests start them through `Fixture.flow` in `tests/test_run_delivery.py`,
  which every module using its `Fixture` goes through, and through the supervisor tests' polling helpers (`record`,
  `kinds`, `state_tool`), which start `delivery_state.py show` for each read; the tool starts more of each itself.
  The probe didn't attribute starts to their caller, so the share each route has is the first thing V26-3595
  measures.
- 690 runs of this repository's own tracker snapshot (`snapshot.py --kind linear`), from the repository root, at
  about 0.53s each: a live Linear API call whenever `LINEAR_API_KEY` is set, as it is on Olorin. A test that calls the
  tool's `main` in-process from the repository root reaches `Config.pick_delivery`, which finds this repository's 49
  delivery files, and `not_known_closed` asks the tracker of every one not closed here (46 today) through
  `ask_tracker`. `OpenTheLiveViewTests.test_no_supervisor_names_nothing_to_open` makes 46 such calls per `main`. Run
  alone, `CommandLineTests.test_each_command_line_reaches_its_handler_with_its_arguments` in
  `tests/test_run_delivery_questions.py` takes 78s with the token set and 21s without;
  `OneListenerTests.test_main_lifts_follow_out_of_the_waits_arguments` in `tests/test_lead_wait.py` 55s and 13.5s.
  The cost grows with every delivery this repository runs, and a test's verdict then rests on the tracker's answer.
- The supervisor tests wait on real time: a supervisor's 1s pass interval and `FULL_HEALTH`'s `slow` runs
  (`FX_HEALTH_SECONDS` of 8, 10, 15, 60 and 300).

**The two failures in the measured run.**

- `tests.test_own_deliveries.StandingBinding.test_it_holds_no_machine_and_no_delivery`: main's
  `.agents/orchestration.json` named `base.ref: integrate/program-hub-attention`, carried onto main by `952415c7`
  ("V26-4220: delivery file and integration binding", 2026-12-15), through PR #684, whose head was the integration
  branch itself rather than the recipe's review branch. This was V26-3550's leak, standing on main. It is repaired:
  PR #689 (`c91fd5e9`, merged to main as `35edbcf3`) pointed the binding back at `main`, so the test passes on main
  again.
- `tests.test_delivery_views_page.PageLaneTests.test_page_lane_passes`: "Back twice and Forward once step through
  the chapters in order", which read the chapter `line` where it expected `now`. No ticket names it; it is the same
  family as V26-3833 (a chapter read before the page turned).

**The runner (`scripts/run-tests.py`).**

- `discover_units` makes one unit of a class with its own `setUpClass` or `tearDownClass`, and of a module with
  module fixtures or `RUN_SERIALLY`; any other class splits into units of `CHUNK` (4) tests. A class marked
  `run_serially` runs alone after everything else; one marked `run_quietly` holds the machine to `--quiet-workers`
  units while it runs.
- `--quiet-workers` defaults to `min(workers, cores * 2 // 5)`. On the reference machine (10 cores) at `--workers 4`
  that is 4, so `run_quietly` changes nothing in a budget run: 144 of the 1,329 units are quiet and run four at a time
  like any other.
- Without `--timings-from`, `_discover_and_run` starts every unsplit unit before the chunks. The budget run passes no
  timings file.
- `spent` checks the whole run, the sum of the `serial` units and the slowest unit against `--budget`. The five
  `serial` units are the ones `tests/suite-budget.json` lists, unchanged since main at `faf58bc3`.
- `tests/test_suite_budget.py` pins each limit at or under its ceiling (`CEILINGS`), and that the units run alone are
  exactly the budget's `serial` keys.

**The supervisor module's load-flakes (V26-4191, V26-4166, V26-3929, V26-4140, V26-3705, V26-4092).** All in
`tests/test_run_delivery_supervisor.py`.

- `SupervisorBackgroundHealthTests.test_a_merge_during_a_run_is_checked_by_the_next_run_at_its_head` starts a
  supervisor whose first full-health run sleeps `FX_HEALTH_SECONDS` (15) in the fixture's `FULL_HEALTH` script, then
  hands off and accepts FX-3 and waits up to 90s for `candidate.merged`, then asserts the first run still holds its
  lock. The merge has to land inside a 15-second window the test doesn't control. This is the test V26-4191 sees fail
  alone every time, V26-4166 sees fail under load, and V26-3929 names first. V26-4129 (`0c109adf`) didn't touch it.
- `SupervisorProcessTests.test_one_supervisor_per_record_and_its_first_line_is_the_live_view` reads
  `flow-log/FX-1.supervisor.log` once, straight after `lead-init` returns, and takes `splitlines()[0]`: V26-3929's
  `IndexError` when the supervisor hasn't flushed it yet.
- `SupervisorTrackerTests.test_the_line_map_shows_each_pass_s_needs_you_and_none_once_the_supervisor_stops` (V26-3705
  and the first half of V26-4140) waits for the supervisor's pid to end, then reads `record/needs-you.json` once and
  expects `running: false`. V26-4132 (`59f67df4`, merged after both reports were filed for the line map's half and
  before V26-4140) runs a stopping supervisor's write of Needs you, its render and its copy to `latest` each on its
  own, and retries the copy; it dropped the test's flake declaration on that ground. Nothing has run it under load
  since.
- `SupervisorBackgroundHealthTests.test_a_run_waits_for_the_machine_in_its_own_process_and_is_still_the_one_run` (the
  second half of V26-4140) was given its wait for `base.verified` by V26-4129 (`0c109adf`), after V26-4140 was filed.
  Nothing has run it under load since either.
- `SupervisorPostMergeTests.test_a_break_yields_the_close_under_focused_stays_listed_and_holds_again_under_gate`
  (V26-4092) pushes postures through the module's `declare` helper, which makes its clone with a plain
  `git clone -q`, without `tests/quiet_git.py`'s settings, then commits in it. That is the condition V26-3429 names: a
  commit can start a detached `git maintenance run --auto` that races the next `git add` in the same clone, and "could
  not create a temporary file" is how such a race reads.
- `CHECK`, `FULL_HEALTH`, `wait_for`, `passes`, `settled_lock` and `health_runs` are the module's helpers; `wait_for`
  polls a condition every 0.2s up to a bound.

**The re-queue tests (V26-4137).** V26-4130 (`9191c69d`) added `StoppedRunReuseTests` to `tests/test_merge_queue.py`,
ten cases, each building its own `Adopter` (a bare remote, a clone and a record) and running the real queue twice
through `stopping()` and `run_queue`, and three cases to `LeadAcceptChoosesChecksTests` in
`tests/test_run_delivery_supervisor.py`. Two of those three (`test_the_requeue_line_names_...`,
`test_the_requeue_line_forecasts_...`) are already in-process calls of `requeue_reuse`; the third,
`test_a_requeue_says_which_checks_the_stopped_run_lets_the_queue_reuse_and_which_it_runs`, runs the queue by hand
four times on a supervised fixture.

**The in-app server test (V26-3679).** `RunDeliveryCharacterizationTests.test_the_in_app_server_listens_at_once_when_name_lookups_stall`
in `tests/test_run_delivery.py` calls `listens_under_stalled_lookup`, which takes a port from `free_port()` (bind to
port 0, close), starts the server on it and polls `connect_ex` on that port. Any listener counts. Its first assertion
expects the stock `http.server` not to answer for 3s; under parallel workers another test's listener can take the
port in between, and the probe connects to it (the reading in the ticket's 2026-11-23 comment).

**The hook-held wait (V26-3478).** `LeadMayStopTests.test_a_hold_journals_one_hook_held_and_the_stop_after_it_none`
in `tests/test_run_delivery_hooks.py` already starts its six-second wait with thresholds no machine reaches
(`--load-multiple 1000000000 --min-free-bytes 0 --swap-growth-bytes 2**62`), given by V26-3567. What the ticket still
asks is a proof that the case's assertion, that `hook.held` doesn't wake a wait, holds while the machine is under
load.

**The quiet-lane restart (V26-3699).** `Record.start_wait` in `tests/test_lead_wait.py` passes calm thresholds but no
`--swap-baseline`. `wait_for_lead` in `skills/orchestrate-work/scripts/delivery_state.py` takes the live swap reading
as its baseline when none is given, and lowers the baseline whenever swap in use falls below it, and the result's
`restart` carries the baseline. So `QuietLaneTests.test_a_restart_doesnt_report_the_same_stretch_again`, which asserts
the second wait's `restart` equals the first's, fails whenever swap falls between the two waits.
`RestartTests.test_a_printed_restart_alone_keeps_the_leads_limits` compares two restarts the same way, with no
baseline either.

**The write counter (V26-3659, V26-3698).** `MeasuringTests.test_writes_are_counted_by_module_and_leftovers_are_named`
in `tests/test_measure_test_writes.py` runs `scripts/measure-test-writes.py` over a four-module suite and asserts at
least 25 file writes for `suite.test_writer`, whose writes all land in one `TemporaryDirectory` it removes at once.
The script counts FSEvents; it settles on a marker before and after, and reports `droppedBatches` and `settled`, but
the test reads neither. A busy `fseventsd` (95% of a core during this epic's measured run) coalesces or drops batches,
and the case then reads 0. V26-3698 reports the same test and symptom as V26-3659.

**The fixture repositories (V26-3429).** `tests/quiet_git.py` holds `QUIET` (no maintenance, `gc.auto = 0`,
`receive.autoGc = false`, one pack per transfer, no reflogs), `quieten` and `quiet_clone`. Nothing makes a module use
them. Read by AST at `5dcc2dfd`, 38 repository-making calls (`git init` or `git clone`) sit in a function with no
`quieten`, `quiet_clone` or `QUIET`: in `tests/delivery_views_fixtures.py`, `tests/test_delivery_views.py`,
`tests/test_delivery_views_plan.py`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_snapshots.py`,
`tests/test_hooks.py`, `tests/test_orchestration_render.py`, `tests/test_release_archive.py`,
`tests/test_run_delivery.py` (24), `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_hosted.py`,
`tests/test_run_delivery_peers.py`, `tests/test_run_delivery_plan_preview.py` and
`tests/test_run_delivery_supervisor.py` (`declare` and `SupervisorBlockerTests.setUp`). A helper such as
`tests/test_own_deliveries.py`'s `_git(cwd, "init")` makes a repository without the literal `"git"` beside `"init"`;
that helper passes `-c maintenance.auto=false -c gc.auto=0` itself (the V26-3347 fix, now on main). Read with
decision 9's helper rule, 13 more functions are flagged, most outside the list above:
`tests/lifecycle_support.py:initialize_repository` (`run_git`), six functions in
`tests/test_delivery_posture_vectors.py`, `tests/test_delivery_views_adopter.py`'s `__init__` (`git`),
`tests/test_release_channel.py`'s `setUp` (`git`), a case in `tests/test_waits.py`, a case in
`tests/test_run_delivery_hosted.py`, and `tests/test_own_deliveries.py`'s `setUpClass` and
`test_the_lead_selects_by_catalogue_id_and_the_guards_join_every_selection` (`_git`, already quiet).

**The standing base (V26-3550).** `FreshClone.assert_standing_base` in `tests/test_own_deliveries.py` accepts
`base.ref: integrate/<name>` on any branch but `main` and `integrate/*`, and `delivery_check_branch` reads the branch
from `GITHUB_EVENT_NAME` and `GITHUB_BASE_REF` only in CI. The integration review recipe in `docs/own-deliveries.md`
restores the standing settings from `origin/main` and diffs them, but the lead's own local full suite at an integration
candidate that skipped the restore still passes. The ticket's items 2 and 3 are overtaken: the profile sentence it
would pin no longer appears in any profile, `catalog.json`, skill page or test at `5dcc2dfd`, and
`test_every_test_module_is_catalogued` already checks completeness against `UNCATALOGUED_MODULES`, while
`CATALOGUE_IDS` is `sorted(...)` of the module names, so their order in `CATALOGUE_MODULES` is not read.

**The shared-delivery tests (V26-3919, V26-4094).**

- `tests/test_planning_record.py` checks `plan.uncommitted` and `plan.no_review_slug` only by
  `.orchestration/deliveries` being absent, and `plan.endorsement_missing`, `plan.endorsement_stale` and
  `plan.not_aligned` by the code and at most the record's files. `tests/test_collab_colead.py` checks `queue.not_held`
  by its code. `surfaces()` helpers exist in `tests/test_collab_colead_runtime.py`, `tests/test_collab_partitions.py`
  and `tests/test_plan_sync.py`.
- `TwoMachinesTests` in `tests/test_collab_two_machines.py`: `merged()` waits up to 120s for `candidate.merged` on
  both machines; `converged()` and `reaches()` each restart a `REACH_SECONDS` bound; `posted_once()` checks no marker
  was posted twice, not that every eligible entry was posted. `base_build` and `lane_on` run `git fetch -q origin` in a
  clone whose running supervisor fetches into the same remote-tracking refs, which is V26-4094's "cannot lock ref
  refs/remotes/origin/feature/FX-1".
- `SyncTimingTests` in `tests/test_collab_colead_runtime.py` sleeps one `POLL` (2s) for "both loops have run their
  first poll" and allows one second of slack.
- `ready()` in `tests/test_collab_join.py` relabels up to ten times and reads the first `seat.labeled` line, so a late
  line from one attempt is read as the next's.
- The hosted viewer draws only the planning cut (`plan-shared`) from `hosted/delivery-viewer/test/node/planning_cut.py`.

**The hosted skeleton bar (V26-4218).** `hosted/delivery-viewer/test/browser/everywhere.spec.ts`, "a hosted ... page
served without its cut shows its skeleton, and its bar only after 300ms", holds the snapshot route for a fixed 380ms,
then reads `shownAt`, `startAt`, `removedAt` and `drawnAt` from its `watch` init script. `startAt` comes from the
`hosted-pending-show` animation's `startTime` at `animationstart`. On the Ubuntu `fast` job's WebKit one of them is
null on every run since 2026-12-10; on macOS WebKit it passes 10 of 10.

**The siblings chapter (V26-3833).** `tests/delivery_views_page/line-map-siblings.test.mjs`, "the chapter draws a
folded group per sibling", clicks the rail's `#across` link. `openPage` in `tests/delivery_views_page/support.mjs`
has waited for the page's `hashchange` before the step's snapshot since V26-3808 (`8f3ba631`, 2026-11-24 09:04Z); the
flake was filed at 21:56Z the same day, from a delivery whose base may not have held it. The flake's symptom, the
`now` chapter still shown after the click, is what a snapshot taken before the page turns shows.

No note in `docs/solutions/` covers a load-flake's proof. Four bear on this work:
`best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md` (measure first; the time is processes started
and units made to wait; `kept_fixture`), `test-failures/tests-that-read-the-hosts-load-2026-11-18.md` (pin every
threshold read from the host), `test-failures/a-ready-wait-that-accepts-any-listener-checks-another-runs-server-2026-11-09.md`
(a probe must know who answered) and `test-failures/a-test-that-reads-git-configuration-sees-the-queues-own-2026-11-19.md`
(the queue passes `GIT_CONFIG_*` to every check).

## Scope

**V26-3595, V26-4256 and V26-4137: the suite inside its budget.** The units must lose about 9,400 of their 16,000
seconds. Each cut below is measured at `5dcc2dfd`; its saving is an estimate until its story measures it (decision
14).

| Cut | Story | What it removes | Estimated unit-seconds saved |
| --- | --- | --- | --- |
| No test reaches the live tracker or resolves this repository's deliveries | V26-3595 (lane 2), V26-4256 (lane 1) for the supervisor module | 690+ live tracker calls, and 46 snapshot starts per in-process `main` | 600 to 900 |
| Fixtures start the tool and the state tool from a cached code object | V26-3595 | 173ms per `run_delivery.py` start and 45ms per `delivery_state.py` start that a test makes | 1,500 to 2,500 |
| The supervisor tests read the record in-process, and wait on a gate rather than a sleep | V26-4256, V26-4191 | a `delivery_state.py` start per poll; `slow` health runs of 8 to 300s | 600 to 1,000 |
| The over-ceiling units split by subject | V26-3595, V26-4256 | nothing; fits each unit under 450s and spreads them across workers | 0 |
| Each test of 30s or more in the three largest modules reviewed for a kept fixture or an in-process route | V26-3595, V26-4256 | repeated whole-flow fixture builds | 1,000 to 1,500 |
| The merge-queue module's adopters kept per class, as `kept_fixture` keeps a delivery | V26-4256, V26-4137 | a bare remote, two clones and a record per case | 500 to 900 |
| Every fixture repository quiet | V26-3429 | maintenance and reflog writes, and `fseventsd`'s share of the cores | 100 to 300 |

Together they are estimated at 4,300 to 7,100 unit-seconds: a run of about 2,250s to 2,950s, still over. The tier-1
checkpoint (decision 18) measures where the cuts land before tier 2, and the remaining gap is the operator's to rule
on (approval handoff 4).

**The load-flakes.** Each is fixed and proved under load, or closed as obsolete on the epic's evidence rule (decision
4): V26-4191 with V26-4166 and V26-3929, V26-4140 with V26-3705, V26-4092, V26-3679, V26-3478, V26-3699, V26-3659,
V26-4094, V26-3833, and V26-4218 on the Ubuntu runner (decision 6).

**V26-3429: quiet fixture repositories.** A corpus guard over `tests/*.py` that names any function making a repository
without the quiet settings, and every such function quietened.

**V26-3550: a leaked integration base fails locally.** Item 1 only: the integration recipe runs the standing-binding
check as a pull request into `main`, and a test pins the recipe.

**V26-3919: the shared-delivery tests' power to fail.** Its six findings.

## Decisions recorded here

The program's rulings, from `docs/plans/workflow-hardening/plan.md`:

1. **The ceilings stand.** The finish line holds 1,740s wall, 90s for the units run alone and 450s per unit, at
   `--workers 4`, on the reference machine with nothing else running. No number in `tests/suite-budget.json` and no
   ceiling in `tests/test_suite_budget.py` moves.
2. **`serial` is frozen.** Its five units at `faf58bc3` are the only units exempt from the program's loaded
   finish-line run. No story adds a unit to `serial`, and no load-flake closes by moving its unit there. A class that
   needs a quiet machine is `run_quietly`, as `AGENTS.md` says.
3. **Known flakes proceed** (program decision 6) only for named tests an open flake ticket matches, which the
   candidate doesn't change. This epic changes most of those tests, so for its own candidates the rule excuses only
   failures in modules the candidate leaves alone.

The lead's rulings for this epic, under the operator's standing grant:

4. **What closes a load-flake.** "Under load" means the item's test runs beside a load run: a full suite of the same
   commit at `--workers 6`, in a detached checkout under the lane's work folder, started under
   `run_delivery.py claim --slots 6 --label <KEY>-load`. Each evidence run records the commit, the load run's pid and
   the five-minute load average at its start and end. An evidence session runs the base and the fix beside the same
   load run.
   - **Fixed:** the test fails at least once in up to ten runs at the base under load (or alone, for V26-4191), and
     then passes ten runs in a row under load at the fix. V26-3929's two tests pass twenty in a row, as its criteria
     ask.
   - **Obsolete:** the test passes ten runs at the base under load. It closes as obsolete only if, in the same
     session and at the same base, a positive control fails under that load: another load-flake item of this epic
     reproducing, or this item's test at a revision where it was reported failing. The ten passes and the control's
     failing line are the reason in the ticket.
   - **Neither:** it stays open in the epic, with what was run.
   An idle run never closes an item. Evidence goes in the story's review folder as `load-evidence.md` and in a ticket
   comment.
5. **The positive control.** The first control tried is V26-3929's process test at the base
   (`SupervisorProcessTests.test_one_supervisor_per_record_and_its_first_line_is_the_live_view`, a single read of a
   file a second process writes), then V26-3679's stock-server control, then V26-4166's merge window. A session
   records which control failed and how often.
6. **V26-4218 is a runner flake, not a load-flake.** Its evidence is the Ubuntu `fast` job: red at the base (the seven
   runs the ticket lists), green on the story's pull request run with WebKit included, and green on the main push that
   carries it. The test is also run ten times on macOS WebKit with `--repeat-each 10` beside the load run of decision
   4, and passes.
7. **Duplicates close as duplicates.** V26-3698 reports the same test and symptom as V26-3659 and closes as its
   duplicate before setup. V26-4166 and V26-4191 name one test and one fix; both stay, under one story, and both close
   on its evidence.
8. **V26-4092 is a fixture-repository race.** `declare` clones without the quiet settings and commits in the clone.
   The story quietens that clone first, as V26-3429 would, and proves the case under load. V26-3429's own story
   leaves `declare` to it.
9. **The guard is static, per function.** V26-3429's guard reads each `tests/*.py` by AST and names every function
   that makes a repository (a call whose string arguments hold `"git"` followed by `"init"` or `"clone"`, or a call to
   a helper named `*git` whose first string argument is `"init"` or `"clone"`) with no `quieten`, `quiet_clone` or
   `QUIET` in the same function, unless an allowlist in the guard names the function with its reason. A helper call
   counts as quiet when the helper's own definition passes both `maintenance.auto=false` and `gc.auto=0` (as
   `tests/test_own_deliveries.py`'s `_git` does). The guard resolves a helper through the calling module's imports to
   its definition in another `tests/` module, and a helper whose definition it cannot resolve counts as not quiet. A
   guard row shows that a `*git` helper without the settings is flagged, and another that a module importing such a
   helper from a second module and calling it with `"init"` is flagged. A guard row also checks the allowlist: each
   allowlisted function's class (or module, for a module-level function) makes no `commit`, `push` or `merge` call, whether by a call so named or by a string argument;
   a planted allowlist entry whose function runs `sh("git", "commit", ...)` fails it.
   Rejected:
   setting the quiet settings for every git in the suite through `GIT_CONFIG_COUNT` in `tests/__init__.py`. The merge
   queue passes its hooks bypass through the same variables (the 2026-11-19 note), a test that sets its own would drop
   them silently, and the tools under test would read settings no adopter has.
10. **V26-3550's local check is the recipe.** The integration review recipe in `docs/own-deliveries.md` gains one
    command in its last step, "Run the integration gates and review on that exact candidate before publishing the
    change request to `main`":
    `GITHUB_EVENT_NAME=pull_request GITHUB_BASE_REF=main .venv/bin/python -m unittest tests.test_own_deliveries`. It
    runs at the exact head the pull request into `main` will carry, whichever branch that is, and the step's sentence
    says so. It does not sit after the restore and its `git diff --exit-code`: there the binding has just been
    restored from `origin/main`, so the check could only pass, and a lead who skipped the restore (as PR #684's did)
    would skip a command inside it too. A row in `tests/test_own_deliveries.py`'s `FreshClone` pins the command's text
    in that last step, and the existing
    `test_standing_binding_accepts_only_declared_integration_mode` already shows that mode refusing an integration
    binding. `lead-suite` is not changed: it is `run_delivery.py`, out of this epic's files.
11. **V26-3550's items 2 and 3 are dropped from the ticket** as overtaken (How it works today).
12. **Test fixes only, unless a test shows a product fault.** Every load-flake is fixed in its test or fixture. A story
    whose evidence shows the product at fault (for V26-3705, a stopped supervisor whose `needs-you.json` still says
    running) stops and files the fault, and the item stays open in the epic for it.
13. **Wait on what the test controls.** A fixed window becomes a gate the test opens or a condition it polls with
    `wait_for` (or the module's own equivalent), bounded generously, failing with the condition's name. No new shared
    helper module: each test module already has its own `wait_for`, and a cross-module helper would add a reader to
    every check selection.
14. **Cost is measured per unit.** A story that changes a unit's cost records the unit's time from a module run at the
    base and at its head, `--workers 4`, with nothing of its own running beside it, in its hand-off. The full suite
    runs once at the tier-1 checkpoint (decision 18) and once at integration, on the reference machine with nothing
    else running.
15. **Who cuts which module.** Lane 1 cuts `tests/test_run_delivery_supervisor.py` and `tests/test_merge_queue.py`
    (V26-4256, V26-4137). Lane 2 cuts every other module but lane 3's (V26-3595). Lane 3 cuts nothing beyond its own
    stories' cases. So no two lanes edit one function for time.
16. **No test reaches the live tracker, and none resolves this repository's deliveries.**
    - `tests/__init__.py` removes, for every test process, the credential variables `.agents/delivery-views.json`
      lists (`LINEAR_API_KEY`, `GITHUB_TOKEN`, `GH_TOKEN`, the Cloudflare tokens and
      `AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN`), as it already sets `GIT_TEMPLATE_DIR` and the machine directory. A test
      that needs a token sets a fixture value, as `tests/test_own_deliveries.py` already does. A row in
      `tests/test_test_environment.py` plants each one: it reads the list from `.agents/delivery-views.json` rather
      than copying it, so a newly listed credential is covered, starts a child `python -m unittest` of a one-case
      probe through the `tests` package with every listed variable set to a sentinel in the child's environment, and
      asserts that neither the probe's process nor a subprocess the probe starts sees any of them.
    - A test that calls the tool's `main` in-process names its delivery or its configuration (a `CFG`, a `Config`
      stub, or `--delivery` with a fixture's folder), so `pick_delivery` never lists `.agents/deliveries/` of the
      repository root. The proof is a probed run (the start-up hook of How it works today) of each changed module
      showing no `snapshot.py` started from the repository root. No runtime guard is added: patching the tool's
      module from `tests/__init__.py` would reach every in-process test, including those of `pick_delivery` itself.
    - The tool's own behaviour, asking the tracker of every delivery file on every command where several exist, is a
      product cost every lead pays. It is filed as a follow-up (Tracker changes before setup), not changed here.
17. **A cached code object for the fixtures' starts.** A new helper, `tests/cached_main.py`, runs a script the way
    `python -B <script> args` does (the same `sys.argv`, `__file__`, `__name__ == "__main__"` and `sys.path[0]`, and
    `sys.modules['__main__']` being the script's own module, the one whose globals the code runs in, as
    `runpy.run_path` arranges) from a code object compiled once per run and kept, by the source's sha256, in a folder under the run's temporary
    directory, never under the checkout or a generation. `Fixture.flow`, `Fixture.call`'s state-tool route and the
    supervisor tests' `record` and `state_tool` start their scripts through it. The process's command line still
    names the script, so `case_processes` and every `ps` read still find it. What a test asserts about the process
    boundary (a script started bare, as an adopter starts it) keeps one case that starts it plainly. The
    `sys.modules['__main__']` row matters because `_collab` in `delivery_state.py` binds its collab module's
    `state_tool` to `sys.modules.get(__name__)`; a helper that left its own module registered as `__main__` would
    hand collab and partition routes a `state_tool` without the tool's functions. So one collab route, a
    `delivery_state.py` command that loads `_collab`, is also started through the helper. The tool's own starts of
    itself are not changed: that is skill code.
18. **A checkpoint after tier 1.** When every tier-1 story of lanes 1 and 2 has merged, the lead runs one full suite
    on the integration base, idle, with `--timings`, and records the three budget lines. If the run is inside 1,740s,
    tier 2 proceeds. If not, the lead brings the operator the measured gap and the levers left (approval handoff 4)
    before tier 2 starts; the epic's finish line stands until the operator rules.
19. **Over-ceiling units split by subject.** `RunDeliveryCharacterizationTests` becomes classes by what they pin
    (release and install; review rounds and rules; lens checkouts; plan context and lead writes; base-merge carry;
    the end-to-end flow, ship and cleanup; evidence and views; settings, trespass and merges outside the queue; the
    in-app server and ports), each with the same `setUpClass` (about 3s each). `SupervisorPassTests` and
    `SupervisorPostMergeTests` split the same way, keeping `kept_fixture`'s per-class builds; a split that needs a
    kept build in two classes builds it twice, which the measurement counts. Each new class is at or under 300s
    measured at the base, leaving room under 450s for a loaded machine. No split class is marked `run_serially`.
20. **The page lane's new flake is filed and carried by V26-3833's story**, with the same evidence rule.

## Out of scope

- Raising any number in `tests/suite-budget.json` or any ceiling in `tests/test_suite_budget.py`.
- Adding a unit to `serial`.
- `run_delivery.py`, `merge_queue.py` and every other skill script: the queue's known-flake verdict is epic 2's, and a
  check's evidence epic 5's.
- A product fault a load-flake's evidence uncovers (decision 12): filed, not fixed here.
- V26-3550's items 2 and 3 (decision 11).
- Windows.

## Finish line

1. On the integration candidate, `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json`,
   on the reference machine (macOS, 10-core M1 Pro, Python 3.11) with nothing else running, exits 0, and its three
   budget lines each read inside their limit.
2. `tests/suite-budget.json` and `CEILINGS` in `tests/test_suite_budget.py` are byte-identical to `faf58bc3`.
3. On the same candidate, a second full suite run while another full suite occupies the machine passes, apart from
   the five `serial` units, whose time isn't held to the budget.
4. Each load-flake item is Done with its decision-4 evidence, closed as a duplicate (V26-3698), closed as obsolete with
   its positive control and ten passes, or still open in the epic with what was run. V26-4218 is Done on decision 6's
   evidence.
5. The V26-3429 guard fails on a fixture function that makes a repository without the quiet settings, naming its
   module and function, and passes on the tree.
6. With `base.ref` left at an integration base, the recipe's command fails; with it restored, it passes. The command
   sits in the recipe's last step, run at the exact candidate before the change request to `main` is published.
7. Each V26-3919 finding's test fails on the mutant the finding names and passes on the candidate.
8. V26-4137's re-queue cases cost at most a quarter of what they cost at `5dcc2dfd`, measured as decision 14 says, and
   each fails on the two mutants of the stopped-run reader its ticket names.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4191, V26-4137, V26-4256, V26-4140 | `tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py` |
| 1 | 2 | V26-3595, V26-3679, V26-3699, V26-3478, V26-3659 | `tests/__init__.py`, `tests/cached_main.py`, `tests/test_test_environment.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_questions.py`, `tests/test_lead_wait.py`, `tests/test_run_delivery_hooks.py`, `tests/test_measure_test_writes.py`, `scripts/measure-test-writes.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_pr_review_gates.py`, `tests/test_region_claims.py`, `tests/test_lane_rows.py`, `tests/test_delivery_posture_vectors.py` |
| 1 | 3 | V26-4094, V26-3919, V26-3550, V26-4218, V26-3833 | `tests/test_collab_two_machines.py`, `tests/test_planning_record.py`, `tests/test_collab_colead.py`, `tests/test_collab_colead_runtime.py`, `tests/test_collab_join.py`, `hosted/delivery-viewer/test/`, `docs/own-deliveries.md`, `tests/test_own_deliveries.py`, `tests/delivery_views_page/` |
| 2 | 2 | V26-3429 | `tests/test_fixture_repositories.py`, `.agents/orchestration.json`, `tests/delivery_views_fixtures.py`, `tests/test_delivery_views.py`, `tests/test_delivery_views_plan.py`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_hooks.py`, `tests/test_orchestration_render.py`, `tests/test_release_archive.py`, `tests/test_run_delivery_peers.py`, `tests/test_run_delivery_plan_preview.py`, `tests/lifecycle_support.py`, `tests/test_delivery_views_adopter.py`, `tests/test_release_channel.py`, `tests/test_waits.py` |

`tests/cached_main.py` and `tests/test_fixture_repositories.py` are new; every other path exists at `5dcc2dfd`. Lane
2's tier-1 row also covers any other module whose cut V26-3595 names, as long as no lane owns it; the lead adds it to
the lane's `owns` when the story names it. In tier 2, V26-3429 edits lane 2's own tier-1 modules it names
(`tests/test_run_delivery.py`, `tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_hosted.py`,
`tests/test_delivery_posture_vectors.py`) after V26-3595 has merged, and no other lane owns any file in its row. It
also edits `SupervisorBlockerTests.setUp` in
`tests/test_run_delivery_supervisor.py` (lane 1's, by then merged) and one entry in `tests/test_own_deliveries.py`
(lane 3's), each by a region grant at the base. Tier 2 starts after the checkpoint (decision 18).

## Stories

### V26-4191. Hold the first full-health run open until the merge lands, and read the supervisor's first log line once it is written

Lane 1, tier 1, not blocked. Test-first. Files: `tests/test_run_delivery_supervisor.py`.

Carries V26-4166 and V26-3929, which name the same two tests.

**Design.** Decision 13.

- `FULL_HEALTH` gains a `gated` verdict: the run records that it started, then waits for a release file beside
  `FX_HEALTH` (`health.release`) to exist, bounded at 300s, and passes. A run that times out on the gate exits 1 and
  says so, so a test that forgets to open the gate fails rather than hangs.
- `test_a_merge_during_a_run_is_checked_by_the_next_run_at_its_head` writes `gated` instead of `slow` with 15 seconds,
  waits for FX-3's `candidate.merged` as today, asserts the first run still holds its lock, then opens the gate. The
  rest is unchanged. The test no longer pays a 15-second sleep.
- `test_one_supervisor_per_record_and_its_first_line_is_the_live_view` waits, bounded at 30s, for the supervisor log
  to hold a line, then asserts its first line is the live view's address.
- Other `slow` users keep their sleeps here; V26-4256 moves the ones that only hold a run open to the gate.

**Acceptance criteria.**

1. Run alone with `python -m unittest` ten times, the merge test passes ten of ten.
2. Under load (decision 4), each test passes twenty runs in a row at the head, and the merge test fails at least once
   at the base, alone or under load.
3. The merge test fails when the supervisor doesn't run full health again at the merged head (a mutant that drops the
   second run), and when the first run ends before the merge (a mutant that opens the gate before the hand-off).
4. The process test fails when the log's first line isn't the live view (a mutant that writes another line first).
5. The module's unit time doesn't grow.

**Test scenarios.** The three mutants above, each run once against the changed test and reverted; the module under
`--workers 4`.

### V26-4137. Win back the re-queue tests' time

Lane 1, tier 1, after V26-4191. Characterization-first. Files: `tests/test_merge_queue.py` and
`tests/test_run_delivery_supervisor.py`.

**Design.** Measured first per decision 14: `StoppedRunReuseTests` and the third supervisor case at the base.

- `StoppedRunReuseTests` builds its stopped adopter once per catalogue and binding and keeps a copy, restoring it
  for each case, as `kept_fixture` does for a delivery (`stopping()` becomes the build; the base-moved, excluded,
  prerequisite and supersede cases restore and then change what they need). The cases that only read the stopped-run
  record (another head or tree) call the queue's reader in-process instead of running the queue twice. The
  broken-base and supersede stop cases pin the writer (a stop that keeps no stopped run), so they stay real single
  queue runs, restored from the kept adopter where they can be. Their records are built from the kept adopter's real stopped-run record, captured from the one real
  `stopping()` build, and each case changes only the field it is about, so what the writer records still reaches the
  reader.
- `test_a_requeue_says_which_checks_the_stopped_run_lets_the_queue_reuse_and_which_it_runs` keeps one real stop and
  one real re-queue; its second and third re-queues, which assert the line's wording, move to the in-process
  `reuse_line` cases beside it.
- The two mutants of the ticket's test scenarios, and a writer mutant (a broken-base stop that keeps a `stoppedRun`), are run against the changed cases and recorded.

**Acceptance criteria.** As its ticket: the re-queue cases cost at most a quarter of their cost at `5dcc2dfd`
(decision 14); each fails on a stopped-run reader that keeps no passed check and on one that keeps every check; the
cases fail on the queue's stopped-run writer keeping a `stoppedRun` on a broken-base stop, and the story records
that failure; no budget number is raised.

### V26-4256. Cut the supervisor and merge-queue modules' time, and fit their units under 450s

Lane 1, tier 1, after V26-4137 and V26-3595. It waits for V26-3595's merge (lane 2) because its `state_tool` step
uses `tests/cached_main.py`, which that story adds. Characterization-first. Files:
`tests/test_run_delivery_supervisor.py` and `tests/test_merge_queue.py`.

Filed before setup (Tracker changes before setup) as V26-4256.

**Design.** Decisions 13 to 17 and 19. Measured at the base first: the two modules hold 5,300 of the 16,000
unit-seconds.

- `record`, `kinds`, `passes` and the other polling reads in the supervisor module read the record in-process
  through the module's already-imported `delivery_state` (`read_state`, `read_journal`), not by starting
  `delivery_state.py show`. `state_tool`, which writes, starts the tool through `tests/cached_main.py`. That step
  lands only after V26-3595 has merged; V26-4256 is not handed off before it.
- Every `slow` full-health run that a test only needs to hold open moves to V26-4191's gate. The ones whose length is
  the point (a run killed mid-way, `lead-close` stopping a run) keep a sleep, at the shortest that still holds.
- The module's in-process `main` calls name their delivery (decision 16).
- `SupervisorPassTests` and `SupervisorPostMergeTests` split by subject (decision 19). `LeadAcceptChoosesChecksTests`
  (356s) is measured again after V26-4137 and split only if it is over 300s.
- In `tests/test_merge_queue.py`, the classes whose cases each build an `Adopter` they don't change before the run
  (`RegenerableListingTests`, `ReusedCheckTests`, `CheckVisibilityTests` and the rest the measurement ranks highest)
  keep one adopter per class and binding and restore it per case.

**Acceptance criteria.**

1. Each module's unit-seconds, measured per decision 14, fall by at least the share of the lane's estimate the story
   names after measuring, and the story's hand-off records both numbers.
2. No unit in either module is over 300s at the base machine, idle.
3. No case loses an assertion; a case moved in-process keeps one sibling that crosses the process boundary it used
   to.

### V26-4140. Prove or fix the supervisor module's other load-flakes

Lane 1, tier 1, after V26-4256. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

Carries V26-3705 and V26-4092.

**Design.** Decisions 4, 8 and 12.

- One evidence session at the base, under load, runs each of the three tests up to ten times:
  `SupervisorTrackerTests.test_the_line_map_shows_each_pass_s_needs_you_and_none_once_the_supervisor_stops` (V26-3705,
  V26-4140), `SupervisorBackgroundHealthTests.test_a_run_waits_for_the_machine_in_its_own_process_and_is_still_the_one_run`
  (V26-4140) and `SupervisorPostMergeTests.test_a_break_yields_the_close_under_focused_stays_listed_and_holds_again_under_gate`
  (V26-4092), with the session's positive control (decision 5).
- `declare` makes its clone with `quiet_clone` (or `git clone` then `quieten`) before anything commits in it, whatever
  the session shows: it is a fixture repository without the settings.
- A test that fails at the base gets a test fix in the shape of decision 13, then ten passes under load. A test that
  passes ten at the base closes as obsolete on the control, naming V26-4132 or V26-4129 as what overtook it. A
  `needs-you.json` that says running after its supervisor's pid has gone is a product fault (decision 12): filed, and
  V26-3705 stays open.

**Acceptance criteria.**

1. Each of the three tests has decision-4 evidence in the story's `load-evidence.md`, and each ticket says which way it
   closed and why.
2. `declare`'s clone carries `tests/quiet_git.py`'s settings.
3. No test changed here waits a fixed time where it can wait on a condition.

**Test scenarios.** The evidence session; the module under `--workers 4`.

### V26-3595. Bring the full suite back inside its 1,740s budget

Lane 2, tier 1, not blocked. Characterization-first. Files: `tests/__init__.py`, `tests/cached_main.py`,
`tests/test_test_environment.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_questions.py`,
`tests/test_lead_wait.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery_tracker.py`,
`tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_pr_review_gates.py`, `tests/test_region_claims.py`,
`tests/test_lane_rows.py` and `tests/test_delivery_posture_vectors.py`.

**Design.** Decisions 14 to 19, in this order, each measured at the base and at its head:

1. **Attribute the starts.** A probed run of the lane's modules, the start-up hook logging each Python child with
   its parent's test id, ranks which helper starts the most scripts. The ranking goes in the hand-off and decides
   where steps 3 and 5 start.
2. **The live tracker and this repository's deliveries** (decision 16): the credential variables leave the test
   environment, and each in-process `main` route in the lane's modules names its delivery. Proved by a probed run
   with no `snapshot.py` from the repository root.
3. **The cached code object** (decision 17): `tests/cached_main.py`, `Fixture.flow` and `Fixture.call`'s state-tool
   route through it, with rows in `tests/test_test_environment.py` for `argv`, `__file__`, `__name__`, `sys.path[0]`,
   `sys.modules['__main__']` being the script's own module (the one whose globals the code runs in, as
   `runpy.run_path` arranges), an exit code, an uncaught exception's traceback, a cache shared by two processes at
   once, and a changed source compiled afresh. One collab route, a `delivery_state.py` command that loads `_collab`,
   is started through the helper, tying the `sys.modules['__main__']` row to the reader that depends on it.
4. **The split** of `RunDeliveryCharacterizationTests` and, if still over 300s after step 3, `RunDeliveryDoctorTests`
   (decision 19).
5. **The slow tests.** Each test of 30s or more in the lane's modules (in `tests/test_run_delivery.py` alone, 1,073
   unit-seconds across them, led by the 153s base-merge case and the 101s `LiveLeadChangesTests` guards case) is
   read for a fixture another case of its class already builds (`kept_fixture`) or a step it can take in-process.
   `CrossReaderVectorTests` (156s, one test) and `HubTriggerTests` (144s in one chunk) are measured for the same.

The page lane (192s) is one Node run of every page file and is not cut here.

**Acceptance criteria.**

1. Each changed unit's time, measured per decision 14, is at or under the figure this story names for it.
2. No test loses the behaviour it pins: every case keeps or replaces its assertions, and a moved case runs under the
   same fixture it ran under.
3. `tests/test_suite_budget.py` passes unchanged, and `scripts/run-tests.py --list` lists no new `(serial)` unit.

The story is accepted on these three. The ticket's c1, the full suite inside its budget, is carried by the epic's
finish line 1 and the checkpoint of decision 18, not by this story's acceptance.

### V26-3679. Make the stalled-lookup in-app server test steady under load

Lane 2, tier 1, after V26-3595. Test-first. Files: `tests/test_run_delivery.py`.

**Design.** The 2026-11-09 note: a probe must know who answered.

- `listens_under_stalled_lookup` serves a directory holding a marker file with a random name, and counts the server
  as listening only when an HTTP GET of that file on the port returns the marker's bytes. A connection to anything
  else is not a listen. Taking the port, and the 3s and 5s bounds, are unchanged.
- The case stays in whichever class V26-3595 moves it to, with that class's fixture.

**Acceptance criteria.**

1. Under load (decision 4), the test passes ten runs in a row at the head; at the base it fails at least once in ten,
   or closes as obsolete on the control.
2. With another listener started on the probed port before the stock server (a scenario in the test), the stock
   control still reads "didn't listen within 3s".
3. A mutant whose stalled lookup doesn't stall the stock server fails the case.

### V26-3699. Pin the swap baseline in the quiet-lane restart tests

Lane 2, tier 1, after V26-3679. Test-first. Files: `tests/test_lead_wait.py`.

**Design.** `Record.start_wait` passes `--swap-baseline 0` beside its calm thresholds, so the live swap reading can
neither lower the baseline nor reach `--swap-growth-bytes 2**60`. `RestartTests.test_a_printed_restart_alone_keeps_the_leads_limits`
passes the same. `PressureTests` keep their own readings and baselines.

**Acceptance criteria.**

1. Both tests pass when the wait's swap reading falls between the two calls: a case that feeds `wait_for_lead`
   in-process a falling `swapUsedBytes` through `read_machine` with the arguments `start_wait` builds shows the
   `restart` unchanged.
2. Decision-4 evidence for V26-3699.

### V26-3478. Prove the hook-held wait under load

Lane 2, tier 1, after V26-3699. Characterization-first. Files: `tests/test_run_delivery_hooks.py`.

**Design.** The case already pins every threshold it reads from the host. The story adds the proof the ticket asks:
beside its calm wait, the case starts a second wait in the same six seconds with `--load-multiple 0` and
`--seen-pressure=load`, a load every machine is over and that the wait has already seen, and asserts it too expires
with no events. The two waits run at once, so the case's time doesn't grow.

**Acceptance criteria.**

1. Decision-4 evidence: the case passes ten runs under load at the head.
2. A mutant that adds `hook.held` to `WAIT_KINDS` fails both waits' assertions.
3. A mutant that drops `--seen-pressure=load` from the second wait fails it with `woke: pressure`, which shows the
   reading under load is exercised.

### V26-3659. Count writes under load, or say the count is low

Lane 2, tier 1, after V26-3478. Characterization-first. Files: `tests/test_measure_test_writes.py`.

**Design.** First reproduce under load at the base and read `droppedBatches` and `settled` from the failing run's
counts.

- The case asserts its write bounds only on a run whose counts say `droppedBatches: 0` and `settled: true`. A run that
  dropped batches or didn't settle must print the caveat `measure-test-writes.py` gives for it, and the case measures
  again, at most three times in all, failing with the last run's counts if none was whole.
- If the reproduction shows 0 writes with `droppedBatches: 0` and `settled: true`, the script undercounts silently:
  that is a fault in `scripts/measure-test-writes.py`, fixed in this story, since the script is a test tool and not a
  skill.

**Acceptance criteria.**

1. Decision-4 evidence: ten passes in a row under load at the head.
2. A mutant that drops every event for `units/0` fails the case, naming the module.
3. A dropped run is never read as a pass with low counts.

### V26-3429. Guard that every fixture Git repository turns off auto maintenance

Lane 2, tier 2, after V26-3659, V26-3595 and V26-4140. Test-first. Files: `tests/test_fixture_repositories.py`,
`tests/test_own_deliveries.py`, `.agents/orchestration.json`, `tests/test_run_delivery.py`,
`tests/test_run_delivery_supervisor.py`, `tests/delivery_views_fixtures.py`, `tests/test_delivery_views.py`,
`tests/test_delivery_views_plan.py`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_snapshots.py`,
`tests/test_hooks.py`, `tests/test_orchestration_render.py`, `tests/test_release_archive.py`,
`tests/test_run_delivery_hooks.py`, `tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_peers.py`,
`tests/test_run_delivery_plan_preview.py`, `tests/lifecycle_support.py`, `tests/test_delivery_posture_vectors.py`,
`tests/test_delivery_views_adopter.py`, `tests/test_release_channel.py` and `tests/test_waits.py`.

**Design.** Decision 9.

- A new module, `tests/test_fixture_repositories.py`, holds the guard: in-process, AST only, no git run. It names each
  offending `module:function` with the line of its call, and its allowlist is a tuple of `(module, function, why)`.
- A helper call is quiet when the helper's own definition passes both `maintenance.auto=false` and `gc.auto=0`, so
  `tests/test_own_deliveries.py`'s `_git` calls pass without an edit. The definition is found through the calling
  module's imports when it lives in another `tests/` module (as `run_git` in `tests/lifecycle_support.py` does for
  `tests/test_delivery_posture_vectors.py`); a helper it cannot resolve counts as not quiet.
- Each function the guard names is quietened in place, the 13 that the helper rule adds included
  (`lifecycle_support.py:initialize_repository`, the six in `test_delivery_posture_vectors.py`, the
  `test_delivery_views_adopter.py`, `test_release_channel.py`, `test_waits.py` and `test_run_delivery_hosted.py`
  ones): `quieten(path)` after `git init`, `quiet_clone` for a clone of `main`, `QUIET` appended to the config it
  already writes, or the quiet settings added to the helper's own definition. None of them is allowlisted to get the
  tree green. A function that makes a repository it never commits in (an install folder read once) may go on the
  allowlist instead, with that reason.
- `declare` in `tests/test_run_delivery_supervisor.py` is V26-4140's (decision 8); by tier 2 it is quiet.
- The new module joins `CATALOGUE_MODULES` in `tests/test_own_deliveries.py` and the binding's catalogue in
  `.agents/orchestration.json`, in canonical order.

**Acceptance criteria.**

1. A fixture module that runs plain `git init` in a function with no quiet settings fails the guard, naming the module
   and function (a case writes such a module under a temporary folder and runs the guard's reader over it).
2. A helper call `_git(cwd, "init")` is read as making a repository. A `*git` helper whose definition lacks
   `maintenance.auto=false` and `gc.auto=0` is flagged where it makes one; a helper whose definition passes both is
   read as quiet. A planted helper module whose `*git` lacks the settings, imported and called with `"init"` from a
   second planted module, flags the second module's function; a helper the guard cannot resolve counts as not quiet.
3. The tree passes the guard. A guard row checks the allowlist: each allowlisted function's class (or module, for a module-level function) makes no `commit`, `push`
   or `merge` call, by name or by string argument, and a planted entry whose function runs `sh("git", "commit", ...)`
   fails the row.
4. `tests/test_own_deliveries.py` passes.

### V26-4094. Fetch the two-machine test's own refs, not the supervisor's

Lane 3, tier 1, not blocked. Test-first. Files: `tests/test_collab_two_machines.py`.

**Design.** `base_build` and `lane_on` fetch `+refs/heads/feature/FX-1:refs/test/base` into a ref no supervisor
writes, and add their worktrees from it. The running supervisors keep `refs/remotes/origin/*` to themselves.

**Acceptance criteria.**

1. Decision-4 evidence for `TwoMachinesTests`: ten passes under load at the head.
2. Nothing in the module fetches into `refs/remotes/origin/*` while a supervisor runs.

### V26-3919. Tighten the shared-delivery tests the integration review deferred

Lane 3, tier 1, after V26-4094. Test-first. Files: `tests/test_planning_record.py`, `tests/test_collab_colead.py`,
`tests/test_collab_two_machines.py`, `tests/test_collab_colead_runtime.py`, `tests/test_collab_join.py`,
`hosted/delivery-viewer/test/node/planning_cut.py` and `hosted/delivery-viewer/test/viewer.test.ts`.

**Design.** The ticket's six findings, each as it says, with these settled:

1. One helper in `tests/test_planning_record.py`, `assert_surfaces_unchanged(fx, folder, run)`, takes D20's surfaces
   (the record's files, the partition refs on the remote, the plan branch, `.orchestration/deliveries`) before and
   after a refused command. Every refusal row named calls it. `queue.not_held`'s allow case serves a queued candidate
   to `candidate.merged`.
2. `merged()` waits for the merging seat's own `candidate.merged`, then requires the peer's within `REACH_SECONDS` of
   that moment; `converged()` measures from the step's last command, which the step passes in.
3. `planning_cut.py` takes the case (`plan-shared` or `colead`); a hosted row draws `colead` and asserts the Seats
   title and scope rows the local page pins.
4. `SyncTimingTests` waits for each loop's first pass, read from its record, and its bound adds one measured fetch
   and ingest to the two polls and one push; the one-second slack goes.
5. `posted_once()` also compares the posted markers with the journal's tracker-eligible entries, each exactly once.
6. `ready()` drains every further `seat.labeled` line once ready, so the next read starts clean.

**Acceptance criteria.** Each finding's test fails on the mutant the finding names and passes on today's code; the
module times don't grow (decision 14).

### V26-3550. Catch a leaked integration base before an integration PR

Lane 3, tier 1, after V26-3919. Test-first. Files: `docs/own-deliveries.md` and `tests/test_own_deliveries.py`.

**Design.** Decision 10. The command goes in the "Later deliveries" section's integration review recipe, in its last
step, "Run the integration gates and review on that exact candidate before publishing the change request to `main`",
not after the restore. Its sentence says it runs at the exact head the pull request into `main` will carry, whichever
branch that is, and fails when that head's binding still names its integration base. A row in `FreshClone` pins the
command's text in that last step.

**Acceptance criteria.**

1. A candidate with `base.ref` left as its integration base fails the documented command (shown with
   `assert_standing_base` on such a binding under the command's environment, as
   `test_standing_binding_accepts_only_declared_integration_mode` does).
2. Removing the command from the recipe fails the pin.

### V26-4218. Make the hosted viewer's skeleton-bar WebKit test steady on the Ubuntu CI runner

Lane 3, tier 1, after V26-3550. Characterization-first. Files: `hosted/delivery-viewer/test/browser/everywhere.spec.ts`.

**Design.** Decision 6.

- First read the failing `fast` job's error context and trace for which value is null.
- If `startAt`: WebKit there gives the animation no `startTime` at `animationstart`. Take the start from the event's
  `elapsedTime` against `performance.now()` instead, which the 300ms contract is about.
- If `shownAt` or `removedAt`: the bar never showed because the 380ms hold ended before the runner reached 300ms of
  the bar's animation. Hold the snapshot route until the page has reported the bar shown, then release it, so the page
  draws after the bar and the 400ms minimum is what is measured.
- Either way the assertions on 295ms and 395ms stay.

**Acceptance criteria.** As its ticket's "Done when": the cause is named from the runner's trace; the `fast` job is
green with WebKit on the pull request and on the main push that carries it; nothing is skipped or loosened. On macOS
WebKit it passes `--repeat-each 10` beside a decision-4 load run.

### V26-3833. Prove the siblings chapter test under load

Lane 3, tier 1, after V26-4218. Characterization-first. Files: `tests/delivery_views_page/line-map-siblings.test.mjs`,
`tests/delivery_views_page/line-map-navigation.test.mjs` and `tests/delivery_views_page/support.mjs`.

Carries the page lane's navigation flake this epic's measured run found, "Back twice and Forward once step through
the chapters in order" (decision 20), filed before setup.

**Design.** Each of the two tests goes through the same steps. Run its page file ten times under load at the base
(`node --test` on the one file, as `tests/test_delivery_views_page.py` runs it). If it passes and a control fails, it
closes as obsolete, naming `openPage`'s wait for `hashchange` (`8f3ba631`). If it fails, the step's snapshot waits,
bounded, for the chapter the step leads to to be the one shown: in `openPage`'s click step for V26-3833, and in its
history steps for the navigation test.

**Acceptance criteria.** Decision-4 evidence, either way.

## Tracker changes before setup

**Repair on main first (done).** `base.ref` in `.agents/orchestration.json` named `integrate/program-hub-attention`
from `952415c7`. PR #689 (`c91fd5e9`, merged to main as `35edbcf3`) restored it to `main`, so
`tests.test_own_deliveries` passes on main and in epic 2's queue. Nothing is left to do before `lead-setup`; V26-3550's
story keeps it from happening again.

**Move under this epic.** V26-4092 and V26-4094 sit under V26-4253 (epic 7), and V26-3833 under V26-4254 (epic 8);
the program's epic 1 row names all three. Re-parent them to V26-4174.

**File.**

- **V26-4256**, "Cut the supervisor and merge-queue modules' time, and fit their units under 450s", under V26-4174, with
  this plan's story as its body. Filed as V26-4256.
- The page lane flake (filed as V26-4257): "line-map-navigation.test.mjs 'Back twice and Forward once step through the chapters in
  order' read chapter line where it expected now, in a full suite at 5dcc2dfd", under V26-4174.
- A product follow-up (filed as V26-4258), outside this program unless the operator places it: "Every run-delivery command in a
  repository with several delivery files asks the tracker about each one not closed there", naming
  `Config.pick_delivery`, `not_known_closed` and `ask_tracker`, the 46 calls per command here, and that closed
  deliveries without a local `closed.json` are what it asks about.

**Close.** V26-3698 as a duplicate of V26-3659 (decision 7).

**Narrow.** V26-3550 to its item 1, with the reason for dropping items 2 and 3 (decision 11), and its Acceptance
Criteria to: "1. The integration review recipe in `docs/own-deliveries.md` runs `tests.test_own_deliveries` as a pull
request into `main` in its last step, at the exact candidate before the change request to `main` is published, and
that command fails at a candidate whose binding names its integration base. 2. A test pins the command in that
step."

**Write criteria where a ticket has only a title.** V26-4166, V26-4140, V26-3705, V26-3699, V26-3659, V26-4092,
V26-4094 and V26-3833 each gain Acceptance Criteria from their story here and the evidence rule of decision 4,
verbatim, and an Execution Posture. V26-4166's and V26-3929's say the story is V26-4191's.

**Widen nothing else.** V26-4137 keeps its scope; V26-4256 holds the rest of lane 1's cut. V26-3595's story is accepted
on its criteria 1 to 3. Its ticket's "c1" is carried by this plan's finish line 1 and the checkpoint of decision 18,
and the ticket closes with the epic, on finish line 1.

No item is closed as obsolete before setup: every candidate for it (V26-3705, V26-4140, V26-3478, V26-3833) is a
load-flake, and closes only on decision 4's evidence.

## Shared resources

- **`tests/test_run_delivery_supervisor.py`.** Lane 1 owns it in tier 1: V26-4191 edits `FULL_HEALTH`,
  `SupervisorBackgroundHealthTests` and `SupervisorProcessTests`; V26-4137 edits `LeadAcceptChoosesChecksTests`;
  V26-4140 edits `declare`, `SupervisorTrackerTests`, `SupervisorPostMergeTests` and the machine-wait case. V26-3595's
  cuts in this module are V26-4137's (decision 15). In tier 2, V26-3429 (lane 2) may quieten
  `SupervisorBlockerTests.setUp` only, after V26-4140 merges.
- **`tests/test_run_delivery.py`.** Lane 2 owns it. V26-3595 moves cases between classes; V26-3679 edits
  `listens_under_stalled_lookup` and its case after that; V26-3429 quietens fixture helpers (`installed_release`,
  `updated_install` and the cases the guard names) last.
- **The modules V26-3429's helper rule adds.** `tests/lifecycle_support.py`, `tests/test_delivery_views_adopter.py`,
  `tests/test_release_channel.py` and `tests/test_waits.py` are no lane's in tier 1 and lane 2's in tier 2;
  `tests/test_delivery_posture_vectors.py` and `tests/test_run_delivery_hosted.py` are lane 2's throughout, and
  V26-3429 edits them after V26-3595 has merged.
- **`tests/test_merge_queue.py`.** Lane 1 (V26-4137) owns `StoppedRunReuseTests` and the module's other cuts. No other
  story edits it.
- **`tests/test_collab_two_machines.py`.** Lane 3: V26-4094 edits `base_build` and `lane_on`, then V26-3919 edits
  `merged`, `converged` and `posted_once`.
- **`tests/test_own_deliveries.py`.** Lane 3's V26-3550 adds a row in `FreshClone`; lane 2's V26-3429 adds one entry to
  `CATALOGUE_MODULES`, in tier 2. Different lines; whichever lands second rebases.
- **`.agents/orchestration.json`.** V26-3429 adds one catalogue entry for its new module, and nothing else. The
  repair of `base.ref` is already on main (PR #689).
- **`tests/delivery_views_page/support.mjs`.** Lane 3's V26-3833 may edit the click step of `openPage`; no other story
  edits page support.
- **The machine.** Each lane runs one load session per evidence batch (decision 4), which holds six slots for a full
  suite's length. The lead schedules them one lane at a time and never beside the finish line's idle run or epic 2's
  integration suite. Lane and lens module runs claim slots through the delivery's `gate` and `check`. No story adds a
  test that takes a fixed port.
- **The live tracker.** After V26-3595's first cut, no test reaches it; before that, a lane's module runs do, through
  this repository's own delivery files (How it works today).
- **Sensors that compare to the base.** `tests/test_own_deliveries.py` reads the binding; it is run again at the base
  after any story that edits the binding merges.

## Record shape and release

This epic changes no record's shape: no journal kind, no state or record field, no schema, no binding key, no file
format, no skill script. It edits `tests/`, `docs/own-deliveries.md` and the hosted viewer's browser test. No file
`provenance.lock.json` lists changes, so no digest moves and `catalog.json` and `profiles/` are untouched. It needs no
candidate. It rides the wave's release (program decision 4); epic 2's shape changes decide whether that release is a
candidate first.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`; a single test as
`.venv/bin/python scripts/run-tests.py <test id>`.

- **V26-4191, V26-4256, V26-4140:** `test_run_delivery_supervisor.py`; V26-4256 also `test_merge_queue.py`.
- **V26-4137:** `test_merge_queue.py`, `test_run_delivery_supervisor.py`.
- **V26-3595:** every module it changes, `test_test_environment.py`, `test_suite_budget.py`, `test_own_deliveries.py`,
  and `test_run_tests.py` (the runner's own fixtures run through `tests/__init__.py`).
- **V26-3679:** `test_run_delivery.py` (its class). **V26-3699:** `test_lead_wait.py`. **V26-3478:**
  `test_run_delivery_hooks.py`. **V26-3659:** `test_measure_test_writes.py`.
- **V26-3429:** `test_fixture_repositories.py`, `test_own_deliveries.py`, and each module it quietens.
- **V26-4094, V26-3919:** `test_collab_two_machines.py`, `test_planning_record.py`, `test_collab_colead.py`,
  `test_collab_colead_runtime.py`, `test_collab_join.py`; in `hosted/delivery-viewer`, `npm test`.
- **V26-3550:** `test_own_deliveries.py`.
- **V26-4218:** in `hosted/delivery-viewer`, `npm run typecheck` and `npm run test:browser`; the `fast` job on the
  pull request.
- **V26-3833:** `test_delivery_views_page.py` (the page lane).
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`, which stay clean since no listed output changes.
- **Load evidence:** decision 4's sessions, recorded per story.
- **The epic:** the checkpoint run (decision 18), then on the integration candidate
  `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json`, idle, on macOS with Python
  3.11, and the finish line's second run under load; `scripts/cut-release.py` exiting 0 after clearing bytecode under
  `skills/`.

**Staying inside the budget.** This epic's purpose is the budget; no number in `tests/suite-budget.json` is raised.
New cases join classes that already build their fixture: V26-4191's gate replaces sleeps, V26-3478's second wait runs
beside the first, V26-3699's and V26-3659's changes add no process, and V26-3429's guard and V26-3550's pin read files
in-process. V26-3595's credential row starts one child `unittest` of a one-case probe, and its collab route one
cached start; both are paid for out of its cuts. V26-3919's new rows reuse the fixtures their classes build, and its mutants are run by hand, not kept.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns.
2. The tracker edits above are made before `lead-setup`.
3. The operator is told before each lane's load session (decision 4), since it takes most of the machine for its
   length; epic 2's queue and checks wait behind it under the machine's claims.
4. If the checkpoint (decision 18) is over 1,740s, the lead brings the operator the measured gap, what each cut
   saved, and the levers left (Risks), before tier 2. Only the operator rules on a product change to the tool's start
   cost, on cutting end-to-end cases, or on the budget.
5. The checkpoint and the finish line's idle full suite run with nothing else on Olorin: epic 2's lanes and queue are
   parked for their length, by the two leads' agreement.

## Risks

- **The cuts may not reach 1,740s.** The estimate is 2,250s to 2,950s after every cut this plan names. The checkpoint
  (decision 18) finds out before tier 2. The levers left then are outside a test-only epic: the tool's own cost per
  start (a 25,743-line script compiled on every start, which the tool's starts of itself still pay), fewer
  end-to-end cases, or the budget. Each is the operator's (approval handoff 4).
- **One measurement.** The run that sized this plan is one run, and the probe covered the `test_run_delivery*`
  modules only. A noisy unit can rank wrong. Each story measures its own units again (decision 14).
- **A cached code object is not a plain start.** `tests/cached_main.py` could hide a fault that shows only when the
  script is compiled from source in a fresh process (an import-time side effect that depends on `sys.argv[0]`, or
  bytecode the source can't produce, or a reader such as `_collab` that looks itself up in `sys.modules`). Each tool
  keeps one plainly started case, the helper's rows pin what a plain start gives, `sys.modules['__main__']` included,
  and one collab route runs through the helper.
- **Load sessions take the machine.** A session holds six slots for a full suite's length, beside epic 2's work. The
  lead runs them one at a time and tells the operator first (approval handoff 3).
- **A load-flake may not reproduce.** One that never fails at the base, with a control that doesn't fail either, stays
  open in the epic (decision 4). The finish line allows it, saying what was run.
- **V26-4218 depends on the hosted job running.** The `fast` job runs only for changes under its paths; the story's
  spec change is under `hosted/delivery-viewer/`, so it runs.
- **The main-line repair (historical).** While `base.ref` named the integration base, every full suite on main failed
  `tests.test_own_deliveries`. PR #689 (`35edbcf3`) repaired it before setup, so the checkpoint no longer carries
  this failure.
