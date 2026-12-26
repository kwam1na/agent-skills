# Where the other 131 test modules spend their time

Evidence for S1 of [epic 6's plan](suite-budget.md), taken on 2026-12-26 at `691e9385`, main with epic 2, after the
plan's review. The plan's own text is unchanged. S1 still measures on Olorin and restates the estimates.

The run was on the program's 16-core machine while other work ran, one process per module, four at a time. It covers
every test module except the six the plan already profiled: 5,556s in all, 4,140s of it in child processes. Its git calls
skipped macOS's launcher, as the suite's runner does. Twelve tests failed under the profiler. The three modules
that hold them pass under `scripts/run-tests.py`, 73 tests.

No module stands out. The largest, `tests.test_collab_colead_runtime`, is 5% of the total, and half the time is spread
over 17 modules.

## Savings found

| What repeats | Evidence | Estimate, unit-seconds |
| --- | --- | --- |
| The same small releases, built for each test | `lifecycle_support.setUp` builds two releases a test, about 1.1s: 102s over `test_host_exposure`, `test_lifecycle` and `test_adoption`. `test_linear_qualification` spends 64s in 97 builds. | 250 to 350, with the next row |
| The core leakage scan over unchanged files | 0.21s of each 0.28s corpus validation: 121s over those four modules, part of it inside the builds above | counted above |
| The installed release, built once in each unit | 103 units, about 2.1s each | up to 200 |
| Deliveries set up by the real commands | `lead-init` 173s, `review-prepare` 111s, `review-reduce` 62s, `handoff` 51s and `lead-assign` 50s | 150 to 280 |
| Tool starts, as in S2 | the same 40 ms a start | 100 to 140 |
| Total | | 700 to 970 |

## The suite on Olorin with epic 2

The idle run at `691e9385`, main with epic 2, passed in 3,799s: 6,669 tests, the baseline's two skips, exit 0. Its
timings are on the branch `measure/suite-691e938`.

| | Baseline, `66059cfc` | `691e9385` |
| --- | --- | --- |
| Wall | 4,021s | 3,799s |
| Unit-seconds | 15,858 | 14,968 |
| Test bodies alone | 14,820 | 13,812 |
| Tests | 6,307 | 6,669 |

Unit-seconds include each unit's start, imports and class fixtures, about 1,160 in both runs. They are what four workers
have to fit, so they are the figure to compare, not the test bodies' sum. `tests.test_merge_queue` fell most, by 441.

## What it means for the target

Both runs took about 57s more than their unit-seconds over four. A 3,000s wall therefore needs about 11,770, so about
3,200 have to go, not the 3,600 the plan worked out from an earlier run.

With the plan's 1,150 to 1,800, the savings known now come to about 1,850 to 2,770. That leaves 12,200 to 13,120
unit-seconds, or about 3,110s to 3,340s. **The 3,300s budget is within reach over most of that range. The 3,000s target is
still missed, by about 110s at best.**

The rest of these modules' time is git and Node processes, page tests and real waits, with no large repeat found.
