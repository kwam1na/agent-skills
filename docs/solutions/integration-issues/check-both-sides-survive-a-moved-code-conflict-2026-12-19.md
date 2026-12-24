---
title: Check that both sides survive a conflict where one side moved the code the other edited
date: 2026-12-19
last_updated: 2026-12-24
category: integration-issues
module: tests
problem_type: integration_issue
severity: medium
tags: [git, merge, conflicts, integration-base, tests]
symptoms: "Merging the default branch into an integration base conflicted in a test module as one block of about 500 lines against 3"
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
  base's side and 3 on the default branch's: the moved block's old place against a new
  class header.
- In `tests/test_run_delivery_supervisor.py`, one side held two new tests followed by the
  header of a test the other side had moved into a new class.
- The provenance lock conflicted too, as it does whenever both sides change listed files.

## What Didn't Work

Taking either side of each block whole. The default branch's side drops the integration
base's new subtest, which sat inside the moved block's old copy. The integration base's
side brings back the moved tests at their old place, so each would be defined in both its
old class and its new one, and run twice; where both copies land in one class, the later
definition silently replaces the earlier. A dropped subtest doesn't show when the module
merely parses, and neither does a test defined in two classes.

## Solution

Resolve each block by hand, keeping the side whose layout wins (here the default branch's
moved classes) and carrying the other side's additions into the moved code. Then prove the
resolution kept both sides, at any point before the merge is committed. The script reads the
three sides from commits rather than git's index stages, which `git add` empties:

```python
import ast, difflib, subprocess
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout
base_rev = git("merge-base", "HEAD", "MERGE_HEAD").strip()
for path in ["tests/test_run_delivery.py", "tests/test_run_delivery_supervisor.py"]:
    base, result = git("show", f"{base_rev}:{path}").split("\n"), open(path).read()
    for rev, side in (("HEAD", "ours"), ("MERGE_HEAD", "theirs")):
        version = git("show", f"{rev}:{path}").split("\n")
        for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, base, version, autojunk=False).get_opcodes():
            if op in ("insert", "replace") and "\n".join(version[b1:b2]) not in result:
                print(path, side, "hunk missing at line", b1 + 1)
    owners = {}
    for node in ast.parse(result).body:  # also fails on a resolution that doesn't parse
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                    owners.setdefault(item.name, []).append(node.name)
    for name, classes in owners.items():
        if len(classes) > 1:
            print(path, name, "defined in", classes)
```

Every inserted or replaced hunk of each side, against the merge base, must appear verbatim
in the result: anywhere in the file, so a short or common hunk can match elsewhere, and
short ones are worth reading by hand. That part catches lost additions only. The second
part catches moved code brought back: a test defined more than once, or a
resolution that no longer parses.

A hunk reported missing most often means the other side's addition now sits inside it.
Take that addition out of the result and check the hunk again: it should then match. A
hunk can also be missing because the resolution deliberately changed it, such as an edit
both sides made, combined; read those by hand. For a moved test, also confirm that the
class it ends up in still has the helpers it uses.

## Why This Works

A merge keeps a change only if its text survives. Checking each side's own hunks against
the merge base asks that question directly, whatever git did with the blocks. Counting
`def` lines alone misses a subtest dropped from inside a test, and a parse check misses
both kinds of loss.

## Prevention

Run the check on every hand-resolved conflict in an integration merge, and record the
conflicted paths with `lead-integrate merged --head <merge> --conflict PATH`, so the
delivery record names them; the integration review reads each resolution with
`git show --cc`. When two parallel epics plan to change one test module, and one
of them restructures it, land the restructuring first or tell the other epic's lanes, so
their additions go into the new layout.

The check compares lines verbatim, so it reports a hunk as missing whenever a resolution merges a line both sides
changed. That happens with a table row in a command reference that one side extended and the other reworded. It
can also report a hunk that is in the result byte for byte at a shifted position. Confirm each named hunk by
reading the result, not the report, and record the ones that are merged or moved with `--keep PATH:LINE --why`,
saying for each how it survives. When both sides changed the same row, a character-level three-way merge of that
row against the merge base keeps both changes where they don't overlap; resolve it by hand where they do.

## Related Issues

- `preserve-delivery-history-when-updating-an-integration-base-2026-11-13.md` covers the
  other half of moving an integration base forward: keeping the history its record names.
