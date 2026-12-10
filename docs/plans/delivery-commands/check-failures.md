---
title: Say what a failed check found, and whose failure it is - Plan
type: feat
date: 2026-12-08
topic: check-failures
reviewSlug: delivery-commands-check-failures
execution: code
status: approved
approved: 2026-12-09
---

# Say what a failed check found, and whose failure it is - Plan

## Goal

A failed check says what it found, in words, in any adopting repository, and a lead can tell a broken base from a
broken candidate without re-running anything by hand:

- a failed check records what it found in one shape that any repository's runner can fill;
- `lead-suite` names its failing check and failures in that same shape, with a path to the whole log;
- the lead declares a failure the base is known to have, and a candidate that fails only there merges, on the record
  and never as a flake;
- a failing check the base doesn't have stops the candidate, not the base, and a base that does break is heard by a
  wait started after it broke.

This is epic 6 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4116.
Its stories are V26-3556, V26-3982, V26-3842 and V26-3948.

## How it works today

Read from main at `e7ab22a3`, after epics 1 (setup start), 5 (check selection) and 4 (review rounds) and operator
messaging landed. None of them changed how a failed check is recorded, `lead-suite`, the base re-run or the lead's
wait; what they moved that this epic reads is noted where it applies.

**A failed check (V26-3556).**

- `Runner.run_checks` in `skills/orchestrate-work/scripts/merge_queue.py` finishes each check in its inner `finish`.
  For a failed or timed-out run it calls `Runner.failures`, which searches the output for the binding's
  `checkOutput.failurePattern` and returns `{id, message}` pairs, and `Runner.save_log`, which keeps the whole output
  under the state directory's `logs/`.
- `Runner.write_progress` puts the ids alone on the queue row's check as `failures`, with `log`. `run_checks` journals
  `check.failed` with `check`, `timedOut`, `failing` (at most `STOP_FAILURES`, 10, ids), `more` and `log`.
- A check definition holds `id`, `argv`, `cwd`, `reasons`, `prerequisites`, `timeoutSeconds`, `parallelSafe`,
  `environmentProfile` and `title` (`schemas.json`, in three places: the binding's, the state's and
  `affected-checks/1`'s `check`). It names no report. `check_definition` in `delivery_state.py` digests how a check
  runs; `reasons`, `title` and `parallelSafe` do not count. Reuse evidence compares that digest, and since epic 5 so
  does a stopped run's record: a queue row's `stoppedRun` keeps each passed check's digest, and a re-queue at the same
  head reuses a pass whose digest still matches (`Runner.stopped_reuse`, `Runner.stopped_record`).
- The checkout must be clean after the checks: `Runner.assert_clean` stops as `dirty_checkout` on any untracked file
  that isn't ignored.
- `skills/delivery-views/assets/line-map.js` draws a failure in two places: `failures(item)` for a stopped piece, and
  the checking panel's failure list (`.ck-failures`), which prints `Failing: ` and the ids, then `Log: `. The story's
  words for `check.failed` come from the registry: `{check} failed` and `Failing: {failing:list}`.
- `check.failed` posts nothing to the tracker. Its outcome posts with `candidate.stopped`, whose `because` names the
  `check.failed` entries (`Runner.cause`). `tracker_publisher.py` builds that post in `said` and `body_of` from the
  registry's words, with `notes` added under them.
- `journal_words.py` fills a template from an entry's own top-level fields, in six closed forms (`FORMS`).
- Since operator messaging, every kind in the registry carries `messaging`, which is null for all but
  `question.asked`, `question.answered`, `message.sent` and `delivery.closed` (`tests/test_journal_kinds.py` pins
  that set).
- This repository's ids are full dotted unittest ids (`tests.test_x.Class.test_method`, from `test.id()`): its
  `failurePattern` is `^(?:FAIL|ERROR): (?P<id>\S+)`, which reads the `FAIL: <id>` and `ERROR: <id>` lines
  `scripts/run-tests.py` prints. The runner writes no report. It exits 5 when no test ran.

**`lead-suite` (V26-3982).**

- `lead_suite` and `suite_run` in `skills/run-delivery/scripts/run_delivery.py` run the binding's `fullHealth`, one
  argv, in a detached checkout at `<workRoot>/suite/<commit>-<random>/checkout`, whose folder holds `owner.json`
  (`pid`, `commit`, `startedAt`). `suite_run` appends one line to the flow log's `<delivery>.suite.jsonl` with
  `commit`, `result` (`passed`, `over-budget`, `unreadable` or `failed`), `exit`, `argv`, `seconds`, `output` (the
  last 2000 characters), `platform`, `interpreter` and, when it could not be read, `interpreterUnread`. On a record
  with an integration step it journals `integration.suite.started` before the checkout is made, and
  `integration.suite` with `head`, `result`, `seconds`, `budgetSeconds` and, for a run stopped part way, `stopped`.
- Nothing keeps the whole output, names a failing check or names a failing test. The binding has no report for
  `fullHealth`.
- The line map's integration step says "The full suite failed at <head>. The lead is fixing it."

**A known base failure (V26-3842).**

- Its first half, `lead-accept --requeue` keeping `--checks`, was delivered by V26-3950 in epic 5, now on main.
  Nothing of it is planned here. V26-4130, in the same epic, also keeps a stopped run's passed checks on that
  re-queue; only a `check_failed` stop keeps them, and only checks whose run passed.
- `lead_flake` records `{baseHead, check, ref, tests?}` in the state's `liveFlakes` and journals `flake.declared`.
  `Runner.flake_refs` reads the binding's `flakes`, else the `liveFlakes` at the base head, and returns the references
  that cover every failure. A covered failure is retried once, in `run_checks` and in `Runner.rerun_on_base`, and
  journaled as `check.retried`. A declaration at another base head is never read, so it lapses when the base moves.
- A failure the base has every time fails its retry too. The queue then re-runs it on the base and stops as
  `base_broken`. There is no declaration for it, no journal kind and no view wording.

**A check the base doesn't have (V26-3948).**

- The queue reads its binding from the base head (`Runner.load`, `Runner.read_binding`). A lead's selection carries
  whole check definitions on the queue row (`leadSelection.checks`), so the queue can run a check only the
  candidate's binding catalogues.
- `Runner.classify` re-runs a failed check on the base when every path its `argv` names exists unchanged on the base.
  This repository's checks name a module by pattern (`scripts/run-tests.py ... -p test_x.py`), not by path, so a
  check for a module the candidate adds is re-run. On the base the runner finds no test and exits 5.
  `rerun_on_base` reads any non-zero exit that is not a stopped run's (`failed_run`, `stopped_run`) as a failure, 5
  among them, raises `base_broken`, and `Runner.stopped` journals `base.broken`.
- **Already shipped.** `base.broken` is one of `WAIT_KINDS` in `delivery_state.py`, so a running wait ends on it
  (`tests/test_lead_wait.py`, `EventTests`). `needs_you` in `run_delivery.py` lists a standing break as
  `baseBroken`, with the break's own words and the repair commands, and `break_hold` repeats it on every lead
  command (V26-3843, merged 2026-11-24).
- **Still open.** A wait reads only entries after its `--after`. `lead_wait` without `--after` starts after the
  journal's last entry, so a wait started after the break never hears it. The wait's result names no repair.

**The queue beside a running `lead-suite` (V26-4156).**

- `Runner.guard_work_root` in `merge_queue.py` refuses, as `binding_invalid`, a workRoot holding any checkout of the
  repository but the runner's own under `checkouts/` and `runs/` (`Runner.own_checkout`). `Runner.load` calls it on
  every queue turn, and `run-checks` calls it too. A `lead-suite` checkout is no exception, live or not:
  `suite_checkout_words` only adds to the refusal that it is "a lead-suite checkout of <commit> that its run didn't
  remove", with `git worktree remove --force <path>`. So while `lead-suite` runs, `serve` and `run-checks` refuse.
- The supervisor's `clear_suite_checkouts` (from `Supervisor.blockers` on every pass, and once before `serve` first
  starts) asks `stale_suite_checkout` of each `<workRoot>/suite/*/checkout`. That removes a checkout only when the pid
  `owner.json` names is gone (`pid_runs`, by pid alone), no process works inside it (`cwd_holders`), it is detached
  and it is clean. Any other checkout is kept and recorded as a blocker saying `serve` refuses to run beside it "but
  its run (pid N) is still going", and resolved once it is gone.
- Nothing records the run's process start time, so a pid reused by another process reads as a live run.
  `process_started` (`ps -o lstart=`) and `same_group` in `run_delivery.py` already tell a reused pid apart for the
  supervisor's own full-health run.
- Tests: `WorkRootSafetyTests` in `tests/test_merge_queue.py`
  (`test_a_lead_suite_checkout_left_in_work_root_is_refused_naming_its_origin_and_fix`), `SupervisorBlockerTests` in
  `tests/test_run_delivery_supervisor.py` (`test_a_suite_checkout_is_removed_only_when_nothing_uses_it`,
  `test_a_suite_checkout_in_use_is_recorded_and_resolved_once_it_has_gone`), and the stale checkout cleared before
  `serve` starts in `SupervisorProcessTests`.

No note in `docs/solutions/` covers a failure's shape or a known base failure. Three bear on this work:
`best-practices/a-stopped-base-rerun-is-not-a-broken-base-2026-11-14.md` (a re-run with no verdict is not a break),
`best-practices/set-new-binding-keys-after-their-release-is-applied-2026-11-20.md`, and, for V26-4156,
`best-practices/stopping-a-recorded-pid-2026-11-03.md` (a recorded pid may since belong to another process).

## Scope

**V26-3556: one shape for what a failed check found.**

- A new module, `skills/orchestrate-work/scripts/check_failures.py`, holds the shape, its bounds and its two
  readers. The queue and `lead-suite` both call it.
- A check definition may name a report. The queue reads it after a failed or timed-out run, records the result on
  the queue row and on `check.failed`, and removes the file.
- This repository's runner writes the shape itself with a new `--failures PATH` option.
- The registry's words, the line map's failure rows and the tracker's Stopped post draw the shape. A failure with no
  report reads as today.
- The guides say how to declare a report.

**V26-3982: `lead-suite` names what failed.**

- The binding may name `fullHealth`'s reports, each for a named check. A failed `lead-suite` line gains the failing
  checks, each with the same shape, and the path of a kept log of the whole output.
- `integration.suite` names the failing check ids, and the line map's integration step shows them.
- A passing line is unchanged.

**V26-3842: a declared known base failure.** The second half only.

- A new command, `lead-known-failure`, records the failing tests of one check at the current base head, with a
  reason and the repair that tracks them.
- The queue lets a check pass a candidate when every failure of it is declared, journals that under a new kind,
  `check.excused`, and reads the same declaration when it re-runs a check on the base.
- The line map and the registry's words call it a known failure on the main line, never a flake.

**V26-3948: the base doesn't have the check.**

- A failed check whose id the base's binding doesn't have is not run on the base. The re-run records `not_on_base`,
  the candidate stops as `check_failed`, and no `base.broken` is journaled.
- A wait started after a break still ends on it, once, and names the repair.
- The Needs you item and the wake on a new `base.broken` are pinned as they are.

## Decisions recorded here

The operator's rulings, from the program plan:

1. **One failure shape** (program decision 4). V26-3556's shape is built first. V26-3982's summary is that shape,
   with no second format.
2. **V26-3842's first half is V26-3950's**, in epic 5. This epic delivers the declaration only.
3. **Candidate first.** This epic changes a record's shape and adds a journal kind.

Proposed here, each the operator's to rule on at approval:

4. **The shape, named `found`.** An object with `failures`, `more`, `totals` and `unread`, each optional except
   `failures`.
   - A failure has `id` (required, opaque, what reruns it), `title`, `where` (`file`, and `line` when known),
     `message` (one line), `cases` (the sub-cases that failed), `moreCases` and `rerun` (one command line).
   - `totals` has `ran`, `failed` and `skipped`.
   - `unread` is one sentence saying why a declared report gave nothing.
   - Bounds: at most 10 failures and 10 cases each, with the rest counted, and every string cut to a length the
     schema states.
   - It sits beside the facts already there, never in place of them: on `check.failed`, on the queue row's check, on
     the result document's check, and on each failing check of a `lead-suite` line.
5. **A report is declared on the check**, as `report: {path, format, rerun?}`.
   - `format` is `junit` or `check-failures/1`, the shape written directly as JSON.
   - `path` is relative to the check's `cwd` and may not leave the checkout. The file must be ignored by git, or the
     run stops as `dirty_checkout` as it would today. The guide says so.
   - `rerun` is an optional argv template for `junit`, filled per failure from `{id}`, `{file}`, `{name}` and
     `{classname}`. Without it a JUnit failure has no `rerun`, and the views offer its id alone.
   - `report` does not count in `check_definition`, as `title` doesn't: it changes what is recorded, not how the
     check runs, so reuse evidence stays valid when an adopter adds one.
6. **A report never passes or fails a check, except as V26-4131's narrowed retry reads it.** It is read only after
   a failed or timed-out run (the narrowed retry reads its own whatever its exit, and passes only on it), then
   removed. Its declared path is also removed before every run of the
   check, so no run reads a file another run left (decision 29). Its ids decide only what decisions 8 and 16 give
   them, and only from a complete list (decision 26). A report that is missing, not the declared format, or over
   4 MiB records `found` with `unread` alone. A document type declaration in a JUnit file reads as malformed.
   - The reader opens it as untrusted input (decision 30). It resolves the path and refuses one whose real path
     leaves the checkout, opens it without following a final link and without blocking, requires a regular file by
     the opened descriptor's status, and reads at most 4 MiB and one byte, bounding the bytes it reads rather than a
     size it stats. A link out of the checkout, a FIFO or a device is `unread` at once.
7. **Titles are made once, by the reader, never by a page.** A JUnit test case's `name` is its title when it holds
   a space. When a report gives only an identifier, the reader splits its last part into words. The title is
   stored, so every render reads alike. A failure with no report gets no title at all.
8. **One source of ids for one run.** When a report was read, `failing`, the row's `failures`, and what a flake or a
   known failure is matched against are the report's ids. Otherwise they are the failure pattern's, as today. An
   adopter who declares a report checks its flake patterns against the new ids, and the guide says so.
9. **The words come from one place.** `journal_words.py` gains a seventh closed form, `failures`, that says a
   `found` as "2 of 340 failed: <title> (<file>:<line>), ...". `check.failed`'s line uses it. With a report read,
   the queue writes `failing` empty and `more` 0, so the line never says the same failure twice. With a declared
   report that is `unread`, `failing` and `more` keep the pattern's ids as today, beside `found`'s `unread`. The
   story, a wait's events and the tracker's post all take their words from that form. The page draws only fields.
10. **The tracker's Stopped post carries the failures.** `check.failed` still posts nothing. The `candidate.stopped`
    post gains, for each `check.failed` it names as a cause, that failure's words, with the id and the rerun command
    each in a code span. A span is fenced with one backtick more than the longest run of backticks in its text, so an
    id or command holding one never closes it early.
11. **Vitest and Bun are read through JUnit.** Both runners write JUnit XML, so V26-3982's "failing test names for
    Vitest and Bun" is met by the one JUnit reader, with a recorded report from each runner as a fixture. Nothing
    parses a runner's console output, in `lead-suite` or in a page. This is how V26-3982 and V26-3556's "no
    test-name parsing in pages" are reconciled inside the one shape.
12. **`fullHealth`'s reports name their checks.** A new binding key, `fullHealthReports`, lists
    `{check, path, format, rerun?}`. A report with failures marks its check failed. A `check-failures/1` file may
    hold several checks. With no report declared, a failed line names failures by the binding's failure pattern
    over the whole output (`fullHealthRerun.failurePattern`, else `checkOutput.failurePattern`), names no check, and
    keeps its `output` tail as the last error lines.
13. **`lead-suite`'s log** is the whole output, kept beside the flow log as
    `<delivery>.suite-logs/<stamp>-<commit>.log`. The line names its path. `lead-suite` never removes one.
14. **The declaration is a command of its own:** `lead-known-failure --check ID --test REGEX... --repair REF --why
    TEXT`. `lead-flake` is untouched. It writes the state's new `knownFailures`, `{baseHead, check, tests, repair,
    reason}`, and journals the lead's choice as `decision.recorded`. At least one test pattern is required: a whole
    check is never excused.
15. **One new journal kind, `check.excused`,** written by the queue when it lets a failure pass. It names the check,
    the failing tests, the repair and whether it happened on the base re-run, with the declaring decision as its
    cause. The declaration needs no kind of its own, because it is a decision with a reason.
16. **An excused check is still a failed check.** Its row keeps `state: failed` and gains `known`, naming the
    repair. It is not retried, journals no `check.failed`, and wakes no wait. It satisfies its dependants and does
    not end a guard's run, so nothing is skipped behind it. A run that timed out, or whose failures the queue
    cannot name, is never excused. A run's failures count as named only when its list is complete (decision 26), so
    a run with more failures than its list holds, or with a failure the pattern can't read, is never excused. A run
    whose declared report reads with no failure, or is `unread`, is one whose failures the queue cannot name, whatever
    the pattern reads. A check with some failures declared flaky and others declared known is a failure.
17. **A known failure is honoured on the base re-run too.** When a candidate fails a known test and a new one, the
    check is re-run on the base. A base run whose every failure is declared records `known` and reads as the base
    passing, so the candidate stops and the base doesn't.
18. **"Not on the base" means the base's binding has no check with that id**, among its catalogue, `alwaysRun` and
    `fallback`. This is the ticket's own condition, and narrower than its title. A re-run that finds no test for
    any other reason is judged as today (see Out of scope).
19. **A standing break is a condition a wait wakes on once**, as a blocked lane is: a wait that starts while a
    `base.broken` stands, and has not seen it, ends on it. The result's `restart` carries what was seen. The result
    names the state tool's two repairs, as the Needs you item does.
20. **One lane.** Every story edits the queue's check run or base re-run, the registry, its vectors and the same
    test modules. V26-3948 touches functions V26-3556 doesn't (`classify`, `rerun_on_base`, `wait_for_lead`), and
    the lead may move it to a second lane with region grants. This plan doesn't, because the files are the same.

The lead's rulings of 2026-12-09, under the operator's standing delegation of judgement calls for this program:

21. **A live run's checkout is no blocker.** V26-4156 stops the supervisor recording a `lead-suite` checkout whose
    run is alive as a blocker; one is recorded only once its run has ended and the checkout can't be removed safely.
    V26-4138's Needs-you folding therefore covers only blockers recorded before V26-4156 landed, and its ticket's
    criterion says so (see Tracker changes before setup).
22. **A suite folder with no `pidStarted` is judged as today:** `serve` refuses it, and the supervisor doesn't
    remove it while its pid runs.
23. **V26-4156 keeps the checkout where it is,** under `<workRoot>/suite/`, and the work-folder guard passes a live
    one. The checkout is not moved.
24. **V26-4131 runs in lane 1 right after V26-3556,** since it needs V26-3556's failure ids. V26-3982 follows it.
25. **These rulings are recorded, not pending:** approval handoff 1 leaves only decisions 4 to 20 to the operator.
    So are 26 to 32 below.

The lead's rulings of 2026-12-09 on this plan's first review round, under the same delegation:

26. **A failure list counts as named only when it is complete.** From a report, `more` is 0 and `totals.failed`,
    when given, equals the listed count. From the failure pattern, the run's output holds no failure the pattern
    can't read: the guide asks that of a binding's runner, and a failed run whose pattern reads no id never has it.
    - `scripts/run-tests.py` prints each crashed unit, each timed-out unit and each unexpected success on an
      `ERROR: <id>` line the pattern reads, and writes each into `--failures` under that id, a unit's own id for a
      unit, with `totals.failed` counting every entry it writes. Today `report` prints them as `CRASHED:`,
      `TIMED OUT:` and `UNEXPECTED SUCCESS:` lines, which the pattern never reads. The change is V26-3556's, the
      story that adds `--failures`.
    - With an incomplete list nothing is excused (decision 16), and a declared flake's retry runs the whole check,
      never V26-4131's narrowed retry.
27. **The base re-run stays whole.** V26-4131 narrows only the candidate's own flake retry. The base re-run, and a
    declared flake's retry on the base, run the whole check as today, so a test a candidate adds to an existing
    module is never asked of a base that lacks it, and never reads as the base failing.
28. **A known failure carries across the queue's own landings until its check passes.** On the queue's own landing,
    a declaration at the base head lapses only when the landed candidate ran its check and that check passed, which
    is the repair arriving. A declaration whose check the landing excused, or didn't run, moves to the merged head
    in the same write that moves `/meta/baseHead` in `Runner.merge`, which a batch's landing also calls through
    `Runner.land`; so a declaration for another check stays unless that check ran and passed. The merge already
    refuses unless its checked head contains the base it merges onto (`base_moved`) and the merged head's parent is
    that base (`merged_unverified`), so only a declaration at that base head moves. `merge` calls
    `finish_item(subject, "merged")` before that write, so it reads the row's checks, their states and `known`,
    before the row is finished. Any base move the queue didn't make lapses every declaration, as the ticket says.
    V26-3842's criterion 4 says so.
29. **A report's path belongs to one check and starts each run empty.** The queue removes a check's declared report
    path before each run of it: its first run (in `run_checks`' `begin`), a flake's retry and its base re-run.
    `binding_errors` refuses a binding in which two checks' `report` resolve to one file, and `selection_errors` a
    lead's selection, with `alwaysRun`, in which two do, each naming both checks.
30. **A report is opened as untrusted input,** by decision 6's rule: the real path re-checked against the checkout,
    no final link followed, no blocking open, a regular file only, and the bytes read bounded, not a stated size.

The lead's ruling of 2026-12-09 on this plan's second review round, under the same delegation:

31. **A narrowed retry needs a report.** V26-4131 narrows a declared flake's retry only when the check declares both
    the named-ids template and a `report`, and its failure list is complete. `binding_errors` refuses the template
    on a check without `report`, naming the check. So a check that can't show what its narrowed run ran never has
    one, and its retry runs whole, as today.

The lead's ruling of 2026-12-09 on this plan's third review round, under the same delegation:

32. **Finish line 11 is met inside the epic.** A fixture delivery draws a failed check from its declared report,
    end to end in the tests. Declaring reports, `fullHealthReports` and the named-ids template in this repository's
    own binding after the release is applied is follow-up V26-4162, which approval handoff 4 names.

## Out of scope

- `lead-accept --requeue --checks`: delivered by V26-3950, epic 5.
- Changing the readers rule, or which checks full health runs.
- Summarising a log with a model.
- A base re-run that runs no test although the base has the check. Without a report the queue cannot tell it from a
  base too broken to collect its tests, and that base must still read as broken.
- The supervisor's own `fullHealth` run after a merge, its `healthFailed` Needs you item and `fullHealthRerun`.
- The built-in page in `render_state.py`: it keeps printing the row's ids and log.
- View work the four stories don't name in their criteria.
- Setting `report`, `fullHealthReports` or V26-4131's named-ids template in this repository's own binding. That
  follows the candidate's application here, as follow-up V26-4162 (see Approval handoffs).

## Finish line

1. A fixture check that declares a JUnit report and fails records `found` on `check.failed` and on its queue row,
   with totals, and the line map and the Stopped post show each failure's title, place, sub-cases and totals, with
   its id and rerun command to copy.
2. A failed check with no report is recorded and drawn exactly as at `e7ab22a3`.
3. A missing, malformed or oversize report leaves the check's verdict and the queue's result unchanged, and the
   failure says the report could not be read.
4. `scripts/run-tests.py --failures PATH` writes `check-failures/1` for a failing run.
5. A failed `lead-suite` line names its failing check ids, their failures and a log path, from recorded Vitest and
   Bun JUnit reports. A passing line has the same keys as at `e7ab22a3`.
6. With a known failure declared at the base head, a candidate whose only failures are those tests merges, and the
   record holds `check.excused`. A candidate with one more failure stops. After the queue lands a candidate that
   excused the check or didn't run it, the next candidate whose only failures are those tests merges too. After a
   landing that ran the check and passed it, or any base move the queue didn't make, the same candidate stops.
7. A candidate whose failing check the base's binding doesn't have stops as `check_failed`, with `not_on_base` on
   its re-run and no `base.broken`. A check the base has and also fails still stops the queue as `base_broken`.
8. A wait started after a `base.broken` ends on it and names the repair.
9. The registry lists `check.excused` and the new fields, and every journal-kinds pin passes.
10. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.
11. A fixture delivery draws a failed check from its declared report, end to end in the tests, and the runner row
    passes the file this repository's `scripts/run-tests.py --failures` writes through `check_failures.py`'s reader,
    with the ids, `totals` and no `unread` it reads asserted. Declaring reports in this repository's own binding
    after the release is applied is follow-up V26-4162 (decision 32).

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3556, V26-4131, V26-3982, V26-3948, V26-3842, V26-4138, V26-4156, V26-4139 | `skills/orchestrate-work/scripts/check_failures.py`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/scripts/journal_words.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/scripts/tracker_publisher.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/delivery-views/assets/line-map.js`, `skills/delivery-views/assets/line-map.css`, `skills/delivery-views/SKILL.md`, `scripts/run-tests.py`, `.agents/orchestration.json`, `tests/test_check_failures.py`, `tests/fixtures/check-failures/`, `tests/test_merge_queue.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_lead_wait.py`, `tests/test_orchestration_state.py`, `tests/test_orchestration_adopter.py`, `tests/test_registry.py`, `tests/test_own_deliveries.py`, `tests/test_run_tests.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery_tracker.py`, `tests/test_delivery_views_render.py`, `tests/test_declared_mechanics_corpus.py`, `tests/delivery_views_page/line-map-failures.test.mjs`, `tests/delivery_views_page/line-map.test.mjs`, `tests/delivery_views_page/line-map-integration.test.mjs`, `hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 |  |  |

`check_failures.py`, `tests/test_check_failures.py`, `tests/fixtures/check-failures/` and
`tests/delivery_views_page/line-map-failures.test.mjs` are new. Every other path exists at `e7ab22a3`. V26-4156's
files (`merge_queue.py`, `run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_merge_queue.py`,
`tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_shape.py`) were already
owned. `tests/test_delivery_views_render.py` and `tests/test_declared_mechanics_corpus.py` are added for V26-4138,
whose ticket names them as sensors.

## Stories

### V26-3556. Say what a failed check found, in words, in any repository

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/check_failures.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/journal_words.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/scripts/tracker_publisher.py`,
`skills/run-delivery/references/adopting.md`, `skills/delivery-views/assets/line-map.js`,
`skills/delivery-views/assets/line-map.css`, `skills/delivery-views/SKILL.md`, `scripts/run-tests.py`,
`.agents/orchestration.json`, `tests/test_check_failures.py`, `tests/fixtures/check-failures/`,
`tests/test_merge_queue.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/test_orchestration_adopter.py`, `tests/test_registry.py`, `tests/test_own_deliveries.py`,
`tests/test_run_tests.py`, `tests/test_run_delivery_tracker.py`,
`tests/delivery_views_page/line-map-failures.test.mjs`, `tests/delivery_views_page/line-map.test.mjs`,
`hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 4 to 10.

- `check_failures.py` opens a report in one function, by decision 6's rule, and is otherwise pure: bytes and a
  declaration in, a `found` out. It never raises on a report's content, and holds every bound.
- In the queue, `run_checks`' `begin` removes a check's declared report path, as a flake's retry and the base
  re-run do before theirs (decision 29). Its `finish` asks the reader for a failed or timed-out check that declares
  a report, after a new seam, `before_report_read`, and `write_progress` carries `found` to the row.
  `binding_errors` and `selection_errors` refuse a `report` whose path leaves the checkout or whose format is
  unknown, and two checks whose reports resolve to one file. The base re-run's row facts (`baseRerun`) are
  unchanged.
- `scripts/run-tests.py --failures PATH` writes `check-failures/1`: each failing test with its full dotted id, the
  first line of its message, its failed subtests as cases, and the run's totals. It writes nothing on a pass.
  Each crashed or timed-out unit and each unexpected success is printed on an `ERROR: <id>` line and written as a
  failure under that id, and `totals.failed` counts every failure written (decision 26).
- The line map draws one failure row from fields alone: title, else id; place; message; cases; totals on the
  check's own line; the id and the rerun command in controls that copy them. Both of its failure views take the
  same rows.
- The registry gains the type of `found`, the `failures` form's use in `check.failed`'s line, and the guide's kinds
  table follows it. The guide's binding table and `adopting.md` say how to declare a report, that its file must be
  ignored, and decision 8's note on flake patterns.

**Extension pins this story owns.**

- A new orchestrate-work script: `tests/test_orchestration_adopter.py` (`test_the_tools_assume_no_adopter_default`
  lists the tool sources), `tests/test_registry.py` (its list of skill files) and a new output in
  `provenance.lock.json`, added by hand before the writer runs.
- A new test module: its catalogue entry in `.agents/orchestration.json`, in order, and `CATALOGUE_MODULES` in
  `tests/test_own_deliveries.py` (`test_every_test_module_is_catalogued`). A catalogue entry is an existing shape,
  so the installed generation reads it.
- Journal kinds: `check.failed`'s row in `tests/test_journal_kinds.py`'s `TABLE` gains `found?`; `WordsTests`'
  form edges gain `failures`; `tests/fixtures/journal-kinds/vectors.json` gains vectors that reach the new bracket
  both ways. `tests/test_journal_shape.py`'s inventory doesn't move: no write is added.
- `check.failed` facts in `tests/test_lead_wait.py` and the page fixtures stay valid, because `found` is optional.

**Acceptance criteria.** As the ticket's c1 to c8, with these settled: c1's declaration is decision 5; c6's bound
is 4 MiB; c4's tracker post is the Stopped post (decision 10). The full text is under Tracker changes before setup.

**Test scenarios.**

- Reader, from fixture files: a pytest, a Jest, a Vitest and a Bun JUnit report; a `check-failures/1` file; titles
  kept where the framework gives words and split where it gives an identifier; 11 failures list 10 and count 1.
- Reader, refusals: a missing file, an empty file, text that is not XML, XML that is not JUnit, a document type
  declaration, a file one byte over the bound, a `check-failures/1` file with an unknown version. Each gives
  `unread` and no failure.
- Reader, opening, in-process over temporary files: a symlink at the report path leading outside the checkout, a
  symlink to an oversize file, and a FIFO. Each gives `unread` promptly, and nothing is read past the bound.
- Queue: a failing check with a report records `found` on the row and on `check.failed`, with `failing` empty; the
  same check with no declaration records what it records today, byte for byte in its facts; a failing check whose
  declared report is `unread` keeps the pattern's ids in `failing`.
- Queue, a stale report: a file left at the declared path before the run, and a failing check that writes none,
  give `unread` (missing), never the stale file's failures.
- Queue, one source of ids: a declared JUnit report naming ids the binding's `failurePattern` does not produce. A
  flake pattern matching only the report's ids retries the failure; one matching only the pattern's ids does not.
- Queue, verdicts: a passing check with a report left behind passes and reads nothing; a failing check with an
  unreadable report still fails as `check_failed`; a report left untracked and not ignored stops as
  `dirty_checkout`.
- Queue, a flake's retry: the first run's report is gone before the retry, and the retry's own is read.
- Interruption: a run superseded or interrupted at the `before_report_read` seam, between the check's end and the
  read, journals nothing more and reads no report; the row proves through the seam that the interruption landed
  there.
- Binding: `report` with a path leaving the checkout, an absolute path or an unknown format is refused by name; two
  checks whose `report` resolves to one file are refused by name, in a binding and in a lead's selection; two
  checks sharing a `cwd`, each declaring a distinct `report.path`, validate in a binding and in a lead's selection
  with `alwaysRun`; a binding with no `report` validates as before; adding `report` leaves `check_definition`
  unchanged.
- Runner: `--failures` on a failing fixture suite writes a file that `check_failures.py`'s reader reads into `found`
  with the same ids, `totals` and no `unread`, and ids that rerun the test; on a passing suite writes nothing;
  an unwritable path fails the option, not the suite's verdict; a crashed unit, a timed-out unit and an unexpected
  success each print an `ERROR: <id>` line the binding's pattern reads and are written under that id, with
  `totals.failed` counting them.
- Page: a row with `found` shows title, place, cases and totals, and copies id and rerun; a row without shows the
  id and log as before; an id such as `tests.a.B.test_snake_case` with no title is printed verbatim and nowhere
  split, which is c7's proof.
- Tracker: a Stopped post whose cause has `found` carries the failures; one without reads as before; the post
  stays inside the tracker's limit with 10 long failures; an id and a rerun command holding a backtick each stay
  whole inside their code span.
- Hosted: one browser row draws a published record's failed check from `found`.

### V26-3982. Record the failing check and its failure summary in lead-suite's result

Lane 1, tier 1, after V26-4131 (decision 24). Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/delivery-views/assets/line-map.js`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`,
`tests/test_merge_queue.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/fixtures/check-failures/`, `tests/delivery_views_page/line-map-integration.test.mjs`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decisions 11 to 13.

- `suite_run` reads the declared reports in the run's checkout, before the checkout is removed, through
  `check_failures.py`.
- A failed line gains `failed`, a list of `{check?, found}`, and `log`. It keeps `exit` and `output`. A passing,
  over-budget or unreadable line gains nothing.
- `integration.suite` gains an optional `checks`, the failing check ids, and its line says them. The line map's
  integration step names them after "The full suite failed at <head>".
- `lead-suite` prints the failing checks and failures, then the log's path, where it prints the tail today.
- `binding_errors` validates `fullHealthReports` as it validates a check's `report`.

**Extension pins this story owns.** `integration.suite`'s row in `TABLE` gains `checks?`, with vectors for its
bracket. `suite_run` still writes `integration.suite` twice, so `tests/test_journal_shape.py` doesn't move.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In `IntegrationStepTests` and `LeadSuiteTests`, on the fixtures those classes already build.

- A fixture full health whose third check fails, declaring two reports, the third check's recorded Vitest report
  and a clean one for another check: `failed` names only the third check, with its failing tests and their files,
  and the line names a log that holds the whole output.
- The same with a recorded Bun report.
- One `check-failures/1` file holding two checks, one failing: the line names that check alone, with its failures.
- No report declared and a failure pattern: the line names the failing ids, no check, and keeps its tail.
- No report, with both `fullHealthRerun.failurePattern` and `checkOutput.failurePattern` set to patterns reading
  different ids: the line names the ids `fullHealthRerun`'s pattern reads.
- No report and no pattern: the line keeps its tail and names the log.
- A declared report that is missing: the line says it could not be read, and the run's result and exit are
  unchanged.
- A passing run: the line's keys equal today's, and no log file is written.
- A run stopped part way: `integration.suite` ends as a failure with `stopped`, as today, and no report is read.
- Page: the integration step names one failing check, several, and none.

### V26-3948. Don't call the base broken when a base re-run finds no tests to run, and say so when the queue stops

Lane 1, tier 1, after V26-3982. Characterization-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py`, `tests/test_lead_wait.py`,
`tests/test_orchestration_state.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`,
`tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 18 and 19.

- First pin what holds: a check the base has and fails stops the queue as `base_broken` and journals `base.broken`;
  a new `base.broken` ends a running wait; a standing break is a `baseBroken` Needs you item with its repairs.
- `rerun_on_base` records `not_on_base` for a failed check whose id the base's binding lacks, and doesn't run it.
  When no check is left to run, it prepares no base checkout. `base.rerun.finished` gains the verdict `not_on_base`
  for a re-run where no check was judged and at least one was not on the base, and its words say the main line
  doesn't have the check. A batch's culprit takes the same path, since it calls `classify`.
- `wait_for_lead` treats a standing break as a held condition. `wait_arguments` and the result's `restart` carry
  it. The result names the break's entry and the state tool's repairs.

**Extension pins this story owns.** The `rerunResults` and `rerunVerdict` types in the registry gain a value each,
with a vector for the new head. `TABLE` doesn't move. The guide's list of what ends a wait
(`test_the_guide_names_every_kind_that_ends_a_wait` in `tests/test_orchestration_state.py`) gains the standing
break in its prose.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In `CheckVisibilityTests` and `LeadSelectionTests`, on the adopter those classes build.

- A lead-selected check only the candidate's binding has, failing: `check_failed`, a re-run entry with
  `not_on_base`, no `base.broken`, the queue free for the next candidate.
- The other side: a lead-selected check the base has and fails still stops as `base_broken`
  (`test_a_lead_selected_check_failing_on_the_base_too_stops_the_queue_as_base_broken` stays green unchanged).
- A failing check the base's binding defines only in `alwaysRun`, and one defined only in `fallback`, each failing
  on the base too: `base_broken`, with no `not_on_base`.
- Two failed checks, one not on the base and one the base fails: `base_broken`.
- Two failed checks, one not on the base and one the base passes: `check_failed`, verdict `candidate_failed`.
- A batch whose first member fails a check the base lacks: the member stops, the rest go on.
- Wait: started after a `base.broken`, it ends once and names the repair; restarted with its `restart`, it stays
  quiet while the break stands; after `base.repaired` and a second break, it ends again.
- Wait: a break that was repaired before the wait started wakes nothing.

### V26-3842. Let the lead route a candidate past a check the base itself fails, without calling it a flake

Lane 1, tier 1, after V26-3948. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/delivery-views/assets/line-map.js`, `skills/delivery-views/assets/line-map.css`,
`tests/test_merge_queue.py`, `tests/test_orchestration_state.py`, `tests/test_run_delivery.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/delivery_views_page/line-map-failures.test.mjs`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 14 to 17.

- An excused check's row keeps `state: failed`, so `Runner.stopped_record` keeps it out of a stopped run's
  `stoppedRun` and a re-queue runs it again, as it does a plain failure. Nothing in V26-4130's reuse changes.
- `lead-known-failure` follows `lead_flake`: it runs from the lead checkout, reads the base head on the remote,
  refuses if the base moves while it writes, drops declarations at other heads, and ends with the standing-break
  words every lead command carries. It prints that the declaration stands until the base moves, other than by the
  queue's landing of a candidate that didn't pass the check (decision 28).
- `delivery_state.py` validates `knownFailures` as it validates `liveFlakes`, and lists it among the lead's
  sections of the record.
- In the queue, the cover test sits beside `flake_refs` and is asked in the same two places, `run_checks` and
  `rerun_on_base`. It finds no cover for a list that is empty or incomplete (decisions 16 and 26). An excused
  check's row carries `known`. The base re-run gains the result `known`.
- `Runner.merge` moves to the merged head every declaration at the base head whose check the landed row didn't run
  and pass, in the write that sets `/meta/baseHead`, and lapses the rest (decision 28).
- The line map words an excused row "failed only where the main line is known to fail", with the repair, and lists
  `check.excused` in a piece's merge check. The registry gives the kind its head, line, explanation and tracker
  instruction, posting where `check.retried` posts.

**Extension pins this story owns.**

- A new journal kind: a row in `TABLE` and vectors for every bracket; `messaging: null`, so the set
  `test_only_the_question_answer_reply_and_close_kinds_post_to_a_messaging_channel_and_each_says_where` pins doesn't
  move; the guide's kinds table; the line map's
  `HISTORY` table; `tests/test_journal_shape.py`'s inventory (`Runner.run_checks` and `Runner.rerun_on_base` each
  write `check.excused` once, and `lead_known_failure` writes `decision.recorded` once).
- A new command: the tool's own usage text at the top of `run_delivery.py`, the commands table in
  `skills/run-delivery/SKILL.md`, and `test_every_command_the_guide_names_exists` in `tests/test_run_delivery.py`.
- A new record field: the state schema, and `rerunResults` gains `known`.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.**

- Declared, matching: a candidate whose only failures are the declared tests merges; `check.excused` names the
  check, the tests and the repair, with the decision as its cause; no `check.failed`, no `check.retried`, no wake.
- A new failure beside a declared one: `check_failed`; on the base re-run the base's failure is `known`, so the
  queue stays free and no `base.broken` is journaled.
- A new failure the base also has: `base_broken`.
- After an excused landing: the queue merges an excused candidate, the declaration now stands at the merged head,
  and the next candidate whose only failures are the declared tests merges, with its own `check.excused`.
- A landing that ran the declared check and passed it: the declaration lapses, so the next candidate failing those
  tests is re-run on a base that passes them, and stops as `check_failed` with verdict `candidate_failed`.
- A landing that didn't run the declared check: the declaration moves to the merged head, so the next candidate
  failing only those tests merges, with its own `check.excused`.
- Declarations for two checks at the base head, and the queue lands a candidate excused on one that ran the other
  and passed it: afterwards only the excused check's declaration stands at the merged head.
- The base moves any other way: the same candidate stops, and the stale declaration is read by nothing.
- One source of ids: a declared JUnit report naming ids the binding's `failurePattern` does not produce. A
  `lead-known-failure` pattern matching only the report's ids excuses the failure; one matching only the pattern's
  ids does not.
- Never excused: a timed-out run; a failure the queue cannot name; a whole-check declaration, which the command
  refuses; a mix of flaky and known failures. Each stops as `check_failed` with no `check.excused`, with a known
  failure declared for the check:
  - 11 failures, the 10 listed all declared and 1 counted in `more`;
  - a declared report listing one failure, declared, with `more` 0 and `totals.failed` 2;
  - a declared failure beside a crashed unit, named on the `ERROR: <unit>` line `scripts/run-tests.py` now prints;
  - a failing check whose declared report reads with zero failures;
  - a failing check whose declared report is `unread`.
- A check that others need, excused: its dependants run. A guard, excused: the run goes on.
- The command: refused outside the lead checkout, with no test pattern, with a pattern that is not a regular
  expression, and when the base moves under it; a second declaration for the same check at the same head replaces
  the first.
- Declared while a check runs: the running check reads it at its end, as
  `test_a_live_flake_declared_during_a_check_retries_only_matching_failures` shows for a flake.
- `lead-flake` keeps its meaning: its existing tests pass unchanged, and a flake's retry is still `check.retried`.
- Page: an excused row reads as a known failure with its repair, in light and dark, and is never worded as a flake
  or as a plain failure.

### V26-4131. Retry and re-run only a check's failing tests, where the binding says how to run named tests

Added on 2026-12-09, after this plan's draft. A failed check is repeated whole today, once as a declared flake's retry
and again as a base re-run: about 11 minutes each for `tests.test_run_delivery_supervisor`, to settle one test. A
binding check may declare an argv template that runs named failure ids, the ones V26-3556's shape names; the
candidate's own flake retry then runs only those, when the failure list is complete (decision 26). The base re-run
stays whole (decision 27). A check without the template, a failure with no ids, or an incomplete list runs whole as
today. The template, and the option `scripts/run-tests.py` gains to run named test ids, ship with fixture bindings
only; setting the template on this repository's catalogue checks is approval handoff 4's follow-up, together with
`report` (see Out of scope). The ticket's Acceptance Criteria are the story's, narrowed to the candidate's retry
(see Tracker changes before setup). It runs in lane 1, tier 1, right after V26-3556 and before V26-3982 (decision 24).

**Design.**

- A declared flake's retry on the candidate is narrowed only when the check declares the template and a `report`,
  and its failure list is complete (decision 31). Otherwise it runs whole, byte for byte as today. `binding_errors`
  refuses the template on a check without `report`, and the queue asks for both before it narrows, so a check
  definition that reaches it with the template alone still retries whole.
- A narrowed retry passes only when its exit is 0 and its own run shows every retried id ran and passed: its report,
  read after the narrowed run whatever its exit, lists no failure with `more` 0, and its `totals.ran` is at least
  the number of ids retried. A narrowed run with no readable report, or one that ran fewer, fails the check as a
  failed retry does today. With named ids, `scripts/run-tests.py --failures` writes its totals on a pass too.
- The base re-run, and a declared flake's retry on the base, run the whole check (decision 27).

**Test scenarios.** In `CheckVisibilityTests`, and on the fixture suites `tests/test_run_tests.py` already runs.

- A narrowed retry whose run names every retried id as run and passed: the check passes, after one `check.retried`.
- A narrowed retry that ran none of the ids and exits 0, from a template the runner cannot resolve: the check fails
  as `check_failed`. So does a narrowed retry with no readable report.
- A narrowed retry of two ids whose run resolves one (`totals.ran` 1, no failure listed, exit 0): `check_failed`.
- A narrowed retry whose report is clean and complete but whose exit is non-zero: `check_failed`.
- A binding check with the template and no `report` is refused by `binding_errors`, naming it.
- A check with the template and no `report`, handed to the queue past that refusal, and a declared flake that passes
  on retry: the retry runs whole and the check passes.
- The base re-run after a narrowed retry, with the template declared: it runs the check's own whole argv, and a
  narrowed base re-run never exists.
- A candidate that adds a failing test to an existing module: its base re-run runs the whole module, which passes
  on the base, so the candidate stops as `check_failed` with verdict `candidate_failed` and no `base.broken`.
- A check without the template, a failure with no ids, and an incomplete list (11 failures, the 10 listed all
  declared flaky; or one failure listed, `more` 0, `totals.failed` 2): the retry runs whole, byte for byte as today.
- Runner: named ids run only those tests, and `--failures` with named ids writes its totals on a pass.

### V26-4138. Draw a running integration suite on the Now page as a live run, and keep its own checkout out of Needs you

Lane 1, after V26-3982. Added from V26-4115's close-out: while the lead's integration suite ran, the Now page showed
Suite as done, said the change request came next, and listed the suite's own checkout as a blocker holding the finish.
The record already holds what the page needs: `integration.suite.started` carries the head, `startedAt`,
`expectedSeconds` and `budgetSeconds`. The ticket holds the criteria and test scenarios, with its last criterion
amended by decision 21 (see Tracker changes before setup).

**Design, for the blocker.** V26-4156, after it in the lane, stops the supervisor recording a live run's checkout as
a blocker (decision 21). So V26-4138's Needs-you folding covers only a suite-checkout blocker recorded before V26-4156
landed: such a blocker whose run is still alive, by today's pid test on its folder's `owner.json`, is left out of
Needs you and doesn't hold the finish, and is listed once that run has ended. V26-4156 then moves the test to the
shared alive-or-left-behind helper, and adds no folding of its own.

### V26-4156. Keep the merge queue running while the lead's suite runs

Lane 1, tier 1, after V26-4138. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_merge_queue.py`,
`tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py`, `tests/test_journal_shape.py`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

Added from V26-4114's close-out: while `lead-suite` ran at the integration candidate, about 55 minutes, its checkout
sat under the work folder, the merge queue's `serve` refused to run beside it, and the supervisor recorded the live
run's checkout as a blocker. The refusal exists for a checkout an interrupted run left behind, not for one whose run
is alive.

**Design.**

- **Alive or left behind.** A `lead-suite` folder's run is alive only when `owner.json` names a valid pid, that pid
  runs, and its process start time equals the `pidStarted` the folder recorded. Anything else is left behind: no
  owner file, no pid, a pid that has ended, or a pid now held by a process that started at another time. A run
  stopped by a signal ends its pid, so its checkout is left behind from then on. `suite_run` writes `pidStarted`
  beside `pid`, from `process_started`, so the test reads the same words the supervisor's full-health run already
  compares. A folder an older generation wrote has no `pidStarted`, and is judged as today in each place: refused by
  `serve`, and not removed while its pid runs (decision 22).
- **The approach: keep the checkout where it is and let the guard pass a live one** (decision 23). The code makes
  this the simpler of the two.
  - `guard_work_root` already recognises a suite checkout by its path (`suite_checkout_words` parses
    `suite/<commit>-<random>/checkout`), and the runner never clears `suite/`, so passing a live one beside
    `own_checkout` is one more case in one loop. A left-behind one keeps today's refusal and words, which the
    ticket's second criterion asks for, and `run-checks`, which calls the same guard, gains the same.
  - The supervisor's cleanup already reads `owner.json` and tests the pid first. `stale_suite_checkout` takes the
    alive-or-left-behind test in place of `pid_runs`, and keeps its `cwd_holders`, detached and clean conditions
    before it removes anything.
  - Moving the checkout instead would need a new place outside workRoot that every adopter's checkout ignores, and
    none is given: workRoot's parent is `.orchestration` here, but the repository root for a workRoot of
    `.worktrees`. `suite_run` and `suite_folder` each compute the folder today, both would move, and checkouts left
    under the old folder would still need today's refusal and cleanup, so both places would be kept for a release.
- **One rule, two readers.** The queue reads `owner.json` with the same test, through `delivery_state.pid_alive` and
  the same `ps -o lstart=` words, since `merge_queue.py` doesn't load `run_delivery.py`. `run_delivery.py` keeps one
  helper for it, which `stale_suite_checkout` and V26-4138's Needs-you folding both call. The guide states the owner
  file's fields once, and one test vector, an owner file each way, is read by both modules' tests.
- **The blocker.** A live run's checkout no longer holds `serve`, so the supervisor stops recording it as a blocker
  in words that say it does; it is recorded once the run has ended and the checkout can't be removed safely, as
  today (decision 21). V26-4138's folding then reads only blockers recorded before this story landed.
- `skills/run-delivery/SKILL.md`'s `lead-run` and `lead-suite` rows say that `serve` runs beside a live run's
  checkout and refuses one left behind.

**Acceptance criteria.** The ticket's four, unchanged.

**Test scenarios.** The ticket's three, in the classes that already build their fixtures: `WorkRootSafetyTests` for
the queue (a live owner is the test's own child process, so its pid and start time are real), and
`SupervisorBlockerTests` for the cleanup and the blocker. No new class, nothing marked `run_serially`.

- A queued candidate merges while a live `lead-suite` folder holds its checkout under workRoot.
- The same folder after its pid has ended: `serve` refuses with today's message, and the supervisor's next pass
  removes it.
- A folder with no owner file, with no pid, or whose pid's start time differs from `pidStarted`: left behind.
- A folder without `pidStarted` whose pid runs: refused by `serve` and kept by the supervisor, as today.
- `test_a_lead_suite_checkout_left_in_work_root_is_refused_naming_its_origin_and_fix` stays green unchanged.

### V26-4139. Show a running integration suite's progress and each failure as it lands

Lane 1, after V26-4156. `lead-suite` keeps a progress record while its run goes (units done of all, tests passed, each
failure with its first line and log), and the suite's run row draws it. Its failure entries share V26-3982's
failure-summary shape. The ticket holds the criteria and test scenarios.

## Tracker changes before setup

**V26-3556.** The body lacks Summary, Scope, Test Scenarios, Execution Posture, Expected Sensors, Compounding
Opportunity and Dependencies. Add them: Summary from its Problem and Outcome; Scope from its Approach and Out of
scope; Test Scenarios from this plan; Execution Posture `test-first`; Expected Sensors from this plan's Sensors;
Compounding Opportunity "a note on reading a report without trusting it"; Dependencies "None". Replace its
Acceptance Criteria with:

1. A check's definition can name a report, as `report` with a `path`, a `format` of `junit` or `check-failures/1`
   and an optional `rerun`. A binding without one is valid and behaves as before.
2. After a failed or timed-out run, the queue reads a JUnit XML report into `found` and records it on the queue
   row's check and on `check.failed`, with totals.
3. A repository's runner can write `check-failures/1` directly, and this repository's `scripts/run-tests.py
   --failures PATH` does.
4. The live view, the delivery page and the tracker's Stopped post show a failure's title, where it is, its failed
   sub-cases and the totals, with the identifier and the rerun command to copy.
5. A failure with no report shows the identifier and the log as before, with no derived wording.
6. A report that is missing, malformed or larger than 4 MiB changes neither the check's verdict nor the queue's
   result. The failure is recorded without the detail and says the report could not be read.
7. No view or page script holds a rule about any language's test naming. A title is made once, by the queue's
   reader.
8. The shape is in the journal kinds registry, the schemas and the guide, and the adopter's guide says how to
   declare a report and that its file must be ignored by git.

**V26-3982.** The body lacks Compounding Opportunity: add "None expected". Change Dependencies to "V26-3556: the
failure shape". Replace its Acceptance Criteria with:

1. A failed `lead-suite` line names each failing check's id and its failures, in the shape `check.failed` records,
   and the path of a kept log of the whole output.
2. With `fullHealthReports` declaring JUnit reports, the failing test names and files of Vitest and Bun runs are
   recorded. Nothing parses a runner's console output.
3. With no report declared, the line names failures by the binding's failure pattern where it has one, and keeps
   its last error lines.
4. `integration.suite` and the live view's integration step name the failing check ids.
5. A passing line is unchanged.
6. A report that cannot be read changes neither the run's result nor its exit, and the line says so.

**V26-3842.** Remove the first half, which is V26-3950: Scope item 1, Acceptance Criterion 1 and Test Scenario 1,
and from the Summary the sentence on `--requeue` printing "re-queued". Change Dependencies to "V26-3950: a requeue
that keeps its checks (on main)". Replace its Acceptance Criteria with:

1. `lead-known-failure --check ID --test REGEX... --repair REF --why TEXT` records a known failure of one check at
   the current base head, and journals the lead's decision with its reason and repair.
2. A candidate whose only failures of that check are the declared tests merges. The queue journals
   `check.excused`, naming the tests and the repair, and the views word it as a known failure on the main line,
   never as a flake.
3. A candidate with any other failure stops. Re-run on the base, the declared failure does not stop the queue.
4. The declaration lapses when the base moves. On the queue's own landing it lapses only when the landed candidate
   ran its check and the check passed; a landing that excused the check or didn't run it moves the declaration to
   the merged head in the same write.
5. A timed-out check, a failure the queue cannot name and a whole check are never excused. A failure list counts as
   named only when it is complete.
6. `lead-flake` keeps its meaning: a failure that passes on rerun.

**V26-3948.** The body lacks Summary, Scope, Test Scenarios, Compounding Opportunity and Dependencies. Add them:
Summary from its Problem; Scope from its Outcome, with "out of scope: a base re-run that runs no test although the
base has the check"; Test Scenarios from this plan; Compounding Opportunity "extend the stopped-base-rerun note";
Dependencies "None". Add `tests.test_journal_kinds` to Expected Sensors. Replace its Acceptance Criteria with:

1. A candidate that adds a failing check the base's binding doesn't have: its base re-run records `not_on_base`
   and runs nothing on the base. The candidate stops as `check_failed`, and no `base.broken` is journaled.
2. A failed check the base has and also fails still stops the queue as `base_broken`.
3. A queue stopped as `base_broken` is a Needs you item with the repair commands, and ends a running `lead-wait`.
4. A `lead-wait` started while a break stands ends on it once, naming the repair, and its `restart` stays quiet
   while the same break stands.

**V26-4131.** Narrow its Summary and Acceptance Criteria to the candidate's own flake retry (decision 27): the base
re-run stays whole, and a retry is narrowed only on a check that declares a `report`, from a complete failure list
(decisions 26 and 31). Setting the template in this repository's binding is not the story's (approval handoff 4).
Add this plan's Test Scenarios for it.

**V26-4138.** Replace its last Acceptance Criterion (decision 21) with:

- A suite-checkout blocker the supervisor recorded before V26-4156 landed, for a `lead-suite` checkout whose run is
  still alive, doesn't appear in Needs you or hold the finish. It appears once the run has ended and the checkout is
  still there. From V26-4156 on, no blocker is recorded for a live run's checkout.

Change its Test Scenario "A suite-checkout blocker whose pid is alive is left out of Needs you; once the pid has
ended, it is listed" to name a blocker recorded before V26-4156, and add V26-4156 to its Dependencies as the story
after it that stops recording such a blocker.

## Shared resources

- **`merge_queue.py`.** All four stories edit `run_checks` or `rerun_on_base`, so they run in one lane, in order.
  V26-4156 edits `guard_work_root` beside `suite_checkout_words`. V26-3842 adds to `Runner.merge`'s `/meta/baseHead`
  write (decision 28). Epic 3 (base moves) edits the same file in the same wave, in the functions that land a merged
  item. Whichever epic integrates second takes the other's merge at
  `lead-integrate merged`, where it is reviewed.
- **`run_delivery.py`.** V26-3982 edits `suite_run`, V26-3842 adds `lead_known_failure` and its parser entry, and
  V26-4156 edits `suite_run`'s owner file, `stale_suite_checkout`, `clear_suite_checkouts` and
  `Supervisor.blockers`, which V26-4138 also reads. Serialized by the lane. Epic 3 edits `lead_sync` in the same wave.
  Epic 2 (setup content), still running on `integrate/setup-content`, edits `lead_push`, setup and `lead_plan` in the
  same file, and also `schemas.json`, `skills/run-delivery/SKILL.md`, `adopting.md`, `skills/delivery-views/SKILL.md`,
  `.agents/orchestration.json`, `tests/test_journal_shape.py`, `tests/test_own_deliveries.py` and
  `tests/test_run_delivery.py`; none of its functions is one this epic edits. Whichever lands second takes the
  other's merge.
- **`delivery_state.py`.** V26-3948 changes `wait_for_lead`, and V26-3842 adds `knownFailures` beside `liveFlakes`.
  Epic 3 edits the queue field tables and `merged_item` in the same wave. Epic 8, a later wave, changes `lead_wait`
  and `lead_may_stop` in `run_delivery.py`, and reads this epic's wait as merged.
- **The suite folder's owner file.** V26-4156 adds `pidStarted` to it, and V26-4138 and V26-4139 read the same
  folder. V26-4156 runs after V26-4138 in the lane, so V26-4138's folding starts on today's pid-only test and moves
  to the shared helper when V26-4156 lands. After that, the folding reads only blockers recorded before it
  (decision 21).
- **`tracker_publisher.py`.** V26-3556 changes the Stopped post. Epic 8 changes the same file in a later wave.
- **`journal-kinds.json`, `vectors.json`, `tests/test_journal_kinds.py`, `schemas.json`.** Edited by every story,
  serialized by the lane.
- **`line-map.js`.** Three stories edit it, in different functions, serialized by the lane.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its own outputs with
  `scripts/update-provenance.py`. V26-3556 adds `check_failures.py` to the lock by hand first. A conflict in the
  lock alone is resolved by taking either side and running the writer.
- **`.agents/orchestration.json`.** V26-3556 adds one catalogue entry, for the new test module. No story adds a
  key the installed generation doesn't know.
- **The machine.** Lane and lens runs claim slots through the delivery's `gate` and `check`. No test in this epic
  takes a fixed port. Until V26-4156 lands, the lead's own `lead-suite` stops this epic's queue for its whole run.
- **Sensors that compare to the base.** `tests/test_own_deliveries.py` reads the binding, and the journal-kinds
  tests read the registry. Each is run again at the base after an earlier story of this epic, or epic 3, merges.

## Record shape and release

This epic changes a record's shape, so it goes out as a release candidate first.

- **A new journal kind:** `check.excused`.
- **Journal fields:** `check.failed` gains optional `found`; `integration.suite` gains optional `checks`;
  `base.rerun.finished` gains the result values `not_on_base` and `known` and the verdict `not_on_base`.
- **Record fields:** a queue row's check gains optional `found` and `known`; the state gains `knownFailures`; the
  result document's check gains `found`.
- **Flow log:** a failed `suite.jsonl` line gains `failed` and `log`.
- **Binding keys:** a check's optional `report`, and `fullHealthReports`.
- **A file format:** `check-failures/1`.
- **Words:** `journal_words.py` gains the `failures` form.
- **A wait's arguments:** what a wait has seen of a standing break, carried in `restart`.
- **Not a record:** a `lead-suite` folder's `owner.json` gains `pidStarted`. It is read on the machine that wrote it,
  and a folder without it is judged as today.

Every addition is optional, so a record or binding written before it stays valid: a minor version. A record
written after it is refused by an older generation, as any new field is. The hosted snapshot carries the record as
it is, so no renderer version changes; a hosted page words the new fields once its viewer is redeployed from the
release's bundle.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-3556:** `test_check_failures.py`, `test_merge_queue.py`, `test_journal_kinds.py`, `test_narrator.py`,
  `test_run_tests.py`, `test_run_delivery_tracker.py`, `test_orchestration_adopter.py`, `test_registry.py`,
  `test_own_deliveries.py`, `test_delivery_views_page.py` (the page lane), and in `hosted/delivery-viewer`,
  `npm run typecheck`, `npm test` and `npm run test:browser`.
- **V26-3982:** `test_run_delivery.py`, `test_run_delivery_supervisor.py`, `test_merge_queue.py`,
  `test_journal_kinds.py`, `test_delivery_views_page.py`.
- **V26-3948:** `test_merge_queue.py`, `test_lead_wait.py`, `test_orchestration_state.py`,
  `test_run_delivery_supervisor.py`, `test_journal_kinds.py`.
- **V26-3842:** `test_merge_queue.py`, `test_orchestration_state.py`, `test_run_delivery.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`, `test_delivery_views_page.py`.
- **V26-4156:** `test_merge_queue.py`, `test_run_delivery_supervisor.py`, `test_run_delivery.py` (the `lead-suite`
  rows), `test_journal_shape.py`.
- **V26-4131, V26-4138 and V26-4139:** as their tickets name them; V26-4138's are `test_delivery_views_page.py`,
  `test_delivery_views_render.py`, `test_run_delivery_supervisor.py` and `test_declared_mechanics_corpus.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode
  under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- The reader's tests are in-process, over fixture files, and start nothing.
- Queue cases join `CheckVisibilityTests` and `LeadSelectionTests` and use the adopter those classes build.
  `lead-suite` cases join `IntegrationStepTests` and `LeadSuiteTests`. V26-4156's cases join `WorkRootSafetyTests`
  and `SupervisorBlockerTests`. No class is added that builds a fixture of
  its own, and none is marked `run_serially`.
- The runner's `--failures` cases share the fixture suites `tests/test_run_tests.py` already runs, as one more
  argument where a failing run exists.
- Page cases run in the one Node run the page lane already makes.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The operator rules on decisions 4 to 20 and approves this plan after its review aligns. Decisions 21 to 32 are
   the lead's rulings of 2026-12-09 under the operator's delegation, recorded, not pending, among them decision 28,
   that a known failure carries across the queue's own landings until a landing runs its check and passes it.
2. The tracker edits above are made before `lead-setup`. Epic 5, on which V26-3842 builds through V26-3950, is merged
   (#614).
3. The operator approves cutting the candidate that carries this wave, and its application here.
4. After the candidate is applied here, follow-up V26-4162, outside this epic's stories, sets `report` on this
   repository's catalogue checks, with V26-4131's named-ids template beside each (decision 31), and
   `fullHealthReports` in `.agents/orchestration.json`, each check with a report path of its own (decision 29).
   Finish line 11 is met by the epic's own fixture delivery, not by V26-4162 (decision 32).
5. The operator approves promoting the final on the same commit.

## Risks

- **A carried declaration lasts until a landing runs its check and passes it.** By decision 28 it moves with every
  queue landing that excused the check or didn't run it, so it can stand across many merges. The repair it names is
  how it ends: the landing that carries it runs the check, the check passes, and the declaration lapses. Any base
  move the queue didn't make lapses it too.
- **Open question: why the stop was silent.** The wake on `base.broken` and the Needs you item both predate the
  ticket. This plan assumes the lead's wait started after the break, and fixes that. If the delivery ran on a
  generation without V26-3843, nothing more was open, and decision 19 is then an addition the operator may drop.
- **Bun's JUnit report is not produced in this repository.** The hosted viewer runs Vitest, so a Vitest fixture is
  recorded here. A Bun fixture is taken from a Bun run elsewhere and confirmed when the candidate is applied in a
  repository that runs Bun. If Bun's report names no file, criterion 2 of V26-3982 holds for names only.
- **A failed row on a merged piece.** An excused check keeps `state: failed`. Any reader that counts failed rows
  without reading `known` will show a merged piece as failing. The line map is changed here; the built-in page is
  not, and prints the row as failed.
- **A report is input from the checked code.** The reader opens no link out of the checkout, FIFO or device, bounds
  the bytes it reads before parsing, refuses a document type declaration, and bounds every string it keeps. A report
  can still lie about totals; it never passes or fails a check, and a list it leaves incomplete excuses nothing.
- **Flake patterns after a report is declared.** Ids change with decision 8. An adopter whose patterns match the
  old ids loses their retries until the patterns are updated. The guide says so, and `doctor` is not changed to
  check it.
- **Size.** V26-3556 is the program's largest story in this epic: a reader, a binding key, a form, three views and
  the runner. If its review does not converge, its views (line map, tracker post, hosted row) split into a story
  of their own by a plan change, after the record half merges.
- **One lane.** Four stories in turn is the slow path. Decision 20 says how the lead may split it.
