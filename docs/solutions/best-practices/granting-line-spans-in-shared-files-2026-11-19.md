---
title: "Grant line spans one line wider than the edit, and grant the registry-pinned tests with them"
date: 2026-11-19
last_updated: 2026-12-24
category: best-practices
module: run-delivery
problem_type: best_practice
severity: medium
tags: [lead-own, regions, ownership, lanes, catalogue, journal-kinds]
applies_when: "A lead splits a shared text file between lanes with lead-own --region, or a story adds a journal kind, a command, a script or a test module"
---

# Grant line spans one line wider than the edit, and grant the registry-pinned tests with them

## Problem

A delivery with two lanes split eight shared files by line span. The lanes then asked for nine more grants before
their stories could hand off, and each request cost a round-trip to the lead. The extra grants came from two causes.

- **Boundary insertions.** A span is `[start, end)`, and an insertion must fall strictly inside it. A lane that
  inserts after a span's last line, or before its first, is refused, even when it was told to "replace the closing
  `},` with `},` and the new entry". Git's diff reads repeated `},` and `{` lines as an insertion one line past the
  edit. This happened at the end of a file (`main()` before `if __name__`), in the catalogue in
  `.agents/orchestration.json`, and before the first line of a sorted list in three profiles.
- **Registry-pinned tests.** Adding a kind, a command, a script or a test module changes tests that enumerate every
  one of them. The plan named none of them, and each showed up as a red test in the lane.

## Solution

When granting a span:

- Pass `--end` two past the last line the lane will touch, so the span holds the line after it and an insertion after
  that line is inside. Pass `--start` one before the first, when the lane inserts before it.
- For an entry the lane adds next to an existing one, grant the whole neighbouring entry plus the line after it.
- Once only one lane is still working in a file, grant the whole file instead of a span.
- After a base edit crosses a span, `review-prepare` refuses it ("a base edit intersects the span"). Revoke it and
  grant against the current base, or grant the whole file.
- When the story a carve was made for merges, its spans are released and no lane holds those lines. The lane the
  spans were carved from keeps claims at an older base, which may no longer map once the merge has moved the file.
  Restore that lane straight after the merge: `lead-own --carve PATH --base <base head> --give LANE:1-<lines+1>`
  gives it the whole file back in one write. A carve refuses when an existing span is ambiguous at the new base
  ("repeated lines make the span's mapping ambiguous"), so revoke each old span with `--revoke-region` at the base it
  was granted on, then grant the whole file at the current base.
- A lane whose branch was cut before that regrant can't run `review-prepare`, because its claim now sits at a commit
  outside its branch (`writer_not_owned`), and `base-merge` refuses before the story's first aligned round. Before
  round 1 nothing has been reviewed, so a plain `git merge origin/<base>` in the lane's checkout is the way through;
  after an aligned round, the lead authorizes the merge with `lead-authorize-base-merge` as usual.
- When a reviewed story has to carry its review across an authorized base merge, regrant its spans at the merge base
  of its reviewed head, not at the current base. Hand-off checks the carried review against that older commit, so a
  span granted at a newer base is refused ("the claim's base is outside the target base's history") even when the
  story's hunks are unchanged across the merge, and the lane then needs a verification round to hand off.
- A carve has one base, and it re-dates every lane's spans on the file to that base, not only the spans it gives.
  Carving a few lines out for one lane at the current base therefore moves the other lane's spans past its fork, and
  that lane's hand-off is refused (`writer_not_owned`, "the file changed since <fork> in <base>"), even when no
  base hunk since its fork touches its lines. Before carving a file another lane is mid-story in, check its fork
  (`git merge-base` of its branch and the base): carve at that fork when no base hunk since it falls in the spans
  you give, or wait for that story to land.
- When one lane's earlier story lands while its next story in the same file is under review, the landing re-dates the
  lane's spans to the landing commit. A base merge the lane already made at an older base then no longer maps, and
  neither `lead-authorize-base-merge` nor a regrant at the older base brings the review across (the regrant is
  refused because the landed story's own edits intersect it). The way through is a plain merge of the current base
  and one more review round. To avoid it, have the lane merge the base only after its earlier story has landed.

- `claims-check` reads only the committed change. A run whose head equals its merge base saw nothing, so read its
  head line before granting from its requests, and ask the lane to commit and run it again.
- An insertion at the edge of a span, beside a line another lane claims, can pass `claims-check` ("nothing more to
  claim") and still be refused by `review-prepare`. Grant the whole enclosing statement with `--around` instead, so
  the insertion falls inside the span. When the far side is another lane's, only a carve gives the line.
- In a Markdown file, `--around` on a table row names the whole table, because a row is part of one paragraph. With
  two lanes in one command table, that grant overlaps the other lane's row and is refused. Grant a row by its line
  numbers, `--start N --end N+1`. An insertion between two rows that different lanes hold can't be granted, so ask
  the lane to put its new row one row further on, beside its own lines.
- Fast-forward the lead checkout to the delivery base before a batch of grants or plan changes. `lead-plan` refuses
  while the lead checkout is behind its base, and `lead-own --story` refuses a story the stale checkout's plan doesn't
  hold yet. Output filtered for "granted" hides either refusal.

When a story does one of the following, grant these with its files:

- **Adds a journal kind:**
  - its row in `tests/test_journal_kinds.py`'s table;
  - the writer's row in `tests/test_journal_shape.py`;
  - its row in the guide's tracker table, which must list every kind in registry order;
  - `REFERENCED_KINDS` in `tests/test_run_event_emission_corpus.py`, if a skill's text names it;
  - for a "Needs you" kind, its row in `wait-words.json` and in `tests/test_waits.py`'s `given` table.
- **Adds a command that journals:** its writer row in `tests/test_journal_shape.py`.
- **Adds a script under a skill:**
  - the provenance listing in `provenance.lock.json`, which needs a listing grant;
  - each profile's `expectedFiles`, which must stay sorted;
  - the release-integration set in `tests/test_release_integration.py`.
- **Adds a test module:**
  - `CATALOGUE_MODULES` in `tests/test_own_deliveries.py`;
  - an entry in `.agents/orchestration.json`'s `selection.catalogue`.

  `CATALOGUE_IDS` sorts `CATALOGUE_MODULES`, so a module's place in that tuple doesn't matter. The binding's
  `selection.catalogue` test ids are sorted, so that entry goes at its sorted position.

`.agents/run-delivery.json`'s `planReach` holds these rules as data: for the journal kind registry, a new script under a
skill and a new test module. `lead-setup` notes, and `doctor --delivery` warns of, each of those files a story neither
names nor owns, so a plan can name them before its lanes start. The list above is the background; the binding is the
list to extend.

These registries can't be split between lanes by span. `CATALOGUE_MODULES`, the table in
`tests/test_journal_kinds.py` and the inventory in `tests/test_journal_shape.py` are each one multi-line Python literal.
In a Python file a span's edges must start a logical line, so a carve that gives one lane a line inside the literal is
refused ("the span cuts the statement"). Only one lane can hold such a file at a time, as a whole-file claim.

- In the plan, name one lane for each of these files, and the order in which the other lanes get it.
- Move it with `lead-own --move` as soon as the holder's story merges, and tell the next lane.
- Every other lane builds and gates its story meanwhile, keeping its one-line addition as it is. It reviews once it
  holds the file, because review preparation refuses a change to a file the lane doesn't hold.
- Assign the waiting lane its next story in the meantime, when that story doesn't touch the file.

## Why This Matters

In a later delivery with four lanes, five stories from lanes that didn't hold the file each added one word to
`CATALOGUE_MODULES` or one row to the journal tables. The file passed from lane to lane after each merge. Two finished
stories waited hours, with every other gate green, for a single line each.

A refused hand-off or a red registry test costs a lane a turn, and the lead another grant. With spans planned one line
wide and the pinned tests granted up front, the lanes in that delivery would have needed none of the nine extra
grants. A registry table that can't be edited in the lane also tempts a lane to delete the failing assertion, which
the repository forbids.

## Prevention

- In the plan, list the registry-pinned tests beside each story that adds a kind, a command, a script or a test
  module.
- `lead-assign` warns about files that often change with the story's files. Read its list before the lane starts, and
  grant from it.
- Count the stories that add a test module or a journal field. When more than one lane does, give those registry files
  to one lane in the plan, or sequence the stories so the moves are planned rather than discovered.

## Examples

- Two lanes both added a kind. One took the span after `blocker.recorded`, and the other the `finish.met` entry. Both
  then needed spans in the `types` section, because a field's type is named in `types` and can't go inline in the
  kind's entry.
- One lane put `run_delivery_gaps` before `run_delivery_pr_review` in `CATALOGUE_MODULES`. Its catalogue entry then
  had to move from before the `hooks` entry to just before `tests.test_run_delivery_pr_review`.
- A lane held `profiles/*` and `catalog.json` whole, and a second lane needed one `expectedFiles` line in three
  profiles and one catalog sentence. A region can't sit beside a whole-file claim on the same path, so the lead
  revoked the `profiles/*` pattern, granted the untouched profiles back whole, and split each of the three into the
  first lane's lines before and after and the second lane's two lines. That was safe only once the first lane's queued
  story had merged, because the queue checks ownership again when it syncs. Splitting at assignment would have saved
  the wait.
- A lane's span granted at one base needed a carry after the base moved, and then a grant for two more lines: the new catalogue
  entry's diff also touched the closing lines of the entry above it. Grant the neighbouring entry's closing lines with
  the span from the start.

- In a two-lane delivery, a second lane held carved spans of `run_delivery.py`, `SKILL.md`, the lane brief template and
  `tests/test_run_delivery.py` for two stories. Each time one merged, the first lane's next candidate was stopped or
  refused: once by the queue ("repeated lines make the span's mapping ambiguous", so the carve refused and four spans
  had to be revoked one by one), and once before review, where the lane plain-merged the base before round 1. A
  whole-file regrant right after each merge would have spared both stops.

## Related

- `skills/run-delivery/SKILL.md`, "Lane ownership".
- `best-practices/a-listing-stop-is-cleared-by-ownership-not-a-base-merge-2026-11-16.md`.
