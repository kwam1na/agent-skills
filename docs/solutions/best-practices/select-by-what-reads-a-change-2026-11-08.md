---
title: "Select checks by what reads a change, not only by what it touches"
date: 2026-11-08
last_updated: 2026-12-25
category: best-practices
module: orchestrate-work
problem_type: best_practice
severity: high
tags: [merge-queue, check-selection, schemas, fixtures]
applies_when: "A lead or provider chooses a candidate's checks from the files its diff touches"
---

# Select checks by what reads a change, not only by what it touches

## Problem

A delivery's per-story check selections let five defects onto the base or up to
the queue: a ticket id in a test, a journal kind named in the wrong skill, an
unquietened fixture repository, plan fixtures that predated a schema change, and
a guide naming a file its corpus test didn't allow. Each selection was keyed to
the files the story touched, so it missed the corpus tests and the captured
fixtures that read those files' output. Each was also written out by hand as
full check entries, which made a wide selection expensive to write.

## Solution

The binding's `selection` declares a `catalogue` of named checks, `guards` that
join every lead selection, and `readers`: for each path, the checks that read
it, captured fixtures included. `select --checks run-delivery,corpus-guards`
resolves ids to entries, adds the guards, and adds every reader of a path the
candidate's diff changes. A test that only mentions a file is not its reader
unless the binding says so: readers are declared, never inferred from text.
`select` also warns when a selected check's latest base re-run at the current
base head failed, from the queue's `meta.baseReruns`, so a selection that would
stop as `base_broken` is seen before it queues.

The same declarations tell a base move that matters from one that doesn't. A
plain readers entry only says which checks a change adds, so it can't say a
check is safe from a change elsewhere. An entry marked `"complete": true` says
its paths are everything its checks read, their test modules included, and
`selection.unread` names what nothing reads. When the base moves after a
candidate's checks passed, the queue lists the move's files without rename
detection. A check whose read set is known and untouched, or every check when
the whole move is unread, is carried to the new base with no run again, and
one `check.carried` names it and the base commits it was not run on. A file in
the candidate's own diff, or the binding file, carries nothing.

## Why This Matters

A change's blast radius is what consumes it, not where it lives. Keying checks
to touched files is right for the files' own tests and wrong for every reader
downstream, and those readers are where a schema or wording change breaks.
Declaring readers once in the binding moves that knowledge out of each lead's
memory.

## Prevention

- When a file's output is read elsewhere (a schema, a generated listing, a
  guide a corpus test pins), add a `readers` entry naming its readers.
- Make the repository's corpus and qualification tests `guards`, so no
  selection can leave them out.
- Check the binding after writing the note. A journal kind named in the wrong skill
  reached a base a second time after this note named it, because the binding still
  had no reader for skill pages: a note that names a defect changes nothing until a
  `readers` or `guards` entry carries it. A change to any Markdown file under
  `skills/` now brings the corpus tests that read the shipped skill prose.
- Read `select`'s warnings before queueing: a selected check failing at the
  base head would stop the queue.
- Mark a readers entry complete only when its paths really are everything its
  checks read. A complete entry that misses a read file carries a check over a
  base change that breaks it, and only the post-merge `fullHealth` run would
  catch it.
- A reader the binding declares still has to run where the change is made. In V26-3689 a lane
  changed run-delivery's brief templates, its journal call sites and its skill page, and handed
  off green on its plan's sensors. The queue's full suite then failed three corpus tests the lane
  never ran: `tests.test_round_brief_template_corpus` and `tests.test_run_event_emission_corpus`,
  which the `skills/**/*.md` reader already names, and `tests.test_journal_shape`, which no reader
  names for the scripts it inventories (`run_delivery.py`, `merge_queue.py`, `delivery_state.py`).
  Before hand-off, run the readers of every path the story changes, and give a script whose
  journal writes a test inventories a `readers` entry naming that test.
- A refusal added to a shared command breaks every test that drives that command, whatever file the
  test sits in. When the hand-off learned to refuse a named check with no record, about ten supervisor
  rows broke: they hand off through a helper that names checks it never records. Neither the plan's
  file list nor a grep of the changed functions found them, because those rows never mention the
  function by name. They only run `handoff`. When a story makes a command refuse something it used to
  allow, select every test module that runs the command: grep for the command's invocations, not for
  the changed function. Accept the story with that set, even when it is wide.
- A new merge guard has to know which files are regenerated. A check that both sides of a resolved
  conflict survive refused every merge that recomputed a listing's digests, because neither side's
  digest line survives a regeneration by design. It also broke the landed test that proves a
  digest-only listing difference keeps a review. A guard over merge results reads the binding's
  declared regenerable listings and leaves them out, as the queue's own merge guard does.
- A corpus pin that reads a script's source is that script's reader, and the binding has to say so.
  The integration's full suite failed the pin that every commit `run_delivery.py` makes goes through
  `tool_commit`: a new finishing command committed with a raw `git` call, and no selection had run the
  pin, because no `readers` entry named `tests.test_run_delivery_tool_commits` for that script. One does now.
- A test that polices wording is a reader of every file whose wording it polices. The core boundary test
  forbids host-forge terms such as "pull request" in the orchestration text. One story added a section
  saying "pull request" to the orchestration guide, and its 61 proposed checks didn't include
  `tests.test_core_boundary`: the `skills/**/*.md` readers entry names the corpus pins but not that test.
  The section landed and broke the base for every story after it, until a repair story reworded it. So
  the boundary test now has its own readers entry, which covers each file it reads.
- A proposal that infers readers has to read code, not words. A lane's proposal used to take any test module that held the
  changed file's name and a changed name, so docstrings, fixture dictionaries and `git add` brought modules that read
  nothing. It now follows the module's own code and its helpers to an import, a reference, a patch or a command that
  reaches the tool. Inference still misses a module that polices a file without naming what changed, so that one needs a `readers` entry.
- Prove a narrower rule by replaying it before adopting it. `docs/plans/delivery-cost/replay/` runs merged stories
  through the old rule and each step of the new one, against failures the record holds and faults planted in the changed
  code. It showed readers the first draft lost: a test that runs a Python program held in a string, and one
  that parses the source and looks a function up by name. It also showed that
  dropping a change's direct callers loses real readers, however many checks that would save. A replay speaks only for
  the changes it holds, though. A review found two more lost readers by editing parsers no replayed story touches: one test
  appends the tool's path to a list, the other runs the tool with `python -m`. So also plant edits the replay doesn't have.
- Where the tool can't read the language, let the binding declare the mapping, and make every gap in it speak.
  `selection.callers` gives patterns for a source's definitions and for a test's reference to it. Text patterns can miss
  in ways parsed code can't: a change above the first definition, a check id the catalogue lacks, or a pattern that never
  finishes. Each is reported in the proposal, because an empty proposal otherwise reads as "nothing reads this".
  Python's `re` has no time limit, so a declared pattern runs in a process of its own that can be stopped.

## Examples

A binding whose schema is read by the state tool's tests and by captured plan
fixtures:

```json
"selection": {
  "lead": true,
  "catalogue": [
    {"id": "schema-readers", "argv": ["python3", "-B", "tests/test_orchestration_state.py"], "cwd": ".", "reasons": ["reads schemas.json"], "prerequisites": []},
    {"id": "plan-fixtures", "argv": ["python3", "-B", "tests/test_plan_fixtures.py"], "cwd": ".", "reasons": ["fixtures captured against schemas.json"], "prerequisites": []},
    {"id": "corpus-guards", "argv": ["python3", "-B", "tests/test_registry.py"], "cwd": ".", "reasons": ["the corpus"], "prerequisites": []}
  ],
  "guards": ["corpus-guards"],
  "readers": [{"paths": ["skills/orchestrate-work/references/schemas.json"], "checks": ["schema-readers", "plan-fixtures"]}]
}
```

A story changing `schemas.json`, selected with `--checks schema-readers`, runs
`schema-readers`, `corpus-guards` and `plan-fixtures` without the lead naming
the last two.

Re-checking by what reads the base's change: a queued candidate's
`run-delivery` check passed, and then the base moved, in a merge that changed
only `tests/test_delivery_views_render.py`. With
`{"paths": ["skills/run-delivery/**", "tests/test_run_delivery.py"], "checks": ["run-delivery"], "complete": true}`,
that check is carried and the candidate merges without running it again.
`"unread": ["docs/plans/**"]` lets a base move that only adds a plan carry
every check.

## Related

- `skills/orchestrate-work/references/orchestration-guide.md`, "The check
  catalogue".
