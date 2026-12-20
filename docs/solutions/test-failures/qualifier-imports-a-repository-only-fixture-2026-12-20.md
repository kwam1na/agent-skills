---
title: "A repository-only fixture prevents release qualification"
date: 2026-12-20
category: test-failures
module: release
problem_type: test_failure
severity: high
tags: [qualification, packaged-sensors, import-scope, test-fixtures]
symptoms: "The review tests pass in a checkout, but importing the same test module from an installed candidate raises ModuleNotFoundError for tests.test_workflow_observation."
root_cause: "A repository-only test in a module used by the core qualifier imported an unpackaged fixture at module load time."
resolution_type: code_fix
---

# A repository-only fixture prevents release qualification

## Problem

The core qualifier selects individual review checks from `tests/test_review_orchestration.py`. A new test in that
module used `StrategyFixture` from `tests/test_workflow_observation.py`. The release carries the first module.
The fixture lives only in the repository.

## Symptoms

The checkout's tests passed. An isolated import of `test_review_orchestration` from the installed candidate
stopped with `No module named 'tests.test_workflow_observation'` before the first selected check ran.

## What Didn't Work

Selecting only the existing checks still imported the entire module. Running every test in the installed module
was also misleading. A separate repository-only test there uses `tests.quiet_git`, which the installed product
does not need.

## Solution

Import `StrategyFixture` inside the new test class's `setUp` and use an instance there. That keeps the fixture
out of module initialization and class inheritance. The repository suite still exercises the new cases.
The isolated candidate loaded successfully and all eleven review checks named by `scripts/qualify-core.py` passed.

## Why This Works

Python loads a module before selecting test cases. A test's setup runs only when that test runs. This keeps
the qualifier's imports within its packaged files without expanding the release to include development fixtures.

## Prevention

When adding tests to a module in `PACKAGED_EVIDENCE_PATHS`, inspect its top-level imports and base classes.
Check the repository-only cases in the checkout. Then qualify the exact archive with isolated Python and the
scenario's actual check list. A repository path on the import search path can hide a missing file.

## Related Issues

[The qualifier's machine ledger](qualifier-sensors-read-the-real-machine-ledger-2026-11-25.md) explains why
another assumption about the checkout, initialization by the test package, also failed in a qualifier process.
