# Delivery-cost baseline

The idle full suite that epics 2 and 6 measure against, taken under decision 5 of `../steady-tests.md` before any
other story of the program merged. `timings.json` beside this file is the run's `--timings` output, unchanged but for
its indentation.

| | |
| --- | --- |
| Commit | `66059cfc96126ee6cdd165335c3c7fccd7db27f9`, the head of `integrate/steady-tests`: main at `ca9fdc08` with V26-4425's runner change (#880) and the delivery's setup |
| Machine | Olorin: macOS 26.5.2 on a 10-core Apple M1 Pro with 32 GB, Python 3.11.18 |
| Command | `scripts/run-tests.py --workers 4 --budget tests/suite-budget.json --timings ...`, run by `lead-suite` in a detached checkout |
| Started | 2026-12-25T02:35:37Z, load 2.63 / 3.68 / 4.30, swap used 599 MB |
| Ended | 2026-12-25T03:42:52Z, load 3.25 / 5.15 / 6.18, swap used 599 MB |
| Exit | 3: every test passed and the run went over its budget |
| Wall | 4,021s, 121s over `wallSeconds` 3,900 |
| Units run alone | 69s of `serialSeconds` 90 |
| Slowest unit | `tests.test_run_delivery.ApprovedAssignmentTests`, 374s of `unitSeconds` 450 |
| Unit-seconds | 15,858 over 1,617 units, a floor of about 3,965s at four workers |
| Tests | 6,307 discovered: 6,305 run, 2 skipped, 0 unreported |

The two skipped tests and their reasons:

- `tests.test_product_launcher.ProductLauncherTests.test_windows_cancellation_stops_real_descendants`: requires real
  Windows taskkill and process handles.
- `tests.test_test_environment.CredentialProbe.test_report_the_credentials_held_here`: started only by
  `CredentialTests`.

Before the run, the lead stopped every process left from earlier deliveries: the supervisors and hosted watchers of
two integrated epics, a stale second seat, and orphaned test fixtures. What ran beside the suite was this delivery's
own supervisor, its live view, queue and hosted watcher, three program hubs' hosted watchers, the repository's standing
live view and the desktop app, together a few percent of one core when idle. The load readings include the suite's own
four workers.

The heaviest modules, in unit-seconds:

| Module | Unit-seconds |
| --- | --- |
| `tests.test_run_delivery` | 3,050 |
| `tests.test_run_delivery_supervisor` | 2,806 |
| `tests.test_merge_queue` | 2,399 |
| `tests.test_run_delivery_pr_review` | 536 |
| `tests.test_run_delivery_plan_preview` | 380 |
| `tests.test_run_delivery_tracker` | 376 |

Against the program's decision 1: a 3,000s wall at four workers needs the unit-seconds below about 12,000, a quarter
less than now, and the 3,300s budget about 13,200. The operator confirms or changes both numbers from this reading.

## The run at a main that holds epic 2

The idle full suite at main with epic 2, which epic 6 restates its estimates from. `timings-691e938.json` beside this
file is that run's `--timings` output, unchanged but for its indentation, from the measurement-only branch
`measure/suite-691e938` (commit `af12bbad0`). `unit-seconds-by-module.json` sums each run's units by module, for both
runs.

| | |
| --- | --- |
| Commit | `691e93858`, main with epic 2 |
| Machine | Olorin, as above, Python 3.11.18 |
| Command | `.venv/bin/python -B scripts/run-tests.py --workers 4 --budget tests/suite-budget.json --timings ...`, run directly, not by `lead-suite`, in a fresh detached checkout of `691e93858` with a newly bootstrapped `.venv`. The unit timeout was the runner's own 1,800s, with no `--timings-from` |
| Tree | clean: a fresh detached checkout, with only the untracked `.venv` in it |
| Started | 2026-12-26T22:13:50Z, from the log file's creation, load 1.90 / 3.24 / 5.42 at 22:13. The higher 5- and 15-minute figures were the tail of epic 2's close-out |
| Ended | 2026-12-26T23:17:13Z, when the timings file was written; no load reading was taken |
| Exit | 0 |
| Wall | 3,799s |
| Slowest unit | `tests.test_run_delivery.BaseMoveTests`, 218s |
| Unit-seconds | 14,968 over 1,693 units, a floor of about 3,742s at four workers |
| Test bodies alone | 13,812 |
| Tests | 6,669 discovered: 6,667 run, the same 2 skipped, 0 unreported |

Epic 2's supervisor, queue and live view had been stopped at its close, so no delivery ran beside it. What did was
the desktop app and the lead session, which read files and sent messages and ran no tests. Spotlight was indexing
the new checkout, at about 13% of one core at the start. The repository's standing live view and the program hubs'
hosted watchers may have been up; they weren't listed. From about 22:50, the last 25 minutes, a release candidate's
work ran in other checkouts: its tag push and publish, which builds a release in a fresh environment, its verification
and product apply, one test module of 52 tests for about 68s, a registry validation and a cut. That may have slowed
the run's tail a little.

Its file records no commit of its own: the runner writes `commit` and `clean` in each `--timings` file from now on, so
a later run says which tree it timed and whether that tree had a change.

Every id the baseline discovered is in this run but 15, and each of those is listed, with where its assertion went, in
`../suite-budget.moved.json`. Ten moved unchanged into a second class, two were restated in sync-loop passes, and three
were restated when no host was offered a follow listener. `scripts/compare-test-assertions.py ids` checks both runs'
ids against the suite and that list.

The heaviest modules, in unit-seconds, each unit's seconds summed by module:

| Module | `66059cfc` | `691e9385` |
| --- | --- | --- |
| `tests.test_run_delivery` | 3,157 | 3,069 |
| `tests.test_run_delivery_supervisor` | 2,914 | 2,791 |
| `tests.test_merge_queue` | 2,462 | 2,027 |
| `tests.test_run_delivery_pr_review` | 567 | 548 |
| `tests.test_run_delivery_plan_preview` | 412 | 403 |
| `tests.test_run_delivery_tracker` | 394 | 376 |

The table above for the baseline counts test bodies alone; these count each unit's start, imports and class fixtures
too, about 1,160 unit-seconds over each run.
