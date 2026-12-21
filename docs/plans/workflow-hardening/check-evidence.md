---
title: Leave evidence a failed check can be judged by, and select what a change needs - Plan
type: feat
date: 2026-12-17
topic: check-evidence
reviewSlug: workflow-hardening-check-evidence
execution: code
status: approved
approved: 2026-12-17
---

# Leave evidence a failed check can be judged by, and select what a change needs - Plan

## Goal

A failed or timed-out check leaves evidence that names what failed, and a change is checked by the tests that read it:

- a check stopped at its limit is recorded as timed out, with its limit, its elapsed time and what it reported before it
  was stopped, in the queue and in a lane's `gate` and `check`; a diff-scoped check's limit can grow with its scope, and
  a check whose slowest run nears its limit is said to before it starts;
- a failed gate keeps its whole output, and a failed `check` or `gate` names its failing tests from the check's declared
  report or the binding's failure pattern, or says why it can't;
- `run-tests.py` honours a repeated `-p`, writes `--failures` only for what ran, and writes what it found when it is
  stopped;
- a story's proposal names the test modules that name a definition the story changes, or a command it changes, beside the
  declared readers;
- before an integration review, the lead is told which test modules both sides of the merge touch and runs them at the
  merged head, under the delivery's own key;
- `mutants` runs under an integration review's round, under the delivery's own key;
- a lane runs each module its story touches whole, a run of some of a module's tests is recorded as partial, and the
  hand-off and the lead's acceptance show it as partial;
- this repository's binding declares a failure report and a named-tests template for every check its runner runs.

This is epic 5 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4251.
Its stories are V26-4237, V26-4238, V26-4161, V26-4177, V26-4207, V26-4167, V26-3836, V26-4201, V26-3706, V26-3709,
V26-3864 and V26-3868, with pins V26-4196, V26-4198, V26-4199, V26-4200, V26-4202, V26-4203, V26-3707 and V26-3708
riding with the stories that edit or test their code. V26-4162 is done in the wave's release-apply change, not on the
integration base (decision 20). V26-4197, V26-3837, V26-3865, V26-3866, V26-3867 and V26-3869 are already overtaken and
close as obsolete; V26-3863 closes as a duplicate of epic 3's V26-3859 (see Tracker changes before setup).

## How it works today

Read from main at `12a782df` (the program plan, waves 1 and 2's approved plans; linear-v4.12.0 applied). Functions are
named by file; line numbers are left out because they move. Epics 1 and 2 (wave 1) and epics 4 and 6 (wave 2) land
before this epic is set up. Where they change what this epic reads, that is said in place, and lanes re-read those
functions at the integration base they start from.

**A check's time limit and a timed-out run (V26-4237).**

- The queue runs a check through `Runner.run_one` in `skills/orchestrate-work/scripts/merge_queue.py`, bounded by the
  check's `timeoutSeconds`, else the binding's `checkTimeoutSeconds`. `selection_errors` and `binding_errors` refuse a
  limit above `checkTimeoutCeiling`. `check_definition` in `delivery_state.py` digests the limit into the definition.
- `run_process` runs the argv in its own session; on a timeout, `_communicate` and `_communicate_measured` call
  `kill_group`, which sends `SIGKILL` to the group at once, then drain the pipes for `DRAIN_SECONDS`. A check gets no
  chance to write anything as it stops.
- In the queue (`Runner.run_checks`), a timed-out run's row reads `state: timed_out`, its output goes to `save_log`, a
  declared report is read (`check_failures.read`; a runner that died before writing it reads as `unread`), and
  `check.failed` carries `timedOut: true`. Its words are "{check} ran out of time". The row carries no limit, and the
  line map (`skills/delivery-views/assets/line-map.js`, `STEP_WORDS` and the failure rows) says "timed out".
- `run-checks` (`Runner.run_records`, used by run-delivery's `check` and by `gate` for gates named by a check id)
  records a timed-out run as `result: failed`, appends "merge-queue: stopped after N seconds" to its kept log, and reads
  no declared report at all, for a failed run or a timed-out one. The record carries no `timedOut` and no limit.
- An inline gate (an argv in `.agents/run-delivery.json`'s `gates`) runs through `run_group` in
  `skills/run-delivery/scripts/run_delivery.py`, which raises `Stop("... took longer than Ns and was stopped")` on its
  timeout. `gate` ends there: no `gates.json` is written, so nothing is recorded for the head. That is the case the
  ticket saw (a 1,200s limit, a run lost at a story's final head).
- Nothing reads a check's history against its limit before a run. The queue's `checkHistory` keeps the last five passing
  durations per check, and the machine ledger keeps each check's cost (`Runner.record_cost`, `Ledger.estimate`,
  `estimate_from`). Epic 2's V26-4075 adds the slowest passed run to what `estimate_from` gives.
- No limit depends on the change. Epic 2's V26-4226 adds `scope: "diff"` checks that take their scope as a file through
  `{scopeFile}` (the candidate's changed paths that exist in the tree), written by `run_checks`, `rerun_on_base` and
  `run_records`.

**A failed check's log and its failing tests (V26-4238).**

- The queue keeps every failed or timed-out check's whole output (`save_log`, stdout then stderr) and names its
  failures from a declared report, else the binding's `checkOutput.failurePattern` (`Runner.failures`,
  `Runner.reported`).
- `gate` keeps the last 15 lines of an inline gate's output (`tail` in `gates.json`) and nothing else; a gate named by id
  keeps the run-checks log path. Neither names a failing test: `run_records` doesn't read reports and doesn't apply the
  failure pattern, and `record_line` prints the result, the time and the log path.
- `check_failures.py` reads `junit` and `check-failures/1` reports. It has no reader for a runner's console output; the
  failure pattern is the binding's way to name failures from output.
- Nothing tells a lane or the lead that a check without a declared report and without pattern ids can't be matched by a
  flake or a known failure (the ticket's `check.failed failing: []`).

**`run-tests.py` (V26-3836, V26-4196 to V26-4203).**

- `main` declares `-p/--pattern` with one default, `test_*.py`; a repeated `-p` keeps only the last, so a run meant for
  several modules runs one and reports OK. `--budget` refuses a non-default `-p`.
- `_discover_and_run` writes `--failures` when the run didn't pass, or for named ids that ran anything. `report` returns
  False for a run in which nothing ran, so an empty run (exit 5) writes a `check-failures/1` document with
  `totals: {ran: 0, failed: 0}`, which a declared report then reads as "0 of 0 failed" instead of unread (V26-4196).
- On `SIGINT` or `SIGTERM` (`_interrupt`), `run_suite` stops every worker; `_discover_and_run` writes the progress
  record as stopped and returns 130. It writes no `--failures`, so a queue that timed the run out reads its report as
  unread.
- The module docstring is a raw string since `abf02f45` (V26-4131): V26-4197 is fixed.
- `failures_document` lists a crashed or timed-out unit under its unit id, with no rerun when the id is a split unit
  (`"[" not in ...`). Nothing pins that (V26-4202). A `setUpClass` error is listed under its owner's dotted id
  (`entry["base"]`), with a "setUpClass failed:" message; `Progress.document` is pinned with a hand-made result
  (`test_a_fixture_error_counts_as_a_failure_and_takes_nothing_from_the_tests_that_passed`), but no runner case writes
  `--failures` for one (V26-4200). A timed-out unit's progress failure carries its kept log under `<record>.logs/`
  (`test_a_hanging_unit_...` asserts it); a crashed unit's doesn't have a case (V26-4203).

**The JUnit reader (V26-4201).** In `check_failures.py`'s JUnit parse, a failure's id is `classname.name` unless
`name` starts with `classname` (then `name`), and its file falls back to the nearest enclosing `testsuite`'s `file`. The
fixtures in `tests/fixtures/check-failures/` never reach either rule alone: `bun.xml` gives each `testcase` its own
`file`, and `jest.xml`'s classname equals its name.

**What a change selects (V26-4161, V26-3837).**

- `story_proposal` (behind `check --proposed`, `review-prepare` and the hand-off's "proposed checks not passed") and
  `proposed_checks` (behind `lead-accept` with no `--checks`) take: the test modules the diff changes
  (`tests/test_x.py` as `tests.test_x`), the story's own catalogue entries, and what the state tool's `resolve_selection`
  adds: the guards and each declared reader's checks, with prerequisites.
- Readers are declared in the binding's `selection.readers`, never inferred
  (`docs/solutions/best-practices/select-by-what-reads-a-change-2026-11-08.md`); the queue's carry across a base move
  relies on that. This repository's binding has eight reader entries; since `bb461f34` (V26-3674) one maps
  `run_delivery.py`, `merge_queue.py`, `delivery_state.py`, `collab.py` and `journal-kinds.json` to
  `tests.test_journal_shape`, which is V26-3837's gap.
- A test that calls a command's handler with hand-built arguments, as `tests/test_collab_colead_runtime.py` does for
  `rd.lead_assign` with a `types.SimpleNamespace`, reads that handler's signature, but no reader names it, so a story
  changing `lead-assign`'s arguments isn't proposed that module (V26-4161).

**Integration merges (V26-4177).** `lead_integrate`'s `merged` fact checks the head is a merge and journals
`integration.merged` with the target's head and the conflicts named. The orchestration guide's "Reviewing an
integration base for the default branch" says to merge the target, restore the standing settings, run the integration
gates, then review; it doesn't say to run the modules both sides touched at the merged head. `check` takes only a story
key (`Config.require`), so there is no recorded way to run checks under the delivery's key.

**`mutants` (V26-4207).** `mutants_cmd` takes a story key through `Config.require`, keeps its copy at
`<work>/mutants/<key>` and its record at `review/<key>/mutants/<name>.json`. An integration round's folder is
`integration_dir(c)` (`review/<delivery>/integration/`), with `round-N.meta.json` once prepared and `round-N.json` once
reduced. The delivery's key is refused, so an integration lens files its mutants under some story.

**A lane's partial runs (V26-4167).**

- A catalogue id in this repository is a whole test module, and `check` runs catalogue ids only, through run-checks. A
  lane that runs some classes of a module does it with `claim -- .venv/bin/python scripts/run-tests.py <ids>`, which
  records nothing; the hand-off then reads that module "named only", or "recorded ... passed" from an older whole run at
  an ancestor.
- The queue already runs a check's `namedTests` template with test ids for a declared flake's retry
  (`Runner.run_one(..., ids)`, `narrowed_ids`, `shown`), and only from a check that declares both `namedTests` and a
  `report`.
- `handoff_records` gives the hand-off's evidence: per check, the latest kept record at the head or its nearest ancestor.
  `kept_records` reads `checks.jsonl` and the last gate run. The guide's lane brief template ("The focused lane profile")
  says to run the unit's sensors only, not that a touched module runs whole.

**This repository's binding (V26-4162).** `.agents/orchestration.json` declares 143 catalogue entries; each `tests.*`
entry runs `.venv/bin/python -B scripts/run-tests.py --workers 4 -p <file>`, and `tests/test_own_deliveries.py` pins
that argv exactly. None declares a `report` or `namedTests`, and there are no `fullHealthReports`. The installed
generation reads both keys (they shipped with V26-4116). The integration recipe in `docs/own-deliveries.md` restores the
target's `.agents/orchestration.json` and carries back only the reviewed hosted catalogue and reader additions, so a
binding change made on an integration base never reaches `main` that way.

**Pins re-read at `12a782df`.**

- V26-3706, V26-3707, V26-3708: nothing asserts that `lead-suite`'s or `full-health-run`'s argv sees
  `AGENT_SKILLS_MACHINE_CLAIM` naming its own claim; the waiting-run test in `SupervisorBackgroundHealthTests` asserts
  "(waiting for the machine)" while waiting but not its absence once admitted; the cost assertions for `lead-suite`
  (`LeadSuiteTests`) and `fullHealth` cover passed runs only.
- V26-3709: `delivery_option` returns "" with no delivery; no test asserts that a plan-review brief's claim command
  carries no `--delivery`.
- V26-3864: `candidate_ownership` reads `git diff --name-only -z` with `errors="surrogateescape"` when the record has no
  `laneRegions`; no row uses a name that isn't UTF-8, so `errors="replace"` survives.
- V26-3868: `accept_story`'s branch for a row accepted but pending or not queued (the Stop naming
  `repair --subject KEY`) has no row. Its other branch, a row already carrying the mark, is pinned by
  `test_a_requeue_with_repair_names_the_stopped_candidate_and_keeps_a_mark_it_already_carries` (`160259d2`).
- V26-4198, V26-4199: `test_a_base_rerun_takes_its_failing_tests_from_the_report_too` shows the base re-run starts
  without the candidate's report, but no row has a prepare step leave a report the base run then doesn't write; no row
  times out a check that declares a report and asserts its `found` on the row and on `check.failed`.

Notes in `docs/solutions/` that bear on this work:
`best-practices/select-by-what-reads-a-change-2026-11-08.md` (readers are declared; decision 9 keeps the queue's
selection on them), `test-failures/qualifier-sensors-read-the-real-machine-ledger-2026-11-25.md` (V26-3869's fix) and
`best-practices/suite-time-is-the-processes-tests-start-2026-11-14.md` (what a new case costs).

## Scope

**V26-4237: a timed-out check is recorded, its limit can follow its scope, and a near limit is said.** The queue, the
lane's `check` and `gate` record a run stopped at its limit as timed out with the limit and elapsed time, and keep what
it reported before it stopped. The queue lets a check finish its own stop before killing it. A diff-scoped check may
add seconds per scoped path. A check whose slowest passed run reaches 90% of its limit is announced before it runs.
Pins V26-4198 and V26-4199 ride.

**V26-4238: a failed check keeps its log and names its failures.** An inline gate keeps its whole output; run-checks
reads a declared report and the failure pattern as the queue does; `check` and `gate` print the failing tests, and a
failure with none to name says why and names the declaration.

**V26-4161: the proposal names a change's callers.** `check --proposed` and `lead-accept`'s proposal add the test
modules that name a definition or command the story changes, each with why.

**V26-4177: the modules both sides touch run at the merged head.** `lead-integrate merged` and `check <delivery>
--proposed` name them; `check` runs them under the delivery's key; `lead-integrate review-prepare` shows their state;
the guide says to run them before the integration review.

**V26-4207: `mutants` runs under a prepared integration round, under the delivery's key.**

**V26-4167: a partial run is recorded and shown as partial.** `check <key> <id> --tests <ids>` runs some of a check's
tests and records them as partial; the hand-off, the proposal and `lead-accept` show it as partial and never count it
as the check's pass; the lane brief says to run each touched module whole before hand-off.

**V26-3836: `run-tests.py` honours a repeated `-p` and writes `--failures` only for what ran.** Pins V26-4196, V26-4200,
V26-4202 and V26-4203 ride, with the runner's side of V26-4237: a stopped run writes what it found.

**V26-4201, V26-3706, V26-3709, V26-3864, V26-3868: pins.** Each a test, no product change; V26-3707 and V26-3708 ride
with V26-3706.

**V26-4162: this repository's binding declares its reports.** In the release-apply change (decision 20).

## Decisions recorded here

The program's rulings, from `docs/plans/workflow-hardening/plan.md`:

1. **Candidate first** (program decision 4). This epic changes record shapes, so its wave goes out as a candidate.
2. **The base is asked at setup** (program decision 1).
3. **Known flakes proceed** (program decision 6), for this epic's own candidates as epic 2 delivers it: a named test
   an open flake ticket matches, in a module the candidate doesn't change.

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

4. **One limit rule, `check_limit(check, binding, scope_paths)`.** A pure helper in `merge_queue.py`: the check's
   `timeoutSeconds`, else `checkTimeoutSeconds`, plus `timeoutPerPath` times the number of paths in its scope file when
   the check is `scope: "diff"` and declares `timeoutPerPath`, never above `checkTimeoutCeiling`, rounded up to a whole
   second. The queue's run, its retry and its base re-run, and run-checks, all take their limit from it; the base
   re-run counts the base's scope. `timeoutPerPath` is a positive number of seconds; `binding_errors` and
   `selection_errors` refuse it on a check that isn't `scope: "diff"`. `check_definition` digests it, since it changes
   how the check runs. Per-path is the only per-unit allowance: a scoped path is the one unit the tool can count before
   a run. A check that selects its own tests from one widely read file (the ticket's case) still needs a larger
   `timeoutSeconds`; decision 6 is what makes that visible.
5. **A check stops itself before it is killed, and nothing in its group outlives it.** On a timeout `kill_group` sends
   `SIGTERM` to the group, then `SIGKILL` to the group once the leader has exited and both pipes have reached end of
   file, or `STOP_GRACE_SECONDS` (5) pass, whatever the leader did, as `_stop_all` in `scripts/run-tests.py` does (the leader stays unreaped until then, so its group id
   stays reserved). A runner started by a wrapper leader (`sh -c`) that exits on `SIGTERM` keeps the grace to write its report, since
   it still holds the pipes. A child that ignores `SIGTERM` therefore never outlives a leader that obeyed it, and today's
   guarantee, that the children a check spawned go with it, holds. The grace is spent reading both pipes, in
   `_communicate` and `_communicate_measured`, without reaping the leader, so a check that prints as it stops never
   blocks on a full pipe; after the `SIGKILL` the pipes are drained for at most `DRAIN_SECONDS`, as today, and a
   descendant outside the group that still holds them is not waited for. The run is still `timed_out` and `seconds` is
   its elapsed time to the end of the grace. An inline gate's `run_bounded_group` (decision 7) stops its group as this
   `kill_group` does and reads what is left of the output for at most `DRAIN_SECONDS`, so a descendant that left the
   group never holds the gate. `stop_group`, which returns once the leader has gone, is unchanged for its other callers.
   On Windows `kill_group` is unchanged.
6. **A near limit is said before the run.** Before starting a check, the queue and run-checks read the slowest passed
   run the machine ledger holds for it (`Ledger.estimate`, with epic 2's slowest figure). When that reaches 90% of
   `check_limit`, run-checks prints to stderr, before the run, "<id>: its slowest passed run took Ns, P% of its Ls
   limit[; its scope holds K paths]; past the limit it is stopped and recorded as timed out", which `check` and `gate`
   pass through; the queue sets the row's `slowestSeconds`. The ticket's "at similar selections" isn't kept: no history
   records a run's selection, and the slowest passed run is the cautious figure.
7. **What a timed-out run records.**
   - Queue: the row gains `limitSeconds` when the check starts; a timed-out row keeps it. `check.failed` gains
     `limitSeconds` and `seconds`, both optional and written only when `timedOut`; its head words become "{check} ran
     out of time[ at its {limitSeconds:seconds} limit]". The line map says "timed out at its Ns limit" for a timed-out
     row with `limitSeconds`, and "its slowest run took Ns of its Ns limit" on a pending or running row with
     `slowestSeconds`. A base re-run's `baseRerun` on the row gains `limitSeconds`, the limit `check_limit` gave it from
     the base's scope. A report the check wrote before it stopped is read as today, and the row's `found` says it
     (V26-4199's row). A timed-out run's list is never complete (epic 2's decision 8), so nothing about flakes or known
     failures changes.
   - run-checks: a timed-out record keeps `result: failed`, so `handoff_records` and the evidence fields are unchanged,
     and gains `timedOut: true`, `limitSeconds`, and what decision 12 reads. `record_line` says "timed out at its Ls
     limit after Ns".
   - Inline gate: `gate` runs it through a new `run_bounded_group` (beside `run_group`, which keeps raising for its
     other callers), which stops the group as decision 5's `kill_group` does and reads what is left of the output for at
     most `DRAIN_SECONDS`, and returns the code, the output so far and whether it timed out. A timed-out gate is a
     failed gate: its result has `exit: null`, `timedOut: true`, `limitSeconds`, `seconds`, the kept log (decision 11),
     and its record `result: failed`; `gates.json` is written as for any failure, and `--keep-going` goes on after it.
     `gates_summary` words it "<id> timed out at its Ls limit".
8. **Resuming a timed-out run is declined.** A rerun that skipped units the timed-out run passed would need the check
   to say what passed, which `check-failures/1` doesn't carry, and a partial pass is no evidence of a whole run under the
   queue's reuse rules. The record says what ran instead; the ticket's resume bullet is removed.
9. **Callers are proposed, never selected by the queue.** The queue's `select`, `resolve_selection` and the base-move
   carry read only declared readers, as the 2026-11-08 note settled. A new helper in `run_delivery.py`,
   `caller_modules(c, base, head, root, read_at=None)`, adds to the lane's and lead's proposal only:
   - For each `.py` file the diff changes outside the test folders, it parses the file at `base` and at `head` with
     `ast` and takes the changed definitions: each top-level function or class, and each method, whose source differs,
     or that was added or removed; each module-level name whose assigned value differs; and, one level up, each
     definition in the same file whose body names one of those (a direct caller).
   - In a changed definition that builds an `argparse` parser, each changed line is attributed to the nearest earlier
     `add_parser` call, or a call that wraps it, whose first string argument names a sub-command; that command is
     changed. A changed definition whose name is a command's name with `-` for `_` (`lead_assign` for `lead-assign`)
     changes that command too.
   - A test module at `head` reads a change when its text names the changed file (its module stem, as in
     `run_delivery`, or its path) and either names a changed definition as a whole word, or holds a changed command as a
     quoted string. `git grep` at `head` finds them without a checkout. `main` and dunder names are never matched. A
     `read_at` argument, `head` by default, names the commit whose test modules are read; for an integration it is the
     merged head, while the changed definitions come from one side (decision 10).
   - Each module maps to a catalogue id as `proposed_checks` already maps a changed test file (`tests/test_x.py` to
     `tests.test_x`), and is proposed with why: "names lead_assign, which the story changes in
     skills/run-delivery/scripts/run_delivery.py". A name that more than 25 test modules match isn't proposed module by
     module; the proposal says so, naming it and the count.
   - Only Python sources are read this way. Other languages keep their declared readers (Risks).
10. **The modules both sides touch.** `integration_proposal(c, merge)` computes, for each parent of the latest
    `integration.merged` head, its touched set from the merge base: the test modules it changes, the declared readers'
    checks of the paths it changes (guards left out), and `caller_modules`. Each side's `caller_modules` reads that
    side's changed definitions and commands (merge base to that parent) and matches them against the test modules at the
    merged head, never at the parent's head, so a test module the other side added that names a definition this side
    changed is in this side's set. The set to run is the intersection: a module one side changed or reads, that the
    other side also changed or reads. It is shaped as `story_proposal`'s result, so `proposal_lines` prints it, with
    records from `integration/checks.jsonl` at HEAD's tree. `lead-integrate merged` prints it after it journals; `check
    <delivery> --proposed` prints it; `lead-integrate review-prepare` prints each module's state at the round's head and
    refuses nothing.
11. **The delivery's key under an integration step.** `check` accepts the delivery's key when the record has an
    integration step (`record_integration()`) and it runs in the lead's checkout (`require_lead_checkout`); its records
    go to `integration/checks.jsonl`. `mutants` accepts it only while an integration round is prepared: a
    `round-N.meta.json` in `integration_dir(c)` with no reduced `round-N.json`; its record goes to
    `integration/mutants/<name>.json`, and its copy is `<work>/mutants/<delivery>`. Otherwise the delivery's key is
    refused as today, writing nothing, with words that say when it is accepted. A story key works as before. The
    integration lens brief's seed names `mutants <delivery> <name>`.
12. **What run-checks reads of a failed run.** `run_records` reads a declared report of a failed or timed-out run the
    way `run_checks` does (clear before, read after, clear after) and records `found`; it records `failures`, the ids
    `Runner.reported` gives (the report's, else the failure pattern's), bounded at `STOP_FAILURES` with `more`. A
    failed run that names none and declares no report gets `hint: "no-report"`. `record_line` prints the failing ids
    (the first five, then "and N more"), the report's totals when read, and for `no-report`: "<id> names no failing
    test and declares no report, so a flake or a known failure can't be matched to it; see config.md's `report`".
13. **An inline gate's log.** `gate` captures an inline gate's merged stdout and stderr as bytes and keeps them whole,
    byte for byte, at `review/<key>/gate-logs/<head>-<id>.log`, for a failed or timed-out gate; the result's `log` names
    it, and the printed result names it after the tail. Failures are named from the binding's
    `checkOutput.failurePattern` when it declares one; an inline gate has no report. `tail` stays, from the decoded
    output.
14. **Console parsers are declined.** V26-4238's extraction from jest, pytest or go test output is not built: each
    runner writes JUnit (`jest-junit`, `--junitxml`, `go-junit-report`), which `check_failures.py` already reads through
    a declared `report`, and console formats vary by version and reporter. The hint (decision 12) points at the
    declaration. The ticket is rewritten to that.
15. **A partial run.** `check <key> <id> --tests <ids>` runs one catalogue check's `namedTests` with the given test ids
    through `run-checks --tests`. run-checks refuses it for a check that doesn't declare both `namedTests` and `report`,
    and for more than one check. The check's prerequisites run whole first. The run passes only when its report shows
    each id ran and passed (`Runner.shown`). Its record gains `only: [ids]`. A record with `only`:
    - never counts as the check's run: `handoff_records`, `gate_guards`' reuse and `story_proposal`'s `records` leave it
      out, so the queue is never handed a partial pass as evidence;
    - shows as partial: `story_proposal` keeps the latest partial record per check under `partial`; `proposal_state`
      says "ran only <ids> at this tree, not the whole check"; `proposal_unrun` marks it `(partial)`, which the hand-off
      and `lead-accept` print; `checks_recorded` says "<id> ran only <ids> at <head>: <result>; the rest of <id> didn't
      run". Naming each class or test the run left out would need discovery, which only the runner can do; the record
      names what ran and that the rest didn't. `handoff` passes `checks_recorded` the latest partial record per check,
      from `kept_records`, beside `handoff_records`. A `--checks` id whose only record is partial counts as recorded for
      epic 4's never-ran refusal, and is printed partial, never as passed.
16. **The whole-module rule is said where lanes read.** The lane brief template's focused lane profile, step 2, says
    to run every test module the story touches whole through `check` before hand-off, that `check <key> --proposed`
    names them and ends with the command that runs the rest, and that a `--tests` run is for working and shows as
    partial. `skills/run-delivery/SKILL.md`'s `check` and `handoff` rows say the same. Nothing refuses a hand-off for
    it.
17. **`run-tests.py`'s `-p` is honoured.** `-p` takes `action="append"`; discovery runs once per pattern and the units
    are merged by name, each unit once, in the order discovered. With no `-p`, the default `test_*.py`. `--budget`
    refuses any `-p`.
18. **What `--failures` writes.** Nothing when no test ran (exit 5), as on a pass. On an interrupt (`SIGINT` or
    `SIGTERM`), what the units that finished found, with `totals` over those units and `"stopped": true`, written
    before the run returns 130; nothing when no unit finished. `check_failures.read` ignores the unknown key, so a
    stopped run's report reads as an incomplete list (its totals say what ran). `run_suite` keeps its combined result
    reachable on an interrupt so `_discover_and_run` can write it. The docstring says both.
19. **The pins are tests.** V26-3706 to V26-3709, V26-3864, V26-3868 and V26-4201 change no product code. Each pin is
    an assertion added to an existing test where one reaches the state, or a row in an existing class on its fixture;
    no class is added.
20. **V26-4162 is done in the release-apply change, on `main`.** The integration recipe restores the target's binding
    and carries back only the hosted additions, so a binding edit on this epic's base would be dropped. The ticket's
    own note says the same ("do this in the change that applies the release"). The lead makes it in the change that
    applies the wave-3 release here:
    - each catalogue, `alwaysRun` and `fallback` entry whose argv runs `scripts/run-tests.py` adds
      `--failures .failures-<id>.json` to its argv, declares `report: {"path": ".failures-<id>.json", "format":
      "check-failures/1"}` and `namedTests: [".venv/bin/python", "-B", "scripts/run-tests.py", "--workers", "4",
      "--failures", ".failures-<id>.json", "{ids}"]`;
    - `.gitignore` gains `.failures-*.json`. The reports sit at the checkout's root because `run-tests.py --failures`
      doesn't create folders, and a fresh run-checks checkout has no `.orchestration/`;
    - `fullHealthReports` is not set. A whole-suite report would name one check for every module's failures, while
      epic 2's known-flake judgement reads a full run's check from the failure id's catalogue prefix only when the run
      names none. The failure pattern already names every failure this runner prints (`FullHealthRerunMember`);
    - `tests/test_own_deliveries.py` moves its argv pins with it and pins the report paths and templates, and
      `FullHealthRerunMember`'s runner run adds `--failures` and reads it through `check_failures.read` with the
      binding's declared report, so the declaration is proved to read with no new process.
21. **Three lanes.** Lane 1 owns a check's run and record: `run_process`, `kill_group`, `run_one`, `run_checks`,
    `run_records`, `record_rerun`, `check_limit`, the limit keys, `gate`, `run_bounded_group`, `record_line` and
    `gates_summary`. Lane 2 owns selection and the delivery key: `caller_modules`, `story_proposal`, `proposed_checks`,
    the proposal printers, `integration_proposal`, `check`, `mutants_cmd`, `lead_integrate`'s `merged` branch,
    `integration_review_prepare`'s print, `handoff_records`, `handoff`'s partial records, `checks_recorded`,
    `kept_records`' callers, and, in tier 2 after lane 1's stories merge, `run_records`' and `run_claimed`'s `--tests`
    path. Lane 3 owns `scripts/run-tests.py` and the pins. No function is edited by two lanes at once (see Shared
    resources).

## Out of scope

- Inferring readers for the queue's selection or carry (decision 9): declared readers stay the queue's.
- Built-in parsers of runners' console output (decision 14).
- Resuming a timed-out run (decision 8).
- Limits that grow by anything but a diff check's scoped paths (decision 4); an inline gate's limit stays fixed.
- Refusing a hand-off for a module not run whole (decision 16): it is shown, not enforced.
- The forge snapshot's checks for the integration's change request: epic 3's V26-3859 (V26-3863 closes as its
  duplicate).
- Athena's harness `gate` (`packages/cli`), where V26-4237 and V26-4238 were seen: the program puts Athena out of scope,
  and this epic delivers their outcome in this repository's `gate`, `check` and queue, as epic 2 did for V26-2073.
- The queue's verdicts on a failed check (epic 2), and pushing stops to the lead (epic 3).
- The suite budget's numbers and every load-flake (epic 1).

## Finish line

1. A queue fixture check that hangs past a 3s limit is `timed_out`, its row carries `limitSeconds: 3`, `check.failed`
   carries `limitSeconds` and `seconds` and reads "ran out of time at its 3s limit", and the line map says "timed out at
   its 3s limit". A check that writes its report on `SIGTERM` has that report's `found` on its row and on
   `check.failed`; one that ignores `SIGTERM` is killed after the grace and its processes are gone; a check whose
   leader exits on `SIGTERM` while its child ignores it leaves no process behind: the child's pid is gone after the
   run.
2. A diff-scoped fixture check whose run takes 4s, with `timeoutSeconds: 1` and `timeoutPerPath: 2`, passes with a
   two-path scope (5s) and times out with a one-path scope (3s), through both the queue and `run-checks`; a base re-run
   whose base scope holds fewer paths than the candidate's records the base's limit as its `limitSeconds`; a fractional
   `timeoutPerPath` rounds the limit up; the limit never passes `checkTimeoutCeiling`; `timeoutPerPath` on a fixed check
   is refused by both `binding_errors` and `selection_errors`.
3. Of two passed ledger costs for a check, the slowest at 90% of its limit is announced on `check`'s stderr before it
   runs, and the queue's row carries `slowestSeconds`; with the slowest at 89%, neither.
4. An inline gate that times out writes `gates.json` with `timedOut`, `limitSeconds`, `seconds` and a whole-output log,
   exits 1, and the hand-off reads it "timed out at its Ns limit"; its leader exits on `SIGTERM` while its child ignores
   it, and the child's pid is gone after the gate; with `--keep-going` the next gate runs.
5. A failed inline gate's kept log is byte-identical to the output it printed, invalid UTF-8 included; a failed
   run-checks record names its failing ids from a declared report and, without one, from the failure pattern; a failed
   check with neither prints the one-line hint naming `report`.
6. `run-tests.py -p test_a.py -p test_b.py` runs both modules; `--budget` with any `-p` is refused; an empty run writes
   no `--failures`; a run stopped by `SIGTERM` after a unit failed writes that unit's failing test id with
   `totals.failed` 1 and `stopped: true`, and a queue that times a run-tests check out reads that id through
   `check_failures.read`.
7. A story changing `lead_assign`'s arguments in a fixture proposes the fixture's colead-style module that builds them
   by hand, with why; a story changing only `lead_assign`'s body proposes a module that holds `"lead-assign"` and names
   `app` but never `lead_assign`, and not a module holding a neighbouring command's quoted name; a change to a parser
   entry proposes a module that runs that command by its quoted name; a module that names the definition but not its
   file isn't proposed; `select` and the queue's selection are unchanged.
8. After `lead-integrate merged` on a fixture where one side changes a function and the other side adds a test module
   that names it, in either order of sides, the printed set is exactly that module, with the `check <delivery> ...`
   command; `check <delivery> <id>` records under `integration/checks.jsonl`; `lead-integrate review-prepare` prints its
   state; the guide's integration section carries the step and a pin holds it.
9. With an integration round prepared, `mutants <delivery> <name>` writes its record under `integration/mutants/`;
   without one, the delivery's key is refused and nothing is written; a story key works unchanged.
10. A `check <key> <id> --tests <ids>` run is recorded with `only`, and fails when its report doesn't show every id ran;
    the hand-off, `check --proposed` and `lead-accept` show it as partial, naming what ran; the hand-off's evidence
    doesn't carry it; `gate` runs a guard whose only record at the tree is partial again rather than reusing it; a whole
    `check` run at the same tree shows as complete. The rendered lane brief carries the whole-module rule.
11. Each pin's test fails on the mutant its ticket names: `errors="replace"` for V26-3864, a dropped claim variable for
    V26-3706, a pass-list cost for V26-3708, a stale "(waiting for the machine)" for V26-3707, a `--delivery` with no
    delivery for V26-3709, a dropped pending branch for V26-3868, each JUnit rule changed for V26-4201, and each runner
    rule for V26-4196, V26-4200, V26-4202 and V26-4203. V26-3707's and V26-3709's absence assertions first assert that
    what they sit beside is present, so neither passes on a missing line.
12. Every new field and kind is in the registry, the schemas and the guide, and every journal-kinds pin passes.
13. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.
14. After the release is applied, V26-4162's binding change is on `main` with its pins, and one deliberately failing
    catalogue check, run with `check` in a scratch story, prints its failing ids from its report.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4237, V26-4238 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/SKILL.md`, `skills/delivery-views/assets/line-map.js`, `tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/delivery_views_page/line-map-failures.test.mjs`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4161, V26-4177, V26-4207 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_mutants.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 2 | 2 | V26-4167 | `skills/orchestrate-work/scripts/merge_queue.py`, `tests/test_merge_queue.py` |
| 1 | 3 | V26-4201, V26-3706, V26-3709, V26-3864, V26-3868, V26-3836 | `scripts/run-tests.py`, `tests/test_run_tests.py`, `tests/test_check_failures.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_lane_changes.py` |

Every path exists at `12a782df`. No module, script or test module is added, so no catalogue entry, registry list or
lock output is added by hand. Shared files are split by function under Shared resources. V26-4162's files
(`.agents/orchestration.json`, `.gitignore`, `tests/test_own_deliveries.py`) are the lead's, in the release-apply
change (decision 20).

## Stories

### V26-4237. Record a check stopped at its limit as timed out, with what it reported, and let a diff check's limit follow its scope

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/SKILL.md`, `skills/delivery-views/assets/line-map.js`, `tests/test_merge_queue.py`,
`tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/delivery_views_page/line-map-failures.test.mjs`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 4 to 8.

- `check_limit` (pure) beside `undetermined`; `run_one` takes its limit from it with the scope's path count, which
  `run_checks` and `rerun_on_base` know from the scope files epic 2 writes; `run_records` likewise.
- `binding_errors` and `selection_errors` accept `timeoutPerPath` with decision 4's refusals; `check_definition` in
  `delivery_state.py` digests it.
- `kill_group` and both `_communicate` paths take decision 5's grace, leaving the leader unreaped, then `SIGKILL` the
  group once the leader has exited and both pipes are at end of file, or the grace passes, whatever the leader did; `STOP_GRACE_SECONDS` sits beside `DRAIN_SECONDS`.
  `run_bounded_group` stops its group as `kill_group` does and reads what is left of the output for at most
  `DRAIN_SECONDS`.
- `run_checks`' `begin` sets `limitSeconds` and, from `Ledger.estimate`, `slowestSeconds` when it reaches 90%;
  `check.failed` gets `limitSeconds` and `seconds` on a time-out; `record_rerun` writes the base run's `limitSeconds` on
  `baseRerun`. `run_records` prints decision 6's line to stderr before a near-limit check and writes `timedOut` and
  `limitSeconds`.
- `gate` runs inline gates through `run_bounded_group` and records a time-out (decision 7); `record_line` and
  `gates_summary` word it.
- The guide's binding table and `config.md` document `timeoutPerPath`, the grace, and what a timed-out run records;
  `skills/run-delivery/SKILL.md`'s `gate` row says a timed-out inline gate is recorded.

**Extension pins this story owns.** `check.failed` gains optional `limitSeconds` and `seconds` (type `seconds`), with
vectors for both brackets of the new head words; the binding schema's check (the three places a check is described, as
for `report`) gains `timeoutPerPath`; the state schema's queue check gains `limitSeconds` and `slowestSeconds`, and its
`baseRerun` gains `limitSeconds`. `ContractTests`' rows that list a check's keys move with it.

**Riding pins.** V26-4199: a check declaring a report that writes it and then hangs past its limit has `found` (read)
on its row and on `check.failed`; one that never writes it has `found.unread`. V26-4198: a prepare step that writes the
report's path, then a base re-run whose check fails without writing one: `baseRerun.failures` are the failure pattern's
ids, not the prepare step's report's.

**Test scenarios.** Queue rows in `CheckVisibilityTests`, beside `test_a_timed_out_check_says_so_in_its_entry`, on the
adopter it builds; run-checks and gate rows beside the existing `check` and `gate` tests in `tests/test_run_delivery.py`.

- A check that sleeps past a 3s limit: `timed_out`, `limitSeconds: 3`, `check.failed` with both fields and the words.
- A check that traps `SIGTERM`, writes its report and exits: its `found` is read (V26-4199); one that ignores
  `SIGTERM` is killed after the grace, its children gone, and the run takes at most the limit plus the grace plus the
  drain.
- A check whose `sh -c` leader exits on `SIGTERM` while the child it started traps and ignores `SIGTERM`, writing its
  pid to a file: after the run, that pid is gone (polled briefly, then `os.kill(pid, 0)` raises `ProcessLookupError`).
- A check whose `sh -c` leader exits on `SIGTERM` while the child it started traps `SIGTERM`, sleeps about 1s, writes the
  report and exits: its `found` is read.
- A check that prints 1 MB while it stops: no hang.
- `check_limit`, in-process: fixed limit; diff check with `timeoutPerPath` and 0, 2 and 10,000 paths (capped at the
  ceiling); a fractional `timeoutPerPath` (1.1 with three paths on a 1s base: 4.3, so 5) rounds up, which neither truncation nor `round` gives;
  `timeoutPerPath` on a fixed check refused by `binding_errors`, and by `selection_errors` on a selection.
- A diff fixture check whose run takes 4s, at `timeoutSeconds: 1, timeoutPerPath: 2`: with a one-path scope (3s) it
  times out, with a two-path scope (5s) it passes, so the boundary sits a second off the run time on each side. Both
  scopes run through the queue and through `run-checks`.
- A base re-run whose base scope differs from the candidate's: the candidate adds one path and changes another, so the
  base's scope holds one path; the check fails fast on the candidate and takes 4s on the base, at `timeoutSeconds: 1,
  timeoutPerPath: 2`. The base run times out, and its `baseRerun.limitSeconds` is 3, not the candidate's 5.
- Two passed ledger costs for a check with a 3s limit, 1.5s and 2.7s (the slowest at 90%; their median 2.1s is
  below): the row carries `slowestSeconds` and run-checks prints the line before the run. 1.5s and 2.67s (89%):
  neither.
- An inline gate that sleeps past its limit, whose `sh -c` leader exits on `SIGTERM` while its child ignores it:
  `gates.json` written with the time-out, exit 1, the child's pid gone after the gate, the next gate run under
  `--keep-going`, and the hand-off's validation words.
- A run-checks check that times out: `timedOut`, `limitSeconds`, `result: failed`, and `record_line`'s words.
- V26-4198's base re-run row, in `StoppedBaseRerunTests` or `CheckVisibilityTests`, whichever holds the report rows
  after epic 2.
- Page: a timed-out row with `limitSeconds` says "timed out at its 3s limit"; a running row with `slowestSeconds`
  says its slowest run.

### V26-4238. Keep a failed gate's whole log, and name a failed check's failing tests or say why it can't

Lane 1, tier 1, after V26-4237. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/SKILL.md`, `tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/`
and `provenance.lock.json`.

**Design.** Decisions 12 to 14. `run_records` reads a declared report, records `found`, `failures` and `more`, and the
`no-report` hint, through the helpers `run_checks` uses (`check_failures.clear`, `check_failures.read`,
`Runner.reported`, `Runner.failures`). `run_bounded_group` (from V26-4237) returns bytes; `gate` keeps a failed inline
gate's log (decision 13) and names failures from the failure pattern. `record_line` prints the ids, the totals and the
hint. `config.md`'s `report` section and the `check` and `gate` rows say what is printed, and that a runner's JUnit
output is how a jest, pytest or go suite names its failures.

**Test scenarios.** Beside the `check` and `gate` tests in `tests/test_run_delivery.py`, and in `CheckVisibilityTests`
for run-checks' record.

- A failed inline gate printing invalid UTF-8 and 5,000 lines: its log is byte-identical to what it printed; `tail`
  holds its last 15 lines; the result names the log.
- An inline gate whose output matches the failure pattern: its ids printed.
- A run-checks check declaring a JUnit report that fails two tests: the record's `found` and `failures`, and `check`
  prints both ids and the totals; the report is cleared after the read.
- The same with no report and a pattern: the pattern's ids.
- A failed check with neither: the hint line, once, naming `report`.
- A passing check: no report read, no `failures`, no hint (as today).

### V26-4161. Propose the test modules that name what a story changes, including callers that build its arguments

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 9. `caller_modules(c, base, head, root, read_at=None)` returns `{catalogue id: why}` and the
over-matched names; `story_proposal` merges it after the changed test modules and before `resolve_selection`, passing
the ids on as named checks so select adds their prerequisites; its `why` keeps the caller reason. `proposed_checks`
(lead-accept with no `--checks`) adds the same ids after the changed test modules. `proposal_lines` prints the
over-matched line. The `check` row in `skills/run-delivery/SKILL.md` names the callers and says the queue's `select`
doesn't add them.

**Test scenarios.** In `StoryProposalTests`, in-process on its fixture repository, with a fixture `tools/app.py`
holding a parser and handlers and fixture test modules.

- A story changing `lead_assign`'s body: a test module naming `app` and `lead_assign` is proposed with why; one naming
  `lead_assign` but not `app` isn't; one naming `app` alone isn't.
- A story changing only `lead_assign`'s body, not the parser: a module that holds `"lead-assign"` and names `app` but
  never `lead_assign` is proposed, through the handler-to-command rule; a module holding a neighbouring command's
  quoted name (`"lead-accept"`) and naming `app` isn't.
- A story changing only a direct callee of `lead_assign`: the caller's readers are proposed.
- A story changing the parser line of `lead-assign`: a module holding `"lead-assign"` and naming `app` is proposed.
- A story changing a module-level constant: a module naming it is proposed.
- A changed name 26 modules match: no module proposed for it; one line names it and the count.
- A story changing a non-Python file: nothing added by callers.
- `select`'s resolution (`selection_resolution`) for the same diff is unchanged.
- `proposed_checks` for lead-accept carries the caller ids.

### V26-4177. Name the modules both sides of an integration merge touch, and run them under the delivery's key before the integration review

Lane 2, tier 1, after V26-4161. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 10 and 11. First pin what holds: `lead-integrate merged`'s refusals and journal facts
(`IntegrationStepTests`) are unchanged. Then `integration_proposal`; `lead_integrate`'s `merged` branch prints it after
journalling; `check` resolves a delivery key through a new `check_subject(c, key)` returning the key and its records
folder; `check --proposed` with the delivery key prints the integration proposal; `integration_review_prepare` prints
the states. The guide's integration section gains, after the restore and before the integration gates: "Run every test
module both sides of the merge touch, whole, at the merged head: `lead-integrate merged` and `check <delivery>
--proposed` name them and print the `check <delivery> <ids>` command that runs them." The `lead-integrate` and `check`
rows say it.

**Test scenarios.** In `IntegrationStepTests`, on its fixture, and one guide pin in `RunDeliveryAdoptionGuideTests`.

- Side A changes `tools/app.py`'s `run_setup`; side B adds a test module naming `app` and `run_setup`, and also changes
  a test module of its own that A doesn't read; the fixture's binding declares a guard. After `lead-integrate merged`,
  the printed set is exactly that one module, with the command: the guard and B's other module are not in it, so
  including guards or taking the union instead of the intersection fails the row.
- The mirror: side A adds the test module naming `app` and `run_setup`, and side B changes `run_setup`. The printed set
  is the same one module.
- `check <delivery> <id>` in the lead's checkout records under `integration/checks.jsonl`; on a record with no
  integration step it is refused and writes nothing; `check <delivery> --proposed` shows the record as passed at the
  tree.
- `lead-integrate review-prepare` prints each module's state and prepares the round with one not run.
- Guide pin: the step's words, in the integration section, before "Then run the integration review above".

### V26-4207. Let mutants run under a prepared integration round, under the delivery's key

Lane 2, tier 1, after V26-4177. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery_mutants.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 11. `mutants_cmd` resolves its key through `check_subject` with the prepared-round condition;
the record's default path and copy follow it. The integration lens brief's seed names the command with the delivery's
key. The `mutants` row says when the delivery key is accepted.

**Test scenarios.** In `MutantsTests`, on its fixture, with an integration step written to the fixture's record and a
prepared round's meta placed in its integration folder.

- A prepared round: `mutants <delivery> <name>` runs and writes `integration/mutants/<name>.json`; the copy is
  `<work>/mutants/<delivery>`.
- No prepared round (none, or the last reduced): refused, no copy, no record.
- A story key: unchanged (`test_one_killed_and_one_survived_...` stays green).
- The integration brief's seed names `mutants <delivery>`.

### V26-4167. Record a run of some of a module's tests as partial, show it so, and tell a lane to run each touched module whole

Lane 2, tier 2, after V26-4207 and V26-4238. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_merge_queue.py`, `catalog.json`, `profiles/`
and `provenance.lock.json`.

**Design.** Decisions 15 and 16.

- `merge_queue.py`: `run-checks --tests IDS` (the parser and the module-level `run_checks`), `run_records` taking the
  ids for its one check and recording `only`, `run_claimed` passing them to `run_one`. The refusals are run-checks'.
- `run_delivery.py`: `check`'s `--tests`, passed by `check_runs`; `handoff_records`, `gate_guards` and `story_proposal`
  leave `only` records out; `story_proposal` keeps `partial`; `handoff` passes `checks_recorded` the latest partial
  record per check from `kept_records`, and its never-ran refusal (epic 4) counts a partial-only `--checks` id as
  recorded; `proposal_state`, `proposal_unrun`, `proposal_rest` and `checks_recorded` say partial.
- The guide's lane brief template, step 2 of the focused lane profile, and the `check` and `handoff` rows, carry
  decision 16's words.

**Test scenarios.** In `StoryProposalTests` in-process; one run-checks row in `CheckVisibilityTests`; one hand-off row
beside the "named only" hand-off test; one `gate` assertion in
`test_guards_run_where_a_change_is_checked_and_the_lead_sees_what_applies`, on its fixture, wherever epic 1's split puts
it (that case is already among the slowest, so no case is added for it); one rendered-brief assertion in the brief
helper (`brief_names_format_only_when_declared`'s neighbour), in whichever class epic 1's split puts it.

- run-checks `--tests` on a check with `namedTests` and a report: runs only those ids, passes when the report shows each
  ran and passed, record carries `only`; a report that leaves out one of the ids fails the run; a check without both
  keys, or two checks: refused.
- Proposal: a partial pass at the tree reads "ran only ... not the whole check" and is in `run the rest`; a whole pass
  after it reads passed.
- Hand-off: a story whose only record of `tests.test_x` is partial, handed off with `--checks tests.test_x`, is not
  refused; it prints the check partial in "checks run, as recorded" and in "proposed checks not passed"; its evidence
  carries no record for it; `lead-accept` prints the same unrun line.
- Gate: a guard check whose only record at the tree carries `only` (a partial record appended to the story's
  `checks.jsonl`) is run again by `gate`, not reused; the guard's line doesn't say "reused the pass".
- The rendered lane brief holds the whole-module rule.

### V26-3836. Honour a repeated -p in run-tests.py, and write --failures only for what ran

Lane 3, tier 1, after V26-3868 and V26-4237. Test-first. Files: `scripts/run-tests.py` and `tests/test_run_tests.py`.

**Design.** Decisions 17 and 18. `main`'s `-p` appends; `_discover_and_run` discovers per pattern and merges;
`--budget` refuses any `-p`. The `--failures` write condition adds `ran_anything`; the interrupt path writes decision
18's document. The docstring says both.

**Riding pins.** V26-4196 (an empty suite writes no `--failures` and exits 5), V26-4200 (a `setUpClass` and a
`setUpModule` error, through a real run with `--failures`: listed under the owner's dotted id, message starting
"setUpClass failed:" or "setUpModule failed:", a rerun that runs it), V26-4202 (in one run, a timed-out split unit
`Hang[1/2]` is listed with no `rerun`, and a timed-out unit that isn't split keeps its `rerun`), V26-4203 (a crashed
unit's progress failure carries its kept log under `<record>.logs/`).

**Test scenarios.** In `tests/test_run_tests.py`, on its temporary suites; a new case reuses the module's `module` and
`run_runner` helpers.

- `-p test_a.py -p test_b.py`: both run, units once each; the same pattern twice: once.
- `--budget` with one `-p`, matching the default or not: refused.
- An empty suite with `--failures`: exit 5, no file.
- `SIGTERM` to a run whose first unit fails one test and whose second hangs: exit 130, the file lists that test's id,
  with `totals.ran` 1, `totals.failed` 1 and `stopped: true`; `SIGTERM` before any unit finished: no file.
- The same suite run through `merge_queue.run_process` with a 3s timeout (after V26-4237's grace):
  `check_failures.read` of the report returns the failing test's id, with `totals.ran` above 0.
- The four riding pins, each one row.

### V26-4201. Pin the JUnit reader's suite-file fallback and its classname-prefix id rule

Lane 3, tier 1, not blocked. Characterization-first. Files: `tests/test_check_failures.py`.

**Design.** Two in-process rows beside the JUnit reader tests, each an inline document (`junit_of`): a `testcase`
without `file` inside a `testsuite` with `file` takes the suite's; a `testcase` whose `name` starts with its
`classname` has the id `name`, and one whose `name` doesn't has `classname.name`.

### V26-3706. Pin that lead-suite's and full-health-run's argv see their own claim, and that a failed run's cost is in the failed list

Lane 3, tier 1, after V26-4201. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

**Design.** Assertions in existing tests, on their fixtures; no new test. `LeadSuiteTests`' fixture suite script also
writes `AGENT_SKILLS_MACHINE_CLAIM` to a file the test reads, which must equal the admitted claim's id in the ledger's
history; the fixture's `FULL_HEALTH` script does the same, read in the admitted-run test of
`SupervisorBackgroundHealthTests`.

**Riding pins.** V26-3707: in that same admitted-run test, after admission, the next pass's `fullHealth` words are first
asserted present, naming the admitted run, and then asserted not to end with "(waiting for the machine)". V26-3708: in
`test_extra_arguments_a_budget_exit_and_a_failure_each_exit_non_zero_with_their_line`, the failing run's cost entry is
in `failed` and not `passed`; and in a `FullHealthRerunTests` test whose run fails, its cost is in `failed`.

### V26-3709. Pin that a plan-review brief's claim command carries no --delivery

Lane 3, tier 1, after V26-3706. Characterization-first. Files: `tests/test_run_delivery_plan_review.py`.

**Design.** In `test_a_plan_with_no_delivery_binding_or_record_is_prepared_reduced_and_ended`, assert first that each
brief holds its claim command, then that the command has no `--delivery`.

### V26-3864. Pin candidate_ownership's file-system-bytes read of a changed path with no lane regions

Lane 3, tier 1, after V26-3709. Characterization-first. Files: `tests/test_lane_changes.py`.

**Design.** One row: a commit built with `git mktree` and `git commit-tree`, adding a path whose name holds the byte
`\xff` (APFS refuses such a name on disk, so no file is written); `candidate_ownership` with no `laneRegions` returns a
path that `os.fsencode` turns back into the committed bytes, and names it outside the lane. Under
`errors="replace"`, the bytes differ and the row fails.

### V26-3868. Pin accept_story's refusal for a repair accepted while its row is pending

Lane 3, tier 1, after V26-3864. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

**Design.** Beside `test_a_requeue_with_repair_names_the_stopped_candidate_and_keeps_a_mark_it_already_carries`, on
its fixture: a re-queue with `--repair` of a row patched `pending` is accepted, then stops naming
`repair --subject FX-2`, and the row carries no `repair`. The mark-already-carried branch is pinned by that test.

### V26-4382. Pin a stopped suite's report through the queue's check runner, once a check's stop has its grace

Lane 3, tier 1, after V26-4237 and V26-3836. Added mid-delivery: V26-3836's scenario 5 needs V26-4237's grace; V26-3836 converged in 3 rounds without it, so the row moves to its own story rather than reopening a reviewed one.

### V26-4383. test_merge_check's refusing-hook row writes into the check runner's shared hooks directory, so the module fails whenever the queue or run-checks runs it

Lane 2, tier 2, after V26-4161. Added mid-delivery: Found accepting V26-4161: under the runner's core.hooksPath override the row poisons the run's shared hooks directory, so every selection with test_merge_check fails; it's this epic's check-evidence scope.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-4197.** The docstring is raw since `abf02f45` (V26-4131); importing the runner warns nothing.
- **V26-3837.** Since `bb461f34` (V26-3674), `selection.readers` maps `run_delivery.py`, `merge_queue.py`,
  `delivery_state.py`, `collab.py` and `journal-kinds.json` to `tests.test_journal_shape`. Its lasting gap, a reader
  the binding doesn't declare, is V26-4161's.
- **V26-3865.** Pinned by the "an untracked binding" case of
  `test_integration_setup_runs_beside_untracked_files_it_never_reads` (`be06b640`).
- **V26-3866.** Pinned by the same test: an untracked `.agents/deliveries/FX-99.json` proceeds and is listed
  (`be06b640`).
- **V26-3867.** Pinned by its "an untracked harness config" and "untracked run-delivery settings" cases (`590cadcf`).
- **V26-3869.** Fixed by `e492b853` (V26-3862): `_candidate_scenario` in `scripts/qualify-core.py` gives each scenario
  its own ledger, checked in `tests/test_qualification.py` against a ledger recording an override.

**Close as a duplicate:** V26-3863, of epic 3's V26-3859 (the Now page's forge-checks fact needs a producer). Both ask
`snapshot.py`'s forge kinds to give the change request's checks; epic 3 owns the views' facts in the same wave.

**V26-4237.** Remove "Resume, don't restart" (decision 8). Acceptance criteria:

1. A check stopped at its limit, in the queue, `check` or `gate`, is recorded as timed out with its limit and elapsed
   time, and the live view says "timed out at its N s limit".
2. A check gets a grace to stop before it is killed, and a report it writes in that grace is read.
3. A diff-scoped check may declare `timeoutPerPath`; its limit grows with its scope, never past `checkTimeoutCeiling`.
4. A check whose slowest passed run reaches 90% of its limit is announced before it runs.

Add Test Scenarios (this plan's), Execution Posture `test-first`, Expected Sensors, and pins V26-4198 and V26-4199 as
riding.

**V26-4238.** Replace "Name the failures" with: a failed `check` or `gate` names its failing tests from a declared
report or the binding's failure pattern; console parsers are declined (decision 14). Acceptance criteria:

1. A failed inline gate keeps its whole output byte for byte, and its result names the path.
2. A failed run-checks record names its failing tests from a declared report (JUnit included), else the failure
   pattern.
3. A failed check with neither gets one line naming the `report` declaration.

**V26-4162.** Note that it is done in the wave-3 release-apply change on `main` (decision 20), with report paths at the
checkout's root and no `fullHealthReports`; criteria as decision 20 and finish line 14.

**V26-4167.** Scope adds `check <key> <id> --tests <ids>` as the recorded partial run; acceptance criterion 2 reads "a
hand-off whose only record of a module is a partial run says so, naming what ran, and `lead-accept` prints it".

**V26-4177.** Scope's optional command becomes `lead-integrate merged` and `check <delivery> --proposed` naming the
modules, and `check` under the delivery's key. Acceptance adds those.

**V26-4161.** Add Acceptance Criteria: the proposal names each test module that names a definition, a direct caller or
a command the story changes, with why; the queue's selection is unchanged.

**V26-3836.** Acceptance: a repeated `-p` runs every pattern's modules; ride V26-4196, V26-4200, V26-4202, V26-4203.

**V26-3868.** Narrow to the pending-row branch; the mark branch is pinned (`160259d2`).

**V26-4207, V26-4201, V26-3706, V26-3709, V26-3864.** No change; V26-3707 and V26-3708 ride with V26-3706.

## Shared resources

- **`merge_queue.py`.** Lane 1: `kill_group`, `_communicate`, `_communicate_measured`, `run_process`, a new
  `check_limit`, `run_one`, `run_checks`' `begin` and `finish` and its `check.failed` write, `rerun_on_base`'s limit
  argument, `record_rerun`'s `limitSeconds`, `run_records`, `binding_errors` and `selection_errors` for
  `timeoutPerPath`. Lane 2, tier 2 only: `run_records` and `run_claimed` for `--tests`, the module-level `run_checks`
  and `main`'s `run-checks` parser entry. Lane 2's tier 2 starts after V26-4238 merges, so no function is held by two
  lanes at once.
- **`run_delivery.py`.** Lane 1: `gate`, a new `run_bounded_group`, `record_line`, `gates_summary`, `checkout_record`.
  Lane 2: a new `caller_modules`, `story_proposal`, `proposed_checks`, `proposal_lines`, `proposal_state`,
  `proposal_unrun`, `proposal_rest`, a new `integration_proposal`, a new `check_subject`, `check`, `check_runs` (tier
  2), `mutants_cmd`, `lead_integrate`, `integration_review_prepare`, `handoff_records`, `handoff`'s records for
  `checks_recorded` and its never-ran refusal (tier 2), `gate_guards`, `checks_recorded`, the integration brief's seed,
  and the parser entries of `check` and `mutants`. `gate_guards` is lane 2's in tier 2, after lane 1's `gate` work has
  merged; lane 1 doesn't edit it.
- **`delivery_state.py`.** Lane 1: `check_definition`.
- **`journal-kinds.json`, `schemas.json`, `vectors.json`, `tests/test_journal_kinds.py`.** Lane 1 alone.
- **`orchestration-guide.md`.** Lane 1: the binding table's check keys and the timed-out paragraph. Lane 2: the
  integration section and the lane brief template. Different sections.
- **`skills/run-delivery/SKILL.md`.** Lane 1: the `gate` row. Lane 2: the `check`, `handoff`, `mutants` and
  `lead-integrate` rows. Lane 1's V26-4238 adds to the `check` row's printing words before lane 2's tier 2 edits it;
  V26-4161 and V26-4177 edit the row's proposal words, a different sentence, with a region grant if both are open.
- **`config.md`.** Lane 1: the binding's check keys, `report`. Lane 2: `check` under the delivery key. Different
  sections.
- **`tests/test_merge_queue.py`.** Lane 1: `CheckVisibilityTests` and the base re-run class. Lane 2, tier 2: one row in
  `CheckVisibilityTests`, after lane 1's merge.
- **`tests/test_run_delivery.py`.** Lane 1: rows beside the `check` and `gate` tests. Lane 2: `StoryProposalTests`,
  `IntegrationStepTests`, `RunDeliveryAdoptionGuideTests`, the hand-off and brief rows, and in tier 2 one assertion in
  the guards case `test_guards_run_where_a_change_is_checked_and_the_lead_sees_what_applies`, which lane 1 doesn't
  edit. No method is edited by two lanes.
- **`tests/test_run_delivery_supervisor.py`.** Lane 3 alone in this epic, assertions only.
- **`scripts/run-tests.py`.** Lane 3 alone. Lane 1's grace (V26-4237) is what lets the runner's interrupt path run under
  the queue; V26-3836 waits for it for its end-to-end row.
- **Epics 1 and 2 (wave 1, merged before this epic).** Epic 1 splits the large test classes by subject and adds
  `tests/cached_main.py`; this epic adds rows to whichever class holds the named tests after the split and starts
  scripts the way the class does. Epic 1 strips tracker credentials from every test process; no case here needs one.
  Epic 2 adds `scope`, `{scopeFile}`, `preExisting`, `check_failures.known_flakes` and `complete_ids`, exit 75 as no
  verdict, `lead-suite`'s `flaky`, the slowest figure in `estimate_from`, and rows in `CheckVisibilityTests`,
  `KnownFailureTests`, `StoppedBaseRerunTests` and `LeadSuiteTests`. This epic builds on each and changes none of their
  verdicts.
- **Epics 4 and 6 (wave 2, merged before this epic).** Epic 4's `handoff` refuses a named check the lane never ran;
  V26-4167's partial words sit beside it in `checks_recorded` and the proposal. Epic 6's forge budget wraps
  `snapshot.py`, which this epic doesn't edit.
- **Epic 3 (wave 3, beside this epic).** It edits `lead_wait`, the supervisor's attention, `hosted.py`, `render_state.py`,
  the delivery views and `snapshot.py`. Both epics edit `line-map.js` (lane 1 here: the failure rows' words) and the
  journal registry files; each is an insertion at its own key or row. Whichever epic integrates second takes the
  other's merge at `lead-integrate merged`, re-runs both epics' named modules at the merged head (V26-4177's set, once
  it has merged), and keeps both sides.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`; a conflict in the lock alone is resolved by taking either side and running the
  writer.
- **`.agents/orchestration.json`, `.gitignore`, `tests/test_own_deliveries.py`.** Not changed on the integration base
  (decision 20).
- **The machine.** Lane and lens runs claim slots through `gate` and `check`. Timeout cases use limits of a few seconds
  and fixture scripts; no test takes a fixed port or the machine's own ledger (each test process has its own,
  `tests/__init__.py`).
- **Sensors that compare to the base.** `tests/test_journal_kinds.py` and the guide pins read the registry and the
  corpus as merged; each is run again at the base after another lane's story merges.

## Record shape and release

This epic changes record shapes, so its wave goes out as a candidate first (decision 1).

- **Journal fields:** `check.failed` gains optional `limitSeconds` and `seconds`.
- **Record fields:** a queue row's check gains optional `limitSeconds` and `slowestSeconds`, and its `baseRerun` an
  optional `limitSeconds`.
- **Binding keys:** a check's `timeoutPerPath`.
- **Lane-side files (not the record):** run-checks records gain `timedOut`, `limitSeconds`, `found`, `failures`,
  `more`, `hint` and `only`; `gates.json` results gain `timedOut`, `limitSeconds` and `log`; `review/<delivery>/
  integration/` gains `checks.jsonl` and `mutants/`.
- **Commands:** `check --tests`, `run-checks --tests`, the delivery's key for `check` and `mutants`.
- **`run-tests.py`:** `-p` repeats; `--failures` writes nothing on an empty run and writes `stopped: true` on an
  interrupt.
- **Behaviour:** on a timeout, the queue and an inline gate send `SIGTERM` to the group, then `SIGKILL` to the whole
  group after the grace, whatever the leader did.

Every addition is optional or new, so a record or binding written before it stays valid: a minor version. A record
written after it is refused by an older generation, as any new field is. The hosted page words the new fields once its
viewer is redeployed from the release's bundle. V26-4162's binding change rides the release-apply change, read by the
generation that release installs.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`; several, once V26-3836 merges, with `-p` repeated.

- **V26-4237:** `test_merge_queue.py`, `test_run_delivery.py`, `test_journal_kinds.py`, `test_journal_shape.py`,
  `test_narrator.py`, `test_delivery_views_page.py`, `test_orchestration_state.py` (the guide is edited).
- **V26-4238:** `test_merge_queue.py`, `test_run_delivery.py`, `test_check_failures.py`.
- **V26-4161:** `test_run_delivery.py`, and every module its own proposal names (its first real use).
- **V26-4177:** `test_run_delivery.py`, `test_orchestration_state.py`, `test_run_delivery_compounding.py` (it reads the
  integration section).
- **V26-4207:** `test_run_delivery_mutants.py`, `test_round_brief_template_corpus.py`, `test_review_bound_corpus.py`.
- **V26-4167:** `test_run_delivery.py`, `test_merge_queue.py`, `test_orchestration_state.py`,
  `test_round_brief_template_corpus.py`.
- **V26-3836:** `test_run_tests.py`, `test_suite_budget.py`, `test_own_deliveries.py` (it runs the runner).
- **V26-4201:** `test_check_failures.py`. **V26-3706, V26-3868:** `test_run_delivery_supervisor.py`. **V26-3709:**
  `test_run_delivery_plan_review.py`. **V26-3864:** `test_lane_changes.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`; a story that edits the guide or a skill page adds
  `test_orchestration_state.py`, `test_declared_mechanics_corpus.py` and `test_needs_kinds_docs.py`; and the modules
  `check <key> --proposed` names, run whole.
- **The epic:** before the integration review, the modules V26-4177's set names at the merged head; then
  `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the integration candidate,
  on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- `check_limit`, `caller_modules`' parsing and the JUnit pins are in-process. `StoryProposalTests` is in-process on a
  small repository.
- Queue cases join `CheckVisibilityTests` and the base re-run class on their adopters, with limits of 1 to 5 seconds;
  no class is added and none is marked `run_serially`. Supervisor pins are assertions in existing tests.
- Each story records its modules' unit-seconds at its base and its head (`--workers 4`, nothing of its own beside it),
  in its hand-off, as epic 1's decision 14 measures. Targets: lane 1 adds at most 115 unit-seconds, lane 2 at most 100,
  lane 3 at most 45. These were 90, 90 and 40 before round 1 of the plan review; the rows it added are about 25
  unit-seconds for lane 1 (the leader-and-child kill row, about 8s with its grace; the diff fixture's two runs through
  `run-checks`, about 8s; the base re-run scope row, about 6s with its checkout), about 10 for lane 2 (the mirrored
  integration merge; the guards case running one guard again) and about 5 for lane 3 (the non-split hanging unit,
  in the same run as the split one). The 89% and 90% rows replace the 50% and 95% rows, the gate's leader-and-child
  case is the timed-out gate row itself, and the stopped run's failing unit replaces its passing one, so those add
  nothing. A story over its share makes its own cases cheaper before it hands off.
- If the integration run is over a limit, the story whose cases tipped it cuts them before the epic merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
2. The tracker edits above are made before `lead-setup`, and the delivery base is asked at setup.
3. The wave's candidate, carrying this epic and epic 3, is cut, applied here, and promoted on the same commit
   (program decision 4).
4. The release-apply change carries V26-4162 (decision 20); its evidence (finish line 14) is posted on the ticket.

## Risks

- **Caller proposals are wide.** A story that changes `handoff` or `gate` names every module that names them, which can
  be dozens; the over-match cap keeps a single common name from naming most of the suite. They are proposals: the lane
  runs them, and the lead's `--checks` decides. If they prove too wide in this epic's own lanes, the cap is lowered by a
  plan change, not by dropping callers.
- **Text matching misses some readers.** A module that reaches a definition only through a command it runs with a
  computed name, or through another file, isn't found; and Python is the only language read. The declared readers and
  the full suite at integration still catch it.
- **The grace delays every killed check by up to 5 seconds.** Only checks that ignore `SIGTERM` pay it. A check that
  needs longer to stop is still killed.
- **A stopped run-tests report is incomplete by design.** Its totals say what ran; no verdict reads it as complete.
- **The both-sides set can be empty when both sides only share a file.** A shared file whose tests neither side
  touched or names isn't in the intersection; the integration full suite runs after it.
- **`timeoutPerPath` doesn't fit a check that widens its own selection.** The ticket's case (one widely imported file
  making every suite related) needs a larger fixed limit; decision 6 says so before the run instead of losing it.
- **V26-4162 lands outside the integration base.** Its pins move in the same change on `main`, so `main` is never left
  with a binding its tests don't expect.
- **This epic's own lanes run on the installed generation.** `check --tests`, callers and the delivery key aren't
  available to the lanes building them until the wave's release is applied; lanes use `claim` and the declared
  proposal meanwhile.
