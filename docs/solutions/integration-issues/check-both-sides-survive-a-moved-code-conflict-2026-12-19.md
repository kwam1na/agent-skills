---
title: Check that both sides survive a conflict where one side moved the code the other edited
date: 2026-12-19
category: integration-issues
module: tests
problem_type: integration_issue
severity: medium
tags: [git, merge, conflicts, integration-base, tests]
symptoms: "Merging the default branch into an integration base conflicted in a test module as one block of about 500 lines against 4"
root_cause: "One side moved a block of tests into new classes while the other added tests inside that block, so git could not place either side's change"
resolution_type: workflow_change
---

# Check that both sides survive a conflict where one side moved the code the other edited

## Problem

Two epics ran in parallel against the same test modules. The first, now on the default
branch, split slow test classes and moved their tests elsewhere in the file. The second
added tests and subtests inside the code the first had moved. Merging the default branch
into the second epic's integration base conflicted in two test modules.

## Symptoms

- In `tests/test_run_delivery.py`, one conflict held about 500 lines on the integration
  base's side and 4 on the default branch's: the moved block's old place against a new
  class header.
- In `tests/test_run_delivery_supervisor.py`, one side held two new tests followed by the
  header of a test the other side had moved into a new class.
- The provenance lock conflicted too, as it does whenever both sides change listed files.

## What Didn't Work

Taking either side of each block whole. The default branch's side drops the integration
base's new subtest, which sat inside the moved block's old copy. The integration base's
side brings back the moved tests at their old place, so each would be defined twice.
Neither failure shows when the module merely parses, and a duplicated test method silently
replaces the earlier one.

## Solution

Resolve each block by hand, keeping the side whose layout wins (here the default branch's
moved classes) and carrying the other side's additions into the moved code. Then prove the
resolution kept both sides with a check over git's three index stages, before committing:

```python
import difflib, subprocess
def stage(n, path):
    return subprocess.run(["git", "show", f":{n}:{path}"], capture_output=True, text=True).stdout.split("\n")
for path in ["tests/test_run_delivery.py", "tests/test_run_delivery_supervisor.py"]:
    base, result = stage(1, path), open(path).read()
    for n, side in ((2, "ours"), (3, "theirs")):
        version = stage(n, path)
        for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, base, version, autojunk=False).get_opcodes():
            if op in ("insert", "replace") and "\n".join(version[b1:b2]) not in result:
                print(path, side, "hunk missing at line", b1 + 1)
```

Every inserted or replaced hunk of each side, against the merge base, must appear verbatim
in the result. A hunk can be reported missing only because the other side's addition now
sits inside it. Take that addition out of the result and check the hunk again: it should
then match. For a moved test, also confirm which class each new test ends up in, with
`ast`, and that the class still has the helpers the test uses.

## Why This Works

A merge keeps a change only if its text survives. Checking each side's own hunks against
the merge base asks that question directly, whatever git did with the blocks. Counting
`def` lines alone misses a subtest dropped from inside a test, and a parse check misses
both kinds of loss.

## Prevention

Run the check on every hand-resolved conflict in an integration merge, and record the
conflicted paths with `lead-integrate merged --conflict PATH`, so the integration review
reads those files first. When two parallel epics plan to change one test module, and one
of them restructures it, land the restructuring first or tell the other epic's lanes, so
their additions go into the new layout.

## Related Issues

- `preserve-delivery-history-when-updating-an-integration-base-2026-11-13.md` covers the
  other half of moving an integration base forward: keeping the history its record names.
