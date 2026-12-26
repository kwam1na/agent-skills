---
title: Make deliveries cheaper and steadier to run - Plan
type: feat
date: 2026-12-24
topic: delivery-cost
reviewSlug: delivery-cost
execution: code
status: approved
approved: 2026-12-25
---

# Make deliveries cheaper and steadier to run - Plan

## Goal

A delivery spends its machine time on checks its change needs, once each, and a red check means a defect:

- no test's verdict depends on how busy the machine is;
- an idle delivery costs close to nothing, and a working one doesn't repeat its own reads;
- a story's proposed checks are the ones that read its change, and leave out ones that only mention it;
- a passed check stands for as long as nothing it reads has changed;
- anyone can see which check is running, how far it has got and what it is waiting for;
- the full suite fits a budget with room to spare.

This is a program plan. It names the epics, what each holds and the order they run in. Each epic gets its own plan in
this folder, in the delivery format, before it is delivered.

## What it costs today

Read from main at `145d96fb` (v4.16.0 applied) and the tracker on 2026-12-24.

| Cost | Evidence |
| --- | --- |
| The full suite takes over an hour and keeps growing | 3,275s at `9ae930d5`, 3,712s at `6e702b03`, 4,073s at `91ba23ae`, the last at load 10 to 20. The wall budget went from 1,740s to 3,600s on 2026-12-21 and to 3,900s on 2026-12-22. |
| A lane's checks before hand-off can outlast its work | One story drew 61 proposed checks, 40 of them from names shared with `run_delivery.py`. Its run took over 90 minutes (V26-4416). |
| The proposal also misses real readers | The same 61 left out `tests.test_core_boundary`, and the story broke the base for every story after it (V26-4418). |
| Idle deliveries keep working | Hosted watchers used 35 to 52% of a core each (V26-4366). On 2026-12-24 one Athena delivery's watcher, on an older generation, had used 11,221 CPU minutes in just under 30 days, about 26% of a core. |
| Each queue run repeats its git work | About 160 git calls and 13s a run under test, a third of it loading the binding and guarding the work folder (V26-4281). |
| Load makes sound changes red | Fourteen load-sensitive items are still open once duplicates and overtaken tickets are set aside, plus the two product faults epic 1 names. |

## What the reading changed

The tickets were checked against the code. Several no longer say what is left to do:

- **Already fixed, still open.** V26-4282 (full health twice across a queue hand-over) is fixed by #716: `give_queue`
  waits for the run in flight. V26-4092 and V26-3705 carry comments closing them as obsolete with evidence. V26-4166
  and V26-3929 are fixed by #698: V26-4191 records 20 of 20 passes under load for each test at the fix, and the base
  failing. V26-4268 names the same test as V26-4166. V26-4257 passed 20 of 20 under load in #711, with no control
  recorded beside it.
- **Duplicates.** V26-4284 and V26-4391; V26-4275 and V26-4404, with V26-4266 as their measurement; V26-4277 and
  V26-4310; V26-4166 and V26-4268.
- **Reuse across a moved base is half built.** V26-3812 was filed before the queue learned to carry a passed check. It
  now does so when `selection.readers` marks a check's reads `complete`, or the move touches only `selection.unread`.
  This repository's binding declares neither, so every read set is unknown and nothing carries.
- **Claims already hold an expected end.** `machine.py` estimates it from each label's history. V26-4270 needs the
  views to show it. The built-in page and the markdown do. The line map and the hub don't.
- **The tracker cost is narrower than its ticket says.** V26-4258 says every command asks about every delivery. The code
  asks only when a command names no delivery and the open record and the branch don't settle it.
- **One load-flake is a product fault.** The hosted server prints that it is listening before it installs its SIGTERM
  handler (`hosted/delivery-viewer/src/node/main.ts`), so a signal in between kills it. That is V26-4391.

## Epics

| # | Epic | Scope | Depends on |
| --- | --- | --- | --- |
| 1 | [V26-4420](steady-tests.md): Make every test hold on a busy machine | Each open load-sensitive test waits on a condition it controls, not a fixed window, and closes on evidence taken under load. Two faults found behind them are fixed in the product: the hosted server's late signal handler (V26-4391, with V26-4284) and the full-health lock file that names the last run during a queue hand-over (V26-4303). Starts by recording the program's baseline and closing the overtaken tickets. Items: V26-4388, V26-4389, V26-4328, V26-4267, V26-4278, V26-4407, V26-4297, V26-4405, V26-4160, V26-4280, V26-4264, V26-4275 with V26-4404 and V26-4266, V26-4277 with V26-4310, V26-4283; to close: V26-4282, V26-4092, V26-3705, V26-4166, V26-4268, V26-3929, V26-4257. | none |
| 2 | [V26-4421](less-work.md): Make the tools do less work | A watcher whose record hasn't moved reads no record and stays under 2% of a core. A supervisor pass and a queue run each read a fact once. The pass still draws on every pass, because its needs list is the supervisor's heartbeat ([plan](less-work.md), decision 7). A command that names no delivery doesn't ask the tracker again about one already seen closed. Items: V26-4366, V26-4281, V26-4258, V26-4480. | none |
| 3 | [V26-4422](check-selection.md): Propose the checks that read a change | A test counts as a reader through code, not prose. A binding can declare how its sources map to its tests, so the rule works outside this repository's layout. Tests that police text or git use are declared readers of what they police. Items: V26-4416, V26-4418, and the missing reader for `tests.test_run_delivery_tool_commits`, not filed. | none |
| 4 | [V26-4424](reuse-results.md): Reuse a result while it still holds | A slow check can list the files it needs and runs with only those present, so the queue can carry its pass over a base move that missed them. This repository lists the slow checks where it pays. A full-suite pass stands for any commit with the same tree. Items: V26-3812, V26-3610, V26-4454, V26-4455, V26-4456. | 3 |
| 5 | [V26-4423](show-running.md): Show what is running and what it waits for | A lane's gates and checks show while they run, with progress, an estimate and the check in hand, and an advancing run isn't called quiet. The line map and hub show the machine: its load, its slots in use, what runs and what waits, and a story held up by it says so with its place in line. A stale page stops its clocks. A lead whose wakes reach nobody isn't counted as listening. The program page is true to a member on another machine. The plan chapter keeps the plan's decisions and the calls made on them. Items: V26-4300 with V26-4415, V26-4299, V26-4270 with V26-3685, V26-4414, V26-4446, V26-4457, V26-4458, V26-4459, V26-4460, V26-4447. | none |
| 6 | [V26-4302](suite-budget.md): Bring the full suite inside a budget with headroom | The suite's own time comes down until it passes its target on the reference machine, and growth is caught per change, not at a release. Carries V26-4302, an existing epic whose title and target still say 1,740s. | 1, 2 |

A row names its epic by key once that epic has a plan file, because a keyed row must link its plan. Until then it is a
Proposed line on the hub. The other two are filed too: epic 2 is V26-4421 and epic 6 is V26-4302.

## What each epic has to settle

### 1. Make every test hold on a busy machine

- **Baseline first.** One full suite on Olorin with nothing else running, with `--timings`, before any other story
  merges. Epics 2 and 6 measure against it. The three totals above were taken under different loads and can't stand
  in. The baseline records every test id it ran and skipped, beside the timings.
- **What closes a flake** is the rule the suite-budget plan used (`docs/plans/workflow-hardening/suite-budget.md`,
  decision 4). The test fails at least once in up to ten runs at the base under load, then passes ten in a row under
  the same load at the fix. Closing as obsolete needs ten passes at the base and a positive control failing beside
  them. An idle run closes nothing, and moving a unit to `serial` closes nothing.
- **The fix keeps its teeth.** Each changed test names the defect it guards, and a mutant with that defect still fails
  it. Widening a bound alone isn't a fix.
- **Two-machine convergence.** V26-4266 measures how long convergence takes before V26-4275 changes the 10s bound. If
  the product is slow, that is a finding, not a wider bound.
- **Mostly** `tests/`, with `hosted/delivery-viewer/src/node/main.ts` and `give_queue`. V26-4303 may already be
  narrower since #716, so its story confirms it at the base first.

### 2. Make the tools do less work

- **The watcher.** Its loop wakes four times a second, reloads its inputs and reads the whole state and journal to
  list the files it watches. Only then does it compare their times. The cost grows with the record. It should compare
  times first and read only on a change, with no slower notice of a new entry, a stop, a retry or a removed record.
- **The pass and the queue run.** V26-4281 holds the profile. Two reads must not be cached across a wait or a write:
  the base head, and the state the queue is about to change. The work-folder guard protects against deleting the wrong
  checkout, so it may run once per run but never not at all.
- **The tracker.** A closed answer can be kept. An open one can't, and a reopened delivery must be found again.
- **Mostly** `hosted.py`'s `watch`, `selected_files` and `load_inputs`; `one_pass`, `write_lane_changes`,
  `render_views` and `pick_delivery` in `run_delivery.py`; `load`, `guard_work_root` and `fetch` in `merge_queue.py`.

### 3. Propose the checks that read a change

- **What counts as code:** an import, an attribute or name reference, a patch target string, and a quoted command
  passed to the tool's entry point. Docstrings and comments don't count.
- **Precision must not cost recall.** The epic replays the proposals of at least ten merged stories, including the two
  known misses. Every check that failed in the queue or in full health for one of them is still proposed. Any lost
  reader is named and declared, or the rule isn't adopted. The replay counts only failures reached through the caller
  rule, not through a changed test module or a declared reader, and states how many it holds. For each kind of
  reference that counts as code (import, attribute or name, patch target, quoted command), at least one fault is
  planted in a changed function of a replayed story, and every module today's rule proposes for that story is run
  against it. A module that goes red and the new rule doesn't propose is a lost reader.
- **The default stays.** A binding that declares no mapping gets today's Python rule without its prose matches.
- **Reader pins.** Two tests read the readers list by position, so adding an entry breaks them. They read it by
  content before any entry is added.
- **Mostly** `caller_modules`, `changed_names` and `proposed_checks`, the binding schema, `.agents/orchestration.json`,
  `docs/own-deliveries.md` and `tests/test_own_deliveries.py`.

### 4. Reuse a result while it still holds

- **List, and run with nothing else.** A check that lists its files runs in a repository that holds no others, so it fails
  without a file it needs, whatever language reads it. The operator chose this on 2026-12-25 over having each check
  report its reads. A trial showed reports missing what a child process reads, and one module behind nearly all the
  avoidable time.
- **Unknown stays unknown.** A check with no list runs again as today. A folder in a list covers what is added to it, so an
  added file runs the check again.
- **The safety net.** A reused pass is checked again before code reaches the default branch, by a rerun in a
  whole checkout at the integration head or by full health there. The `focused` posture runs no full health after a merge, so it needs the
  first.
- **Two machines.** Reuse already compares host facts, so a pass on one machine doesn't stand on the other. This epic
  keeps that. Loosening it is a separate decision.
- **The release rule.** V26-3610 changes what a tag may rest on, so it edits `AGENTS.md` and needs the operator's word.
  A differing byte, or a run recorded without a tree, covers nothing.
- **Mostly** `applies`, `path_reasons`, `carry_plan` and `run-checks` in `merge_queue.py`, `lead_suite`, the binding
  schema and the run that holds only the listed files.

### 5. Show what is running and what it waits for

- **One record of a lane's run.** V26-4300 asks for a start and an end entry. V26-4415 asks for live progress. The plan
  settles one shape: entries for what must last, and a local progress file for the count and the check in hand, so a
  52-check run doesn't write 52 journal entries.
- **Quiet means not advancing.** An advancing run resets the lane's clock. A stuck one raises `laneQuiet` naming its
  check. A lane that ran nothing is judged as today.
- **One reading of the machine.** The line map and the hub use the function the built-in page uses. The panel names
  the machine it reads, because deliveries run on two and each has its own ledger. With nothing live and no override
  the panel isn't drawn. A ledger that can't be read says it is unavailable.
- **Load and its limits.** The panel shows slots in use against capacity, load against cores, and swap. A figure over
  its limit is drawn as held. The ledger holds no limits: the lead's wait does, and it measures swap from where that
  wait began. The view uses the limits that wait reports, and with none shows the figure alone and calls nothing over.
- **What leaves the machine.** A hosted page publishes no claim label or override reason beyond what its data rules
  allow now. It shows the figures, places in line and its own delivery's story keys, and calls any other claim
  "another run".
- **Mostly** `check`, `gate`, `check_runs` and `quiet_lane_needs`; `line-map.js`, `program.js` and `render_state.py`;
  the hosted projection and its schema.

#### The machine's design

Settled on 2026-12-17 as directions A and B of the "Machine load visibility" canvas, which V26-4270 links. The claim
timeline, C, was left out. The words below are the canvas's, with its example values.

**A. The machine panel**, on the line map and the hub:

- A label, "Machine · Olorin · shared by every delivery", over one sentence: "All 10 slots are taken, and 3 runs are
  waiting for room."
- A "Running now" sheet with "10/10 slots" at its right. Its grid has one column a slot, and each claim spans the
  slots it holds. A claim shows its label, its delivery and slots, then "for 12m · usually 18m", or "for 1h 22m · no
  expected end" in the wait colour. Load and swap follow: "Load 26 on 10 cores, over its limit of 20."
- A "Waiting, in the order they'll start" sheet with "10 slots wanted" at its right. Each row has a dotted ring, what
  waits and whose it is, its slots, and "waiting 26m".
- A closing sentence naming what frees the room next, or that nobody knows when. The last five overrides, which the
  canvas doesn't draw, follow in the panel's plain rows, as V26-3685 asks.

**B. The chip**, on a story's row, only while its next step waits on the machine or its own claim holds slots:

- "Waiting for the machine · 2nd in line", or "· with V26-3595" when it lands in another's batch: a pill with a dotted
  ring, its border and words in the wait colour.
- It opens to "Why it's waiting": the slots the step needs, what holds the room and for how long, and what is ahead of
  it. It is a real button, opened by keyboard, with its state announced.
- "Holding 7 of 10 slots · no expected end", on the working wash with no border, for a story whose claims are running.

**Tokens.** The line map's own, so dark mode follows:

| Part | Colour | Type |
| --- | --- | --- |
| Ground; sheet; claim block | `--paper`; `--lift` with `--shadow-sheet`; `--well` | |
| Headline | `--ink` | `--display` 36px, weight 350, line height 1.12 |
| Closing sentence | `--soft` | `--display` italic 20px, line height 1.4 |
| Labels and row notes | `--faint`; `--soft` inside a claim | `--text` 12px, weight 500; notes 13px |
| Row titles | `--ink` | `--text` 15px; a story's title 17px on 24px, weight 550 |
| Slots, times and keys | `--ink`; `--faint` for a measured time | `--mono` 12 to 13px |
| No expected end; a long wait; the waiting chip | `--wait` | as the text they sit in |
| A figure over its limit | `--held` | `--mono` 13px |
| Row rules; the waiting ring | `--hair`; `--edge` | |

Sheets have a 24px radius and 24px padding, the opened reason 16px and 16px, and claim blocks 10px and 12px. The grid's
gap is 4px, rows have 12px between columns, and sections sit 32px apart. The working wash is
`linear-gradient(100deg, #cfe0ff, #f8d9e7 55%, #d8f1e4)`, on the chip and on the claim holding the most slots.

The canvas leaves three things for epic 5's own plan: the wash in dark mode, how the grid reads at phone width and with
more slots than fit a row, and how long a wait is before it turns the wait colour.

### 6. Bring the full suite inside a budget with headroom

- **The work is throughput.** At four workers the run can't take less than the units' summed time divided by four. The
  last program split long units and the total didn't fall, so only removing work counts here.
- **Where it was:** at `c67985d5` the supervisor, run-delivery and merge-queue modules held 9,160 of 17,523
  unit-seconds, mostly in processes they start. Epic 2 cuts the product side of that. This epic cuts the rest, from the
  new measurement.
- **Growth is caught early.** The suite grew by about 800s in four days of honest tests. A story's hand-off shows what
  it adds to the unit-seconds, so the lead sees it before the release does.
- **No lost assertions.** Every test this epic changes, merges or removes keeps its assertions: under the same id, or
  under another that the change names. A merged or shared fixture also passes reversed and shuffled.
- **Mostly** `tests/`, `scripts/run-tests.py` and, for the hand-off line, `run_delivery.py`.

## Decisions

The operator accepted these on 2026-12-24, and on the same day set the budget in decision 1 above its target.

1. **The suite's target and budget.** 3,000s wall on Olorin, idle, with the unit and serial limits unchanged. That is
   about a quarter less than the last run. The baseline in epic 1 may show it is too loose or out of reach, so the
   operator confirms both numbers then. On success `wallSeconds` comes down from 3,900s to the target plus a headroom
   of at least 10% of it, 3,300s for a 3,000s target. The alternative is the old 1,740s, which the last program missed
   by a factor of two and which needs about 6,900 unit-seconds in all.
2. **Two machines.** In waves 1 and 2, one epic on each machine, so neither slows the other's checks. Timed suite runs
   and the budget stay on Olorin, the 10-core reference; the other machine has 16 cores. The second machine's times
   are kept as its own and never compared with the budget.
3. **Base for each epic.** An integration base each, as in the last two programs.
4. **Releases.** One per wave, a candidate first when a record or binding shape changes.
5. **Overtaken tickets.** Epic 1 closes the seven listed, each with its evidence, and closes duplicates into the
   ticket named first. Only V26-4257 needs a further run, because its passes have no positive control beside them.

## Order

| Wave | Epics | Why |
| --- | --- | --- |
| 1 | 1 and 3 | Epic 1 gives the baseline and trustworthy reds. Epic 3 shortens every later story's checks. They share only `tests/test_own_deliveries.py` and the binding. |
| 2 | 4 and 5 | Epic 4 needs epic 3's readers. Epic 5 needs nothing, and comes early so the operator can see what the machine is doing. Both touch check runs and `schemas.json`. |
| 3 | 2 | It cuts the watcher, the pass and the renders, epic 5's new ones among them. |
| 4 | 6 | It needs 1 and 2, and measures what epic 2 left. |

Waves 3 and 4 each hold one epic, so the other machine is free. Epic 6's stories that only edit tests can start beside
epic 2, on the operator's word. Its target is judged after epic 2 lands.

In wave 2, epic 4 owns what a check's record says it ran with, and epic 5 owns what a run says while it is going. Whichever
merges second takes the first's schema change at its integration step.

## Out of scope

- **The deferred test pins.** Roughly 90 tickets under closed epics. They need one triage pass, not a program. A story
  here takes a pin only when it edits the same function.
- **Hosted publishing faults.** V26-4392 (a configured secret holding whitespace can be cut in part) and V26-4413 (a
  closed delivery's final page never publishes). Both should be fixed before this program, on their own.
- **`lead-wait` restarts** (V26-4406), **outside adopters** (V26-2792 and its neighbours), **the harness runtime**
  (V26-3268), **Slack** (V26-4171), **Windows** (V26-3080) and all Athena product work.
- **Tracing reads at the operating-system level**, and running more than four suite workers to meet the budget.

## Finish line

The program is complete when all six epics are on main, a release carrying them is applied here, and:

- the full suite passes on the release commit on Olorin with nothing else running, inside the confirmed target, with
  `wallSeconds` lowered to the confirmed budget above it, with no limit raised, and runs every test id the epic 1
  baseline ran, with no new skip, apart from a listed set of removed or renamed ids, each naming the test that now
  holds its assertion or the behaviour that was removed;
- a second full suite passes there while another occupies the machine, apart from the units
  `tests/suite-budget.json` lists as `serial` at `145d96fb`. Its time isn't held to the budget;
- an idle delivery's watcher averages under 2% of a core over ten minutes, on a record of at least 900 journal
  entries, and the same watcher, on the same record, notices a new journal entry, a stop, a retry and a removed record
  no later than the watcher at `145d96fb` does, measured in the same session;
- the replayed stories' proposals lose no check that caught a recorded or planted defect, and the 61-check story's
  proposal is at least halved;
- a check whose listed files a base move missed is carried by the queue in this repository's own delivery, and one whose
  files it touched, by adding one to a listed folder included, runs again; a check that needs an unlisted file, only
  through a child process included, fails until it is listed; and a planted wrong carry, a check that polices a folder its
  list omits, is caught by the whole run at the integration head before the default branch;
- a lane's check run is readable on the line map and the hub while it runs, on both machines;
- with every slot held and a story waiting, the line map and the hub show the machine's load, slots, claims and waiters,
  and the story's chip gives its place in line and what holds the room;
- for each epic, its own plan's finish line holds, and that finish line proves every constraint this plan's section on it
  states;
- every item an epic's row names is Done, or closed with its reason;
- the last wave's integration base reads `ready` from `program-ready` before it merges.

## Releases and record shapes

Epics 3 and 4 add optional binding keys, and epic 4 marks a check's record as run with only its listed files. Epic 5 adds journal kinds and
snapshot fields, so the hosted service is redeployed before a page carries them. Waves 1 and 2 go out as candidates,
applied here first. Epics 1, 2 and 6 should change no shape. Each must leave an adopter that declares nothing with
today's behaviour, with one exception: epic 3's default Python rule stops proposing a test that only mentions a change
in prose. That release's notes say so.

## Docs response

Required. Each epic changes the docs with the behaviour: `docs/own-deliveries.md` for selection and readers (3, 4), the
orchestration guide and the run-delivery page for reuse and lane runs (4, 5), `AGENTS.md` for the release rule (4) and
the budget wording (6), and the two solution notes on suite time and on selecting by what reads a change.

## Sensors

Each epic's plan names its own. For every epic:

- `.venv/bin/python scripts/validate-registry.py` and `.venv/bin/python scripts/update-provenance.py --check`;
- the test modules its stories name;
- `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the integration candidate, on
  Olorin.

Postures: `characterization-first` for epics 1, 2 and 6, whose behaviour must not change, and `test-first` for 3, 4
and 5.

## Approval handoffs

1. Plan review runs until its lenses align, then the operator approves the plan as reviewed.
2. Each epic is filed through the ticketing skill with its items moved under it. V26-4302 becomes epic 6, retitled to
   the confirmed target.
3. The operator confirms the suite target from epic 1's baseline, before epic 6 is planned.
4. The operator approves the release-rule change in epic 4.

## Risks

- **Selecting less can miss more.** Epics 3 and 4 both remove runs. The replay, the unknown-stays-unknown rule and a
  rerun before the default branch are what make that safe, so none of them is optional.
- **The target may not be reachable by removing test work alone.** The last program tried and the total rose. The
  checkpoint after the baseline exists so that is found before epic 6 starts.
- **New tests against a shrinking budget.** Epics 1 to 5 add cases while epic 6 cuts. Each keeps its own net
  unit-seconds level, or says why not.
- **One large file.** `run_delivery.py` is 30,661 lines, and epics 2, 3, 4, 5 and 6 all edit it. Within a wave, the
  second epic takes the first's merge at its integration step.
- **Epic 5 draws more before epic 2 makes drawing cheaper.** The panel reads the ledger at render time and starts no
  process of its own, and its times tick in the page and don't cause a new render.
- **Caching a guard.** A stale read in the queue could merge the wrong thing. Epic 2's plan lists every read it removes
  and what would go wrong if that read were stale.
