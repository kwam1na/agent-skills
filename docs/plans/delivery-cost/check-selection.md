---
title: Propose the checks that read a change - Plan
type: feat
date: 2026-12-24
topic: check-selection
reviewSlug: delivery-cost-check-selection
execution: code
status: draft
---

# Propose the checks that read a change - Plan

## Goal

A story's proposed checks are the ones that read what it changed, through code, and none that would have caught a defect
is dropped:

- a test module counts as a reader through an import, a name, a patch target or a command it runs, never through prose;
- a binding can say how its own sources map to its tests, so the rule works outside this repository's layout;
- tests that police text or git use are declared readers of what they police.

This is epic 3 of the delivery-cost program (`docs/plans/delivery-cost/plan.md`) and answers epic V26-4422.

## How it works today

Read from main at `145d96fb`.

- **The proposal.** `proposed_checks` in `run_delivery.py` joins the changed test modules, what `caller_modules` finds,
  and the checks the lane named. The queue's `select` never adds callers. Acceptance and `check --proposed` read it.
- **What counts as a change.** `changed_names` gives the definitions whose source differs, each definition in the same
  file that names one of those (a direct caller), and the sub-commands a changed parser line or handler belongs to.
- **What counts as a reader.** A module under `tests/test_*.py` that holds the changed file's stem as a word anywhere,
  and a changed name as a word or a changed command in quotes, anywhere. Above `CALLERS_AT_MOST` (25) modules, a name
  proposes none and is listed with its count.
- **Declared readers** are in `.agents/orchestration.json` under `selection.readers`. `tests/test_own_deliveries.py`
  reads that list by position in nine places.
- **Two known misses.** `tests.test_core_boundary` polices the core skills' text and a list of core modules, and no
  entry names it (V26-4418). `tests.test_run_delivery_tool_commits` reads `run_delivery.py` and
  `references/config.md`, and no entry names it.

**What a prototype measured.** It ran approximate rules over the last 30 merged stories that changed `run_delivery.py`,
against today's test modules. The counts are caller matches only and estimate, not prove, what the real rule will do.

| Rule | Modules, 30 stories | V26-4245, the 61-check story |
| --- | --- | --- |
| Today | 700 | 44 |
| Code references only | 555 | 30 |
| Code references, without direct callers' names | 456 | 26 |
| Changed definitions' own names, no commands | not taken | 4 |

- Prose is about a fifth of the excess, not most of it. Commands and direct callers bring in the rest.
- V26-4245's other 21 checks aren't caller matches. To halve 61, its callers must come down to 9 or fewer, so dropping
  prose alone won't do it.
- Five modules name `run_delivery` only in prose, and three of those reach it through a shared test helper. Judging the
  file's name by the module's own code alone would lose them.
- Eighteen modules reach the tool only through a helper, and today's rule never proposes them.

## Scope

- The caller rule and what the proposal prints, the replay that proves it, a binding's declared mapping, the two missing
  readers, and the pins that read the list by position.

## Decisions recorded here

1. **What counts as code:** an import of the changed module, an attribute or name reference to a changed definition, a
   patch target string naming it, and a quoted command passed to the tool's entry point. Docstrings, comments and other
   strings don't count. A test file that doesn't parse is read by today's rule, and the proposal says so.
2. **Naming the changed file** counts through the module's own code or through a test helper it imports, followed to any
   depth inside the test folders. This keeps the three modules above.
3. **The new default is never wider than today's.** The eighteen helper-only modules are listed as a finding in the
   replay, not proposed. Adding them is a separate decision.
4. **The rule is tightened in steps, and each step must lose no reader.** The steps, in order: (a) code references only;
   (b) commands only where they are passed to the entry point; (c) direct callers no longer count, by name or by
   command. The replay judges each step. The last step that loses nothing is adopted, and later steps aren't.
5. **A lost reader** is a check today's rule proposes and the new one doesn't, that failed in the queue or in full
   health for a replayed story, or goes red on a planted fault. It is either declared as a reader, by name, or its step
   isn't adopted. Declaring readers to buy a step is limited to modules that read a file's text; a module that runs the
   changed code is never patched over with an entry.
6. **The replay.** At least ten merged stories, with V26-4245 and the two known misses among them.
   - It counts only failures reached through the caller rule, not through a changed test module or a declared reader,
     and states how many it holds. This machine's archives hold 23 `check.failed` entries, over 21 stories, and several
     name no check, so the number may be very small. The other machine's archives are read too.
   - Planted faults carry the proof instead. For each kind of reference in decision 1, and for a change reached only
     through a direct caller, at least two faults are planted in changed functions of replayed stories. Every module
     today's rule proposes is run against each.
   - Each fault must turn at least one module red, or it is replaced. The faults are written down before the new
     rule's proposals for those stories are read.
7. **The halving.** The program asks for the 61-check story's proposal to be at least halved. The replay reports the
   number each step reaches. If the last safe step misses it, the epic doesn't loosen decision 5 to reach it: the lead
   takes the measured number to the operator, who accepts it or changes the program's finish line.
8. **The proposal explains itself.** Each check keeps its reason, now with the kind of reference and the line. Names over
   the limit are listed with their counts, as are declared mappings that matched no catalogue check.
9. **A declared mapping** is an optional list, `selection.callers`. Each entry has `sources` and `tests` (globs),
   `reference` (how a test refers to a source), `definition` (how a definition is found, one group for its name) and
   `check` (the check id). `{stem}` and `{path}` stand for the changed source in `reference`; `{testStem}` and
   `{testPath}` for the test in `check`.
   - A changed source that an entry matches is read by that entry alone. Any other Python source keeps the default.
   - A definition runs to the next match of `definition`, and counts as changed when its text differs.
   - Validation refuses a pattern that doesn't compile, has no group or more than one, or an unknown placeholder. A
     match is stopped after a fixed time, and the proposal then says that entry wasn't read.
   - A declared mapping matches text, so its prose can count. The docs say so.
10. **Reader pins read by content.** The nine places find an entry by its paths or checks before any entry is added.
11. **The core boundary reader covers what the test reads now:** the files `core_outputs` lists and the test's two named
    lists. A test derives them from `tests/test_core_boundary.py`, so a file added there without the entry fails.

## Out of scope

- Proposing the eighteen helper-only modules, or choosing single tests inside a module.
- What the queue's `select` runs, and carrying results over a base move (epic 4).
- A default rule for any language but Python.

## Docs response

Required. V26-4418 changes `docs/own-deliveries.md`: the readers, and "the six corpus tests". V26-4416 changes its text
on proposals, `skills/run-delivery/references/config.md`, and the solution note on selecting by what reads a change. MAP-1
documents `selection.callers` in the orchestration guide and the schema. The release notes say the default rule stops
proposing a test that only mentions a change in prose.

## Finish line

1. A module that mentions a changed name only in a docstring, comment or unrelated string isn't proposed, and one that
   imports, names, patches or runs it is.
2. The replay is committed: its stories, how many recorded failures it holds, its planted faults, and each step's
   proposals and losses. The adopted rule loses no reader, or each lost one is declared under decision 5.
3. The 61-check story's proposal is 30 checks or fewer, or the operator has decided on the measured number.
4. A fixture binding whose sources aren't Python proposes its readers through `selection.callers`.
5. A binding that declares nothing gets the adopted default, never a check today's rule wouldn't propose.
6. A change to any file the core boundary test or the tool-commit test reads proposes that test.
7. No test reads the readers list by position.
8. The proposal shows each check's reason and each over-matched name with its count.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4416 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `docs/plans/delivery-cost/replay/`, `docs/solutions/`, `provenance.lock.json` |
| 1 | 2 | V26-4418 | `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `docs/own-deliveries.md` |
| 2 | 1 | MAP-1 | `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py` |

## Stories

### V26-4416. Count a test as a reader only through code, proved by a replay

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `docs/plans/delivery-cost/replay/`,
`docs/solutions/` and `provenance.lock.json`.

The mapping half of this ticket moves to MAP-1. The replay is built first and run against today's rule.

Done when:

- finish lines 1, 2, 3, 5 and 8 hold;
- a module reached through a shared test helper keeps its proposal (decision 2);
- a test file that doesn't parse is read by today's rule, and the proposal says so;
- proposing for the largest replayed story takes no longer than twice what it takes today.

Scenarios:

- a docstring-only mention, a fixture string holding a command, and `git run`-style argument lists for other tools;
- `mock.patch` by string, `patch.object` with a name, `from module import name`, an alias, and a name on an object that
  isn't the tool;
- a removed definition that a test still names.

### V26-4418. Declare the tests that police text and git use as readers

Lane 2, tier 1, not blocked. Test-first. Files: `.agents/orchestration.json`, `tests/test_own_deliveries.py` and
`docs/own-deliveries.md`.

Its scope gains the reader for `tests.test_run_delivery_tool_commits`. The pins change first (decision 10), then the
entries are added.

Done when:

- finish lines 6 and 7 hold;
- moving any entry to another place in the list breaks no test, and removing one still does;
- the hosted recipe still refuses each of its six collisions;
- `docs/own-deliveries.md` names both tests and what brings them.

### MAP-1. Let a binding declare how a change maps to the tests that read it

Lane 1, tier 2, after V26-4416. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_run_delivery.py`, `tests/test_merge_queue.py` and `provenance.lock.json`.

Done when:

- finish line 4 holds;
- each refusal in decision 9 is covered, and a pattern that never finishes is stopped and reported;
- a check id the catalogue doesn't hold is reported, not dropped silently;
- a binding without the key validates and proposes as before this story.

## Tracker changes before setup

- **File MAP-1** through the ticketing skill once this plan is approved, move V26-4416's mapping criteria to it, and put
  its key in place of `MAP-1` here.
- **Widen V26-4418** with the tool-commit test's reader.

## Shared resources

- `run_delivery.py` is edited by lane 1 here and by epic 1's V26-4303, in different functions. Epic 1 runs on the other
  machine, and whichever integrates second takes the first's lines and refreshes the lock.
- **Planted-fault runs** use detached checkouts and a machine claim. They don't run beside epic 1's timed runs, because
  this epic runs on the second machine.

## Record shape and release

`selection.callers` is a new optional binding key, so the wave goes out as a candidate, applied here first. An adopter
that declares nothing sees one change: prose no longer brings a test.

## Sensors

- V26-4416: `tests.test_run_delivery`, and the replay's own command.
- V26-4418: `tests.test_own_deliveries` and `tests.test_core_boundary`.
- MAP-1: `tests.test_merge_queue`, `tests.test_run_delivery`, `tests.test_core_boundary` and the corpus tests that read
  skill prose.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite against its budget, on Olorin.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator decides the halving if the last safe step misses it (decision 7).

## Risks

- **Few recorded failures.** The replay's proof then rests on planted faults, which show only the kinds planted.
- **The gain may be modest.** The prototype puts code references alone at about a fifth fewer caller matches. Epic 4 and
  epic 6 carry the larger savings.
