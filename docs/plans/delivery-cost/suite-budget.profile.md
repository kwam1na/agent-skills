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

## What it means for the target

With the plan's 1,150 to 1,800, the savings known now come to about 1,850 to 2,770 of the 3,600 needed. From about 15,600
unit-seconds that leaves 12,830 to 13,750, a floor of about 3,210s to 3,440s at four workers. **The 3,000s target isn't
reached by anything found so far, and the 3,300s budget only near the top of the range.**

The rest of these modules' time is git and Node processes, page tests and real waits, with no large repeat found.
