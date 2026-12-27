---
title: "Find the files a check reads by taking the undeclared ones away"
date: 2026-12-26
last_updated: 2026-12-27
category: best-practices
module: orchestrate-work
problem_type: best_practice
severity: medium
tags: [check-selection, readers, sealed-runs, hosted, merge-queue]
applies_when: "A check gets a readers entry or a files list, or a change broke a check that nothing selected"
---

# Find the files a check reads by taking the undeclared ones away

## Problem

A `readers` entry or a `files` list is a claim about what a check reads. Written from
the check's own source, it misses what the source doesn't name: a module that a module
imports, a script a test starts, a fixture that script opens. The hosted checks'
reader named their own folders and the shared assets. `hosted.test` also runs a Python
program that builds a cut, and that program imports the state scripts and reads four
line-map fixtures. A change to any of them brought no hosted check.

## Solution

1. Record what a whole run opens. A Python audit hook on `open`, loaded from
   `sitecustomize.py` on `PYTHONPATH` or a `.pth` file in the environment, covers
   Python and the Python programs it starts. For Node, a `--require` module in
   `NODE_OPTIONS` that wraps `fs` and registers a module `load` hook does the same.
2. Make a new Git repository, outside every checkout, with one commit of the declared
   files and those the record adds. Run the check there. For a catalogue check with a
   `files` list, `run-checks --sealed` does this.
3. Add each file a failure names, and run it again until it passes.
4. Drop what only happened to be opened. Vite and npm look for a root `package.json`
   on their way up, and the hosted checks pass without it.

For a `files` list, also run the check whole at the same commit and compare the test
ids and the skips. `scripts/run-tests.py --timings` writes both.

## Why This Matters

Neither step is enough alone. The hooks don't see a compiled program: TypeScript's
compiler read two fixtures they never showed, and only the run without those files
named them. Removal shows only what fails: a file read behind a fallback, or a folder
listed and found empty, passes without a word. Git matters too. A file deleted from a
checkout is still in its history, so a test that asks `git show` for it passes until
the repository is new.

## Prevention

Declare a reader for each check, not one for all of them. The files `hosted.typecheck`
reads aren't those `hosted.browser` reads, and one shared entry would run the slowest
check for every change to any of them. Pin the entries in a test by file and check. Scan
the sources for paths they name whole, and hold each path to the check that runs its
source, not to any check's reader, so a new import that check doesn't declare fails by name.

Start a comparison run as a person would. One started under `nohup` ignores the hang-up
signal, and so does every process below it, so a test that sends one failed sealed and
whole alike, and looked like a short list.

A hot file is worth counting before it is declared. `delivery_state.py` is read by
`hosted.browser`, so each change to it now brings a check of about six minutes.

## Examples

With only the declared files, `hosted.typecheck` failed on
`tests/delivery_views_page/program-fixtures.mjs` and `machine-hosted.json`, and
`hosted.conformance-node` on `scripts/cut-release.py`. The hook then showed the six
`agent_skills` modules that script imports, which its first failure didn't name.

A list goes stale without a word when a test module gains an import. Once the queue
ran each check sealed, a later delivery's `tests.test_run_delivery` failed 65 of 641
tests on one `ImportError`: `tests/test_run_delivery_supervisor.py`, which it imports,
had come to import `tests/test_collab_colead_runtime.py`, and neither check's `files`
listed it or the test modules it imports in turn. The change that added the import
passed, because nothing then ran it sealed. Following each `from tests import` and
`from tests.X import` from a check's own module, through every test module it reaches,
gave the whole missing set at once, rather than one per failed run.

## Related

- `docs/solutions/best-practices/select-by-what-reads-a-change-2026-11-08.md`
- `docs/own-deliveries.md`, "Checks" and "Hosted service verification"
