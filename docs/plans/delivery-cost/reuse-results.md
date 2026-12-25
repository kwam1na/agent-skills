---
title: Reuse a check result while it still holds - Plan
type: feat
date: 2026-12-25
topic: reuse-results
reviewSlug: delivery-cost-reuse-results
execution: code
status: approved
approved: 2026-12-25
---

# Reuse a check result while it still holds - Plan

## Goal

A slow check that passed isn't run again until a file it reads has changed, and a wrong reuse is caught before the
default branch:

- a check can list the files it needs, and then runs with no others present, so a pass proves the list was enough;
- the queue reuses that pass across a base move that touched none of them;
- a full-suite pass stands for any commit with the same tree.

This is epic 4 of the delivery-cost program (`docs/plans/delivery-cost/plan.md`) and answers epic V26-4424. It is the
plan V26-3812 asks for, with a different method: the operator chose it on 2026-12-25, over having each check report what
it read.

## How it works today

Read from main at `56a37460`.

- **The queue can already reuse a pass across a base move, and never does.** `applies` reuses a lane's record and
  `carry_plan` carries a queue run when `path_reasons` finds the check's read set known. A set is known only when every
  `selection.readers` entry naming the check says `complete`. This repository's binding has no such entry, so every set
  is unknown. The nine delivery records on this machine hold no `check.carried`.
- **Nothing tests a `complete` entry.** It is a person's word. One that leaves a file out reuses a pass wrongly, in
  silence.
- **The binding file blocks everything.** `path_reasons` counts it as read by every check, whatever changed in it, though
  `applies` compares the check's definition digest and its environment and host facts separately.
- **The full suite.** `lead-suite` logs its commit, platform and interpreter but no tree. `suite_at` works the tree out
  from the commit for the close-out. No command answers for another commit, and `AGENTS.md` rests a release on a run at
  the tagged commit.

### What was measured

On 2026-12-25, on this 16-core machine, from its nine delivery records and the lanes' own check logs. Olorin's weren't
read. A throwaway audit hook recorded which files each Python process opened, for each test module those records show run
again.

| Where checks were run again | Time | Avoidable | Share |
| --- | --- | --- | --- |
| The queue, after its base moved | about 65 min | 16 min, or 30 with one test changed | 25%, or 46% |
| Lanes, between review rounds | about 3.2 h | 6 min | 3% |

- **One module is nearly all of it.** Two runs of `tests.test_run_delivery` are 27 of the 30 minutes. In V26-4289 the base
  had moved by one file the module doesn't read. In V26-4287 it had moved by one delivery file. One of the module's 600
  tests asks Git for every file in `.agents/deliveries/` to find the one it needs, so that run was avoidable only if the
  test names its file.
- **What the table leaves out.** About 7 minutes of queue time whose checks no longer exist. It counts the hosted checks as
  unavoidable from a broad guess at their files.
- **The queue's largest case can't be saved.** V26-4416 ran 48 checks again, 1,959 s, after a move that changed
  `scripts/run-tests.py`, which every module runs through.
- **Watching reads misses some.** At `e80033dc`, with every file the hook hadn't seen removed, 575 of that module's 576
  tests passed. The other needed two files that a Node program reads, and the run named them. Neither the hook nor that run
  showed the test above, because Git still held the removed files.
- **A sealed run finds them.** At `56a37460`, in a new repository holding 581 of 1,982 files, 599 of the module's 600
  tests passed, and the one that failed was that test. A second repository, in a folder outside every checkout, held 583
  files: those, that test's delivery file and one more test module. There all of `tests.test_run_delivery` (600 tests),
  `tests.test_run_delivery_tracker` (217) and `tests.test_run_delivery_pr_review` (66) passed. The counts equal the full
  suite's. Making the repository took under a second, and `prepare` 4 to 6 seconds.
- **The hosted checks' declared readers are short.** With every other tracked file removed, `hosted.build` and
  `hosted.node-test` passed, and `hosted.typecheck`, `hosted.test` and `hosted.conformance-node` failed. They read
  `tests/delivery_views_page/program-fixtures.mjs`, `scripts/cut-release.py` and at least one more file no entry names. So
  a change to one of those doesn't propose the checks that read it.

## Scope

- The stories below, with the binding, record and row fields they need.
- The hosted checks' missing readers.

## Decisions recorded here

1. **A check lists its files in the catalogue.** An optional `files` member holds patterns in the binding's own form.
   A listed check may not also have `prerequisites`, a `diff` scope, `{treeSha}` or `{scopeFile}`, and no check may name
   it as a prerequisite. Validation refuses each. A list that matches nothing at the commit stops the run. One pattern
   that matches nothing doesn't: it may name a file a candidate is about to add.
2. **A listed check runs sealed.** The runner makes a new Git repository with one commit that holds the listed files as the
   checked commit has them, modes and links included. It runs the binding's `prepare` steps there, then the check.
   - The rest isn't in the repository, and Git can't show it, because the repository shares no objects with the real one.
     Deleting files from a normal checkout would leave them readable through `git show`.
   - Each listed check gets a repository of its own, prepared separately. A shared one would let one check's list hide a gap
     in another's. Ordinary checks in the same run use the whole checkout, as today.
   - The repository sits in a new folder under the system's temporary folder, and the run is refused when any folder above it
     is a checkout. `workRoot` is inside this repository's main checkout, where a tool that searches its parent folders
     would find the unlisted files. The folder is removed when the check ends. It records its
     owner's pid and when that process started, as `lead-suite`'s does, and a later run clears only a folder whose owner is
     gone, because every lane and queue on the machine shares the place.
   - `prepare` runs sealed too, so its inputs have to be listed like any others.
   - A gitlink a pattern matches stops the run. A check that changes a tracked file in its repository stops it as one does
     in an ordinary checkout.
3. **The list is part of the check's definition, and every row keeps the definition it ran under.** `check_definition`
   digests the list when it is present, so a check without one digests as it does today. A queue row has no definition now,
   and `carry` compares the current one with itself. So a sealed row stores its run's digest, and `carry` compares that. A
   sealed row without one is never carried.
4. **A sealed pass has a known read set: the list it ran with.** The record says `sealed`. `path_reasons` then asks one
   thing of the paths that differ: does any match the list? An added, changed or removed path that matches runs the check
   again, and a rename counts as both. Neither `selection.unread` nor a lead's grant excuses a path that matches.
   - The binding file is an ordinary path here, because decision 3 and the fact comparison cover what it changes for this
     check. For every other check it counts as read, as today.
   - `selection.readers` keeps its meaning. A `complete` entry neither widens nor narrows a sealed set.
   - A pass from a whole checkout never uses the list as its read set, in any delivery, and is never read as sealed, nor the
     other way round: `applies` compares the two.
5. **A list that falls short fails the check, and says so.** The check fails as any other does, with no quiet second run in
   a whole checkout. Its message says that it ran with only its listed files. It names each path in the output that the
   commit holds and the list doesn't, and each file the candidate adds or changes outside the list that the check's
   readers name. The queue reads the binding from the base, so the lead extends the list there, with the file's exact path
   when the file is new, and the lane hands off again. Other candidates' runs still pass meanwhile (decision 1).
6. **Sealed runs are for deliveries with an integration step.** There, every listed check has a run in a whole checkout
   before the default branch (decision 7). A record with no integration step runs a listed check whole, as if it had no
   list, and neither carries nor reuses its pass by the list. The runner reads this from the record. `run-checks`, which has
   none, takes `--sealed`, and run-delivery's `check` passes it for a lane of a delivery that has the step.
7. **The safety net is a whole run at the integration head.** A check can pass sealed for the wrong reason: one that
   polices every file in a folder sees only the listed ones. So `lead-integrate requested` is refused until each check with
   a sealed pass anywhere in the delivery has a pass in a whole checkout at the integration tree. A sealed pass counts
   whether it ran, was reused, was carried or came from a stopped run, and whether or not the check still has a list.
   - A full suite at that tree covers a check when its log meets decision 10's command clause, its result is `passed`,
     `over-budget` or `flaky`, none of its excused failures is in that check, and the check's entry says
     `inFullHealth: true`. That optional member sits beside `files`, and leaving it out means no. An excused
     failure that can't be placed counts as in every listed check.
   - For each check, the latest finished whole run at the tree decides, whether it was a `check` or a suite that covers it.
     A `check` of only some of its tests never counts.
   - A check the integration head's catalogue no longer holds is owed nothing, and the answer names it.
   - This repository runs a full suite for each epic, so the net costs it nothing more.
   - Otherwise `check <delivery> <ids>` runs them. At the integration step it always runs whole, and its proposal lists
     them.
   - A failure there holds the change request like any failed run. The fix is the code or the list.
8. **Lanes keep today's rule.** A lane is asked again for each proposed check with no pass at its tree. Extending reuse to
   lanes would have saved 6 minutes in 3.2 hours, since most of those checks read what the lane had just changed.
9. **Only slow checks get a list here.** A list is worth keeping current when the check usually takes over 100 seconds.
   `tests.test_run_delivery` gets one. Each other check over that time is tried, and either gets one or is recorded with
   why not.
   - A list names whole folders where the check reads most of a folder. For `tests.test_run_delivery` that is 11 folders
     and 44 files, 582 of 1,982 tracked files.
   - The first sealed run of each must report the same test ids, and the same skips, as a whole run at that commit.
10. **A full-suite pass is found by tree.** `lead-suite` records the commit's tree. `lead-suite --covers COMMIT` looks in the
    suite logs of every delivery checkout and archive of this repository on this machine and names the run that covers the
    commit, or exits 1 and says why none does. A run covers a commit when:
    - its recorded tree is the commit's, compared by id. A run recorded without one covers nothing;
    - its command was the binding's `fullHealth`, with nothing added but `--workers`, `--budget` or `--timings`;
    - its platform's system and its interpreter's `major.minor` are the ones the command is given or, by default, this
      machine's;
    - its result is `passed`, or `over-budget`, which it says and by how much. A `flaky` run is named with its flakes and
      isn't called covering, because the release rule judges a flake against the previous version tag;
    - it is the latest finished run that meets the first three clauses, whichever delivery logged it. When the latest one
      failed or was flaky, the command exits 1 and names the run, its delivery and its log, even if an earlier run passed.
      When it passed after an earlier failure, the answer names that failure too.
11. **The release rule says so.** `AGENTS.md` lets a release rest on a run `--covers` names, on macOS with Python 3.11, and
    the tag's annotation cites its commit, tree and date. The operator approves the wording before that story merges.

## Out of scope

- Reporting or tracing what a check reads.
- Which checks are proposed or selected, beyond the hosted checks' missing readers.
- Lists for the hosted checks. They build on each other, which decision 1 rules out, and the queue hardly repeats them.
- Reusing a pass from another machine. The host facts keep it out, as today.
- Reusing a failed run, or part of a check.
- Proving a `complete` readers entry. An adopter that uses one keeps today's behaviour.

## Docs response

Required. The orchestration guide documents `files`, the sealed run, what it can't show and the whole run before the
default branch. `references/config.md` and the run-delivery page document `--sealed`, the refused change request and
`--covers`. `docs/own-deliveries.md` says how this repository keeps its lists. `AGENTS.md` carries the release rule. Each
story carries its own part.

## Finish line

1. In this repository's own delivery, a listed check's pass is carried over a base move that touched none of its files, and one
   whose files a move touched runs again. The journal shows both. The lead shows it once V26-4455 is on the base, with V26-4456 in the
   queue, and makes both moves on the integration base if none comes by itself.
2. A listed check that needs a file its list leaves out fails, whether the file is opened by the test, by a child process in
   any language, or asked of Git, and the failure says it ran with only its listed files.
3. A planted check that polices a folder its list omits passes sealed, fails in the whole run at the integration head, and
   holds the change request into the default branch.
4. Each listed check here reports the same tests and skips sealed as whole.
5. On the lists as shipped, the paths that moved in V26-4287 and V26-4289 match nothing in `tests.test_run_delivery`'s list,
   and those that moved in V26-4416 do.
6. A change to each file the hosted readers were missing proposes the checks that read it, and each of those checks passes
   with every other tracked file removed.
7. `lead-suite --covers` names the run for a commit with the same tree, and refuses one with a differing byte, a run with no
   recorded tree, a narrowed run, one on another system or Python version, and a pass that a later failure at that tree followed.
8. A binding that lists no files validates, digests, reuses, carries, proposes and journals exactly as at `56a37460`, and an
   older record reads as before.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3812 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `tests/test_merge_queue.py` |
| 1 | 2 | V26-3610, V26-4454 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `AGENTS.md`, `tests/test_run_delivery.py` |
| 2 | 1 | V26-4455, V26-4456 | `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `tests/test_run_delivery.py`, `docs/own-deliveries.md`, `docs/solutions/` |

`provenance.lock.json` is refreshed by whichever lane changes a listed file.

## Stories

### V26-3812. Run a check with only the files it lists, and reuse its pass until one changes

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md` and
`tests/test_merge_queue.py`.

Decisions 1 to 6.

Done when:

- a fixture check that opens an unlisted file, one whose child process does, one that asks `git show` for it and one that
  lists its folder each find it absent, and pass once it is listed;
- a child process that searches its parent folders for an unlisted file the main checkout holds finds nothing, with
  `workRoot` inside that checkout, and a run whose folder sits under a checkout is refused;
- `prepare` with an unlisted input fails, and a failed check's message names an unlisted path from its output and a file the
  candidate added;
- a pattern that matches nothing yet leaves the check passing, and the candidate that adds the file passes with it;
- an added, a changed, a removed and a renamed path each run the check again when they match the list, and don't when they
  don't;
- a changed path that matches the list runs the check again though it also matches `selection.unread`, on a carry and on a
  lane's record, and though a lead's grant covers the check;
- a run clears a sealed folder whose owner is dead, and leaves one whose owner is still running, whose check then passes;
- a queue run carries, and a lane's `--sealed` record is reused, over a base move outside the list;
- on both paths, a queue carry and a lane's record: a base move that changes only another check's binding entry stops
  nothing, unless the list holds the binding file, and one that changes only this check's command, timeout or list, or
  `prepare`, runs it again;
- a reused, a carried and a stopped run's pass each keep `sealed` and the definition digest, and a sealed row without a
  digest isn't carried;
- a sealed record doesn't stand for a whole run, nor a whole one for a sealed run, and a whole pass isn't carried by its
  check's list;
- the base re-run of a failed listed check is sealed too, and a base that fails the same way reads as broken;
- a record with no integration step runs the check whole, and neither carries nor reuses that pass over a base move outside
  the list;
- each refusal in decisions 1 and 2 is covered, and every existing reuse and carry test passes unchanged.

Scenarios:

- two listed checks and an ordinary one in one run: each listed check finds the file only the other lists absent, and the
  ordinary one sees the whole checkout;
- an executable file and a symlink in a list arrive as the commit has them.

### V26-3610. Let a release rest on a full-suite pass at an identical tree

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `AGENTS.md` and `tests/test_run_delivery.py`.

Decisions 10 and 11. Its merge waits for the operator's word on the `AGENTS.md` wording.

Done when:

- each clause of decision 10 has a run that covers and one that doesn't, one of them read from a log a real `lead-suite`
  wrote;
- a pass and then a failure at one tree is refused, across two deliveries' logs, and a failure and then a pass covers and
  names the failure;
- a run logged by another delivery's checkout, and one kept only in an archive, are found, and the answer names the
  delivery;
- a corpus pin holds the release rule's sentence.

### V26-4454. Ask for a whole run of each listed check before the default branch

Lane 2, tier 1, after V26-3610 and V26-3812. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md` and `tests/test_run_delivery.py`.

Decision 7, and decision 6's flag for a lane.

Done when:

- a lane's `check` runs a listed check sealed in a delivery with an integration step and whole in one without;
- `lead-integrate requested` names each listed check still owed a whole run and is refused, then goes through after a
  `check` of them, or after a full suite at that tree that covers them;
- it stays refused after a narrowed suite that passed, a suite for a check not marked `inFullHealth`, and a suite whose
  excused flake is in the check;
- a suite that passed and then a whole `check` that failed at the same tree leaves it refused and names the failure, a
  failure and then a pass lets it through, and a passing `check --tests` leaves it refused;
- it is refused when the only pass was reused from a lane's sealed record, when it was carried, and when the check's list
  has since been removed;
- finish line 3's planted check holds it;
- a head moved by one more commit asks again, and one with the same tree doesn't;
- a delivery whose binding lists nothing is asked for nothing new.

### V26-4455. List the files of this repository's slowest check

Lane 1, tier 2, after V26-4454. Test-first. Files: `.agents/orchestration.json`, `tests/test_own_deliveries.py`,
`tests/test_run_delivery.py` and `docs/own-deliveries.md`.

Decision 9, for `tests.test_run_delivery`.

Done when:

- the module has its list, marked `inFullHealth`, and finish lines 4 and 5 hold for it;
- the plan-format test reads the one delivery file it needs, and asserts what it did before;
- `docs/own-deliveries.md` says how to extend a list, and what a failure for a missing file looks like;
- `tests.test_own_deliveries` prints a listed pattern that matches no tracked file and doesn't fail for it.

### V26-4456. List the other slow checks, and name the hosted checks' missing readers

Lane 1, tier 2, after V26-4455. Test-first. Files: `.agents/orchestration.json`, `tests/test_own_deliveries.py`,
`docs/own-deliveries.md` and `docs/solutions/`.

Decision 9, for the rest, and the hosted readers.

Done when:

- each check that usually takes over 100 seconds has a list, or a reason in `docs/own-deliveries.md`, and finish line 4
  holds for each list;
- each check marked `inFullHealth`, V26-4455's included, is shown to run in a full suite's log;
- finish line 6 holds.

## Shared resources

- **With epic 5, in the same wave.** Both edit `run-checks` in `merge_queue.py` (V26-4300) and `run_delivery.py` (V26-4415
  and V26-4446). Whichever integrates second takes the first's lines.
- **The hosted checks** hold the browser and their ports under the check lease, one lane at a time.
- **V26-4455 needs the release holding V26-3812 and V26-4454** committed on the integration base before its lane branches, because this
  repository delivers with its installed generation, whose schema refuses a binding with `files`.

## Record shape and release

New optional `files` and `inFullHealth` on a catalogue check. New optional `sealed` on a run's record, a queue row, a
`stoppedRun` row and the queue's result, whether the pass ran, was reused or was carried, and the definition digest on a
queue row. No new journal kind. The wave
goes out as a candidate, applied here first. An installed generation older than it refuses a binding that uses `files`.

## Sensors

- V26-3812: `tests.test_merge_queue`, `tests.test_core_boundary` and the corpus tests that read skill prose.
- V26-3610 and V26-4454: `tests.test_run_delivery`.
- V26-4455 and V26-4456: `tests.test_own_deliveries`, each listed check sealed and whole, and for V26-4456 the hosted checks.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite.

## Approval handoffs

1. The operator approves this plan once its lenses align, and with it the changed epic 4 in the program plan.
2. The operator approves the release rule's wording in `AGENTS.md` before V26-3610 merges.
3. The operator approves publishing the wave's candidate, which V26-4455 needs.

## Risks

- **A check that proves less sealed than whole.** A test that polices a folder passes on what is listed. Finish line 4 shows
  the same tests run, not that each saw the same files, so the whole run before the default branch isn't optional.
- **Lists go stale.** A new helper outside a list fails its check once, and the lead extends the list. Naming whole folders
  keeps that rare, and costs some reuse.
- **A path outside the repository** named outright is as visible as it is today, another checkout on the machine included.
- **The saving is modest.** At most 30 minutes over nine deliveries, nearly all from one module. This plan sets no target, and
  finish line 5 checks the cases it was drawn from.
