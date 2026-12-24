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
   patch target, and a quoted command passed to the tool's entry point. Docstrings, comments and other strings don't
   count.
   - A patch target is a string naming the definition, the name given to `patch.object`, or a keyword of
     `patch.multiple`.
   - A command counts when it reaches the entry point directly, through a test helper or wrapper that runs the tool, or
     from a value that is then passed, such as a tuple of commands a loop runs.
   - A test file that doesn't parse is read by today's rule, and the proposal says so.
2. **Naming the changed file** counts through the module's own code or through a test helper it imports, followed to any
   depth inside the test folders. This keeps the three modules above.
3. **The new default is never wider than today's.** Its result is intersected with today's. A name over
   `CALLERS_AT_MOST` by today's count stays over it and is listed with that count, although its count as code is
   smaller. The replay fails if a step proposes a check today's rule doesn't. The eighteen helper-only modules are listed
   as a finding in the replay, not proposed. Adding them is a separate decision.
4. **The rule is tightened in steps, and each step must lose no reader.** The steps, in order: (a) code references only;
   (b) commands only where they reach the entry point; (c) direct callers no longer count, by name or by command. The
   last step that loses nothing is adopted, and later steps aren't.
   - If (a) or (b) loses a reader that can't be declared, the rule is first corrected to recognise that reference and
     replayed again. If it still loses one, the lead takes the loss, and the unmet part of finish line 1, to the operator.
   - Step (c) goes past the one exception to today's behaviour that the program plan allows. It is adopted only if the
     operator approves it on the replay's evidence, and the program plan's exception is amended first.
5. **A lost reader** is a check today's rule proposes and the new one doesn't, that failed in the queue or in full
   health for a replayed story, or goes red on a planted fault. It is either declared as a reader, by name, or its step
   isn't adopted. Declaring readers to buy a step is limited to modules that read a file's text; a module that runs the
   changed code is never patched over with an entry.
6. **The replay.** At least ten merged stories, with V26-4245 and the two known misses among them.
   - It counts only failures reached through the caller rule, not through a changed test module or a declared reader,
     and states how many it holds. This machine's archives hold 23 `check.failed` entries, over 21 stories, and several
     name no check, so the number may be very small. The other machine's archives are read too.
   - Planted faults carry the proof instead. At least two are planted for each kind of reference in decision 1, and two
     for a change reached only through a direct caller, all in changed functions of replayed stories. Every module
     today's rule proposes is run against each.
   - A fault counts for a kind only when a module goes red that passes without the fault, that today's caller rule
     proposes, that the story doesn't change and no declared reader names, and whose only reference to the changed
     definitions is of that kind. The replay records that module and its reference. As a control, switching that kind off
     in the rule makes the replay report the module as lost. Where no replayed story has such a module, the replay says
     so, and a fixture whose module holds only that reference proves the kind.
   - For each step, the replay lists every module and reference the step drops, grouped by form. For each form that isn't
     a docstring or comment, at least two faults are planted in functions a dropped module reaches.
   - The faults are written down before the new rule's proposals for those stories are read. One that turns nothing red
     is replaced, and the replay lists it.
7. **The halving.** The program asks for the 61-check story's proposal to be at least halved. The replay reports the
   number each step reaches. If the last safe step misses it, the epic doesn't loosen decision 5 to reach it: the lead
   takes the measured number to the operator, who accepts it or changes the program's finish line.
8. **The proposal explains itself.** Each check keeps its reason, now with the kind of reference and the line. Names over
   the limit are listed with their counts, as are declared mappings that matched no catalogue check. `integration_side`
   reads the reason text, so the integration merge's proposal keeps its reasons too.
9. **A declared mapping** is an optional list, `selection.callers`. Each entry has `sources` and `tests` (globs),
   `reference` (how a test refers to a source), `definition` (how a definition is found, one group for its name) and
   `check` (the check id). `{stem}` and `{path}` stand for the changed source in `reference`; `{testStem}` and
   `{testPath}` for the test in `check`.
   - A changed source that an entry matches is read by that entry alone. Any other Python source keeps the default.
   - A definition runs to the next match of `definition`, and counts as changed when its text differs. A change above the
     first match belongs to no definition, and the proposal says so.
   - Validation refuses a pattern that doesn't compile, has no group or more than one, or an unknown placeholder. A
     match is stopped after a fixed time, and the proposal then says that entry wasn't read.
   - A declared mapping matches text, so its prose can count. The docs say so.
10. **Reader pins read by content.** The nine places find an entry by its paths or checks before any entry is added.
11. **The core boundary reader covers every repository file the test reads by path:** what `core_outputs` lists, the
    test's two named lists, its inline list of six `tests/scenarios/core/*.json` files,
    `skills/run-delivery/references/config.md`, and the catalog, profile and lock files `core_outputs` reads. A coverage
    test collects the path literals from the parsed source of `tests/test_core_boundary.py` and adds `core_outputs`, so a
    new path without an entry fails it. A lock refresh therefore proposes this one module, which is accepted.
12. **The tool-commit reader** covers the two files its assertions read by path, `run_delivery.py` and
    `skills/run-delivery/references/config.md`. The release it builds from the whole tree is a fixture, not a read.

## Out of scope

- Proposing the eighteen helper-only modules, or choosing single tests inside a module.
- What the queue's `select` runs, and carrying results over a base move (epic 4).
- A default rule for any language but Python.

## Docs response

Required. V26-4418 changes `docs/own-deliveries.md`: the readers, and "the six corpus tests". V26-4416 changes its text
on proposals, `skills/run-delivery/references/config.md`, and the solution note on selecting by what reads a change. MAP-1
documents `selection.callers` in the orchestration guide and the schema. The release notes name every step adopted: that
prose no longer brings a test, which commands count, and step (c) if the operator approved it.

## Finish line

1. A module that mentions a changed name only in a docstring, comment or unrelated string isn't proposed, and one that
   imports, names, patches or runs it is, or the operator has decided on what decision 4 couldn't meet.
2. The replay is committed: its stories, how many recorded failures it holds, its planted faults, and each step's
   proposals and losses. The adopted rule loses no reader, or each lost one is declared under decision 5.
3. The 61-check story's proposal is 30 checks or fewer, or the operator has decided on the measured number.
4. A fixture binding whose sources aren't Python proposes its readers through `selection.callers`.
5. A binding that declares nothing gets the adopted default, never a check today's rule wouldn't propose.
6. A change to any file decisions 11 and 12 list proposes the test that reads it.
7. No test reads the readers list by position.
8. The proposal shows each check's reason and each over-matched name with its count.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4416 | `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `docs/plans/delivery-cost/replay/`, `docs/solutions/`, `provenance.lock.json`; for a declared lost reader, after V26-4418 lands: `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `docs/own-deliveries.md` |
| 1 | 2 | V26-4418 | `.agents/orchestration.json`, `tests/test_own_deliveries.py`, `docs/own-deliveries.md` |
| 2 | 1 | MAP-1 | `skills/run-delivery/scripts/run_delivery.py`, `tests/test_run_delivery.py`, `provenance.lock.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py` |

## Stories

### V26-4416. Count a test as a reader only through code, proved by a replay

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery.py`, `docs/plans/delivery-cost/replay/`,
`docs/solutions/` and `provenance.lock.json`.

The mapping half of this ticket moves to MAP-1. The replay is built first and run against today's rule. Any reader
decision 5 declares is added by this story once V26-4418 has landed, when the lead moves the binding, its test and
`docs/own-deliveries.md` to lane 1.

Done when:

- finish lines 1, 2, 3, 5 and 8 hold;
- a module that names the file through one helper, or through a helper's helper, keeps its proposal (decision 2);
- a name 26 modules hold as text and 20 as code proposes none and is listed; a module that reaches the tool only through a
  helper, with no mention of its own, isn't proposed; and the replay fails on any check today's rule doesn't propose;
- each existing negative caller fixture whose mention is only a comment holds a real code reference instead, so only the
  rule it tests keeps it out: `test_dunder` reads `app.__init__`, a real attribute reference that names no changed
  definition but the dunder, and `test_name_only` uses `lead_assign` without naming the file. Removing the dunder
  filter, or the need to name the file, turns a test red. Separate fixtures cover comment-only mentions;
- the integration merge's proposal shows its reasons in the new form;
- a test file that doesn't parse is read by today's rule, and the proposal says so;
- proposing for the largest replayed story takes no longer than twice what it takes today.

Scenarios:

- a docstring-only mention, a fixture string holding a command, and `git run`-style argument lists for other tools;
- `mock.patch` by string, `patch.object` with a name, `from module import name`, an alias, and a name on an object that
  isn't the tool;
- `patch.multiple` with the name as a keyword, a command passed to a wrapper such as `fx.flow`, and a tuple of commands a
  loop passes on: each module is proposed;
- a removed definition that a test still names.

### V26-4418. Declare the tests that police text and git use as readers

Lane 2, tier 1, not blocked. Test-first. Files: `.agents/orchestration.json`, `tests/test_own_deliveries.py` and
`docs/own-deliveries.md`.

Its scope gains the reader for `tests.test_run_delivery_tool_commits`. The pins change first (decision 10), then the
entries are added.

Done when:

- finish lines 6 and 7 hold;
- moving any entry to another place in the list breaks no test, and removing one still does;
- a file added to the core boundary test's lists, or named in a new inline path, fails the coverage test until the entry
  covers it, and the six scenario files are among those it collects;
- a change to `run_delivery.py` alone, and one to `references/config.md` alone, each propose the tool-commit test, and an
  unrelated path proposes neither test;
- the hosted recipe still refuses every mode it refuses today;
- `docs/own-deliveries.md` names both tests and what brings them.

### MAP-1. Let a binding declare how a change maps to the tests that read it

Lane 1, tier 2, after V26-4416. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_run_delivery.py`, `tests/test_merge_queue.py` and `provenance.lock.json`.

Done when:

- finish line 4 holds;
- each refusal in decision 9 is covered, and a pattern that never finishes is stopped and reported;
- with a mapping declared, a changed Python source it doesn't match still brings its default readers, and one it matches
  is read by that entry alone;
- in the non-Python fixture, a test that names only an unchanged definition isn't proposed, nor is one that names a
  changed definition without referring to the source;
- a change on the last line before the next `definition` match counts for the earlier definition only;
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
that declares nothing sees only the adopted steps, each named in the release notes, and never a test today's rule
wouldn't propose.

## Sensors

- V26-4416: `tests.test_run_delivery`, and the replay's own command.
- V26-4418: `tests.test_own_deliveries` and `tests.test_core_boundary`.
- MAP-1: `tests.test_merge_queue`, `tests.test_run_delivery`, `tests.test_core_boundary` and the corpus tests that read
  skill prose.
- Every story: `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- The integration candidate: the full suite against its budget, on Olorin.

## Approval handoffs

1. The operator approves this plan once its lenses align.
2. The operator decides the halving if the last safe step misses it (decision 7), any reader that step (a) or (b) can't
   keep, and whether step (c) is adopted (decision 4).

## Risks

- **Few recorded failures.** The replay's proof then rests on planted faults, which show only the kinds planted.
- **The gain may be modest.** The prototype puts code references alone at about a fifth fewer caller matches. Epic 4 and
  epic 6 carry the larger savings.
