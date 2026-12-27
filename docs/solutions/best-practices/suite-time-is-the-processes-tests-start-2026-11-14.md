---
title: "A suite's time is the processes its tests start, and where they are made to wait"
date: 2026-11-14
last_updated: 2026-12-27
category: best-practices
module: test-suite
problem_type: best_practice
severity: medium
tags: [tests, run-tests, git, macos, subprocess, budget, fixtures]
applies_when: "The full suite gets slower, or a new test class is about to be marked to run alone"
---

# A suite's time is the processes its tests start, and where they are made to wait

## Problem

The full suite took 62 minutes at four workers on a 10-core machine, and gated every
delivery. Nothing in it slept for long. Its time was units made to run alone, and
tens of thousands of short processes that each paid a fixed cost before doing any work.

## Solution

Measure before changing anything: `scripts/run-tests.py --timings` gives each unit's
time, and a start-up hook in the environment's `site-packages` that logs each Python
child's script, parent and time shows who starts what. `GIT_TRACE2_EVENT` does the same
for git. Four causes accounted for the time:

- Units marked `run_serially` took 48 of the 62 minutes. Most kept to their own folders,
  ports and locks, and needed a quiet machine, not an empty one. They are `run_quietly`
  now, and run four at once.
- macOS's `/usr/bin/git` looks the real git up on every call: 13 ms against 4 ms. A
  merge-queue test makes about 380 calls. The runner puts git's own programs first on
  a worker's `PATH`.
- A tool started as a command is compiled from source every time, 30 to 100 ms for a
  script of several thousand lines, since Python keeps no bytecode for the script it
  is asked to run. `run_delivery.py` read the record by starting `delivery_state.py
  show`, often several times a command; it reads through the loaded module now.
- Long units discovered late left workers idle at the end. Units that cannot be split
  start first, and the chunks fill in.

That took the same tests from 62 minutes to 20.

A fifth cause showed once the budget was in place: classes whose every case built the
same delivery by running the whole flow. Such a class builds its fixture once for each
set of settings and keeps a copy. Each later case gets the copy restored into the same
folder, with whatever the earlier case left running there stopped first.
`kept_fixture()` in `tests/test_run_delivery.py` does this. One class went from 482
seconds to 181 run alone, eight more gave back 452 unit seconds between them, and the
suite went from 1,748 seconds to 1,625.

A sixth was the tool starts' compiling again. `tests/cached_main.py` kept a started
script's code, but under a key that held its path, in a folder each test process made
for itself, and every module the script imported was compiled afresh. Each unit installs
its release at a new path, so no unit's start found another's code. The code is now kept
by its source's sha256 alone, in one folder the runner makes for the whole run, and the
modules a tool imports from outside the standard library are kept the same way. As code
is loaded it takes the name of the file it was loaded for, so each release's traceback
still names its own path. Over two of the run-delivery modules, 780 unit-seconds at four
workers, that saved 30 of them, about 4%: the start still pays for the interpreter and
the work, and only the compile went.

A seventh was the installed release the run-delivery tests share. `installed_release()`
built and installed it once per test process, about 2 seconds, and a run starts one
process per unit. It is now built once in a run, in a folder the runner makes beside the
kept code and removes as the run ends. It is kept under the sha256 of what it is built
from, read by content: the profile's files, the stored runtime, the code that builds and
installs it, and the build steps themselves. An edit, even one that keeps the size and
modification time, gives a new build. A lock on the key lets the first unit to ask build
it while the others wait, and a marker written last tells a finished build from one a
stopped unit left half done. The shared build is read-only, so a write into it fails
rather than changing what another unit sees. Making the install itself read-only broke
two dozen cases: some write into their install on purpose, and every copy a case made of
a file kept its read-only mode. So the run shares the archive and one installed tree,
which holds only relative links, and each unit installs by copying that tree into a
writable folder of its own. Removing the run's folder makes it writable again first,
since a read-only folder's files cannot be removed. Each unit that uses the release
saves about 2.2 seconds, 59 of 1,387 unit-seconds over seven of the run-delivery
modules.
Its folder is read through a property, not held as a field: several classes copy
the release's fields onto themselves, and a field named `shared` hid a method of that
name.

Together these took the idle suite on the reference machine from 15,858 unit-seconds and
a 4,021s wall to 12,997 and 3,299s. A 3,000s wall would have needed about 11,800, so
the wall budget came down to 3,600s rather than 3,000.

A shared set-up saves only the build it skips. Where each case's own processes cost more
than the build, sharing saves little: one module's restore helper was estimated at 80 to
120 unit-seconds and measured 9, and the work as a whole was estimated at about 3,000 and
measured about 2,000. So time a case's own run against its set-up before estimating.

## Why This Matters

The suite is the gate, so its time is every delivery's time. The work then grew back
by a quarter in a day through 371 honest new tests, each a few seconds of fixture and
commands. No single test was slow, so nothing but a total could have caught it.

## Prevention

`tests/suite-budget.json` holds the budget, `scripts/run-tests.py --budget` checks a
whole run against it, and the run before a tag uses it. `tests/test_suite_budget.py`
keeps a limit from being raised and makes every unit that runs alone state its reason.

Count processes when adding a case: a fixture built by running the whole flow costs
seconds, and a second fixture in one case costs them again.

Check the budget's headroom before trusting a timed run. The units' own seconds,
summed and divided by the workers, are the least the run can take; when that sits
within a few percent of the budget, what else the machine is doing decides the result.
Stop previews, tunnels and browser tabs you started before a timed run, by the pids
you recorded.

A class that shares a fixture proves the sharing changed nothing: the same test names
and count, no assertion line changed, the class passing reversed and shuffled, and its
longest cases passing alone. An assertion inside the shared build now runs once per
build, not once per case, so say so in the change.

A delivery whose outcome is the suite's whole-run time measures that total only at its
integration. Each story there proved its own module's change: a class split, a fixture
shared, a module's unit-seconds down. Meanwhile other stories added the cases their own
fixes needed, so the total kept moving. The suite-budget delivery merged all fifteen of
its stories, and its first full run at integration summed 17,523 unit-seconds against
15,997 when it was planned, with about 6,600 needed. The run took 4,442 seconds of a
1,740-second budget. Only the two per-unit lines it had measured story by story were
inside. When a delivery's finish line is a total, take a `--timings` run of the whole
suite at its base after each batch of merges, and compare the sum of unit-seconds with
the plan's target. The first story whose merge moves it the wrong way is the one to
look at, while its lane still holds it.

## Examples

A bytecode cache does not rescue a script run as a command. Pointing
`PYTHONPYCACHEPREFIX` at a folder of precompiled tool modules made each start 22 ms
slower: with a prefix set, Python looks there for the standard library's bytecode
too, finds none, and compiles every module it imports.

Reading the record in-process in the tests' own helpers saved nothing measurable, so
it was taken back out. Many of those reads sit in loops that wait on a supervisor's
pass, where the wait sets the time and not the read.

Eight workers instead of four took the suite from 21.6 to 18.2 minutes, for twice the
load, because the quiet units were still held to four.

A budget without headroom failed on load, not on tests. The units summed to about
6,730 seconds, so four workers needed about 1,680 of a 1,740-second budget. Three runs
on nearly the same code took 1,726, 1,924 and 1,748 seconds; the last two passed every
test and exited 3. A load average of 7 from previews and a tunnel made every unit
about 12% slower. Each over-budget run took half an hour to say so.

A shared fixture does not suit a class whose cases listen on a port committed in the
fixture's own files. A restored copy keeps one port across cases, and a case that
started its own listener there failed. Three such classes kept a fixture per case;
their builds took under three seconds. A case with settings no other case uses keeps
its own fixture too.

Keeping code must not make the proof that a tool leaves no bytecode vacuous. Kept code
goes only through `tests/cached_main.py`, which never writes bytecode beside a source,
and never through `PYTHONPYCACHEPREFIX`: a tool that inherited it and lost its own guard
would write into that folder instead, and the tests that look beside it would pass. The
tests that check a tool leaves no bytecode, and what each proves:

| Test | Proves |
| --- | --- |
| `tests.test_delivery_views_history.HistoryCommandTests.test_the_views_scripts_leave_no_bytecode_beside_them_without_the_variable` | the guards of `render.py`, `snapshot.py` and `review_projection.py`. Each one removed fails it |
| `tests.test_orchestration_state.StateToolTests.test_tools_write_no_bytecode_beside_the_scripts` | `delivery_state.py`'s guard. Removed, `journal_words` leaves its bytecode |
| `tests.test_update_provenance.UpdateProvenanceTests.test_the_writer_leaves_no_bytecode_beside_it` | `update-provenance.py`'s guard |
| `tests.test_run_delivery.ReleaseInstallTests.test_loading_the_release_validator_writes_no_bytecode` | the guard `run_delivery.py` sets as it loads the release's validator |
| `tests.test_hooks.BytecodeTests.test_a_dispatch_leaves_no_bytecode_in_the_generation` | the dispatcher's `PYTHONDONTWRITEBYTECODE` for its hooks. `test_the_control_writes_bytecode_without_the_guards` shows the folder fills without it |
| `tests.test_host_exposure.ClaudeHookExposureTests.test_the_installed_command_runs_the_dispatcher_and_never_exits_2` | only leftovers: the command runs with `-B` |
| `tests.test_run_delivery_hooks.ThroughTheDispatcherTests.test_a_block_reaches_the_host_and_the_second_stop_is_a_warn_and_no_bytecode_is_left` | only leftovers: `-B` and the inherited variable |
| `tests.test_cut_release.RealRunTests.test_the_run_writes_nothing_to_the_repository` | only leftovers: the variable is inherited |
| `tests.test_run_delivery.StateReadInProcessTests.test_a_read_is_what_the_command_prints_and_runs_no_command` and `test_a_state_tool_that_cannot_be_read_with_is_run_as_a_command` | only leftovers: the reads run in a process that writes none |
| `tests.test_run_delivery.ReleaseInstallTests.test_no_bytecode_is_left_under_the_source_skills` and `tests.test_merge_queue.ContractTests.test_no_bytecode_is_written_beside_the_scripts` | only leftovers: they start nothing |
| the `tearDown` checks of `CharacterizationCase`, `RunDeliveryReleaseAndNamesTests`, `CollidingDeliveryTests`, `HookCase`, `PrReviewCase`, `ReviewWaitTests` and `RoundInFlightTests` | only leftovers: their tools start through `tests/cached_main.py` with `-B` |

Each guard named above was removed in turn, with its file's provenance refreshed, and
its test failed when run through `scripts/run-tests.py`. A new test of a tool's guard
starts the tool plainly, without `-B`, with `PYTHONDONTWRITEBYTECODE` and
`PYTHONPYCACHEPREFIX` both removed from its environment.

## Related

`AGENTS.md` carries the budget's standing rule. The temp-folder side of the suite's
cost is in `measure-test-temp-churn-2026-11-03.md`.
