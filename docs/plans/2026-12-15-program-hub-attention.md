---
title: A program hub that gives each line one state and lists only what needs the operator - Plan
type: feat
date: 2026-12-15
reviewSlug: program-hub-attention
status: draft
execution_posture: test-first
---

# A program hub that gives each line one state and lists only what needs the operator - Plan

## Outcome

The program hub tells the operator, at a glance, which lines need a decision only they can make and whom every
waiting line waits on:

- Each line has exactly one state. A closed line is final: no need, no wait and no health mark.
- "Needs you" holds only items addressed to the operator. The lead's own housekeeping, such as a wake it hasn't
  read, shows as a faint health mark after the line's key. It never reaches the operator's list.
- A line whose work is all held on a named party reads "Waiting on Finance", not "Running". Stale and quiet are marks,
  never states.
- Above the lines, an attention list gives every operator decision, then one row per named party, longest wait first.
- The record feeds this honestly. A held story names its party. A lane that will never act and the lead's own suite
  run put nothing on Needs you, and a load signal the lead has seen stops waking it. Every Needs you kind the docs
  name is one the supervisor emits.

This answers epic V26-4220. Its stories are V26-4219, V26-4221, V26-4079, V26-4089 (with V26-4088), V26-4222 (with
V26-3594's waiting findings), V26-4205, V26-3952 and V26-4005. V26-4221 also takes V26-4081. The facts below were
read from main at `5c033977`. PS is `skills/delivery-views/scripts/program_state.py`, PV is
`skills/delivery-views/scripts/program.py`, PJ is `skills/delivery-views/assets/program.js`, RD is
`skills/run-delivery/scripts/run_delivery.py` and DS is `skills/orchestrate-work/scripts/delivery_state.py`.

## Scope

In scope:

1. PS's line model: the states, health marks, operator-only needs, named waits and the program's attention list
   (V26-4219).
2. PV, `program.schema.json`, `hosted-program-snapshot.schema.json` and the hosted viewer's program store and
   ingestion, so the hub's new shape publishes and is accepted (V26-4219).
3. The hub page, local and hosted: the attention list, one phrase per line, health marks, folded closed lines and
   the stories count (V26-4221, with V26-4081's re-read test).
4. A member whose record folder is gone keeps its built line (V26-4079).
5. The schema and validator parity for a line's release (V26-4089, V26-4088).
6. `lead-hold --on PARTY` and the state tool's holds naming their party. Also V26-3594's waiting findings, confirmed
   or pinned (V26-4222).
7. `listener_needed` leaves out a spent lane (V26-4205).
8. `lead-wait --seen-pressure=load` stays quiet on a seen load signal. A `lead-suite` run journals no blocker for its
   own checkout (V26-3952).
9. A corpus check ties each Needs you kind the docs name to a producer (V26-4005).

Out of scope:

- The delivery live view's own "Needs you" list and its wording. The hub changes only what it reads from a member's
  list.
- A party roster or directory. A party is the text the record holds.
- Inferring a wait from silence, from a lead not listening or from a quiet lane.
- V26-3594's findings other than the three named in V26-4222.
- The program hub's hosting, watcher and folder resolution (V26-4083, V26-4095, V26-4096) and the Go to rows
  (V26-4085, V26-4086, V26-4093).

## How it works today

- **States and flags.** PS `line_state` returns Running for any record that hasn't closed, else On main, In QA,
  Ended or Closed, else the plan-side Ready, Planning or Proposed. `line_flags` adds Needs you, Waiting, Quiet and
  Out of date. The flags are computed for closed lines too, so a closed member whose last hosted cut carried a need
  shows "Needs you".
- **Needs you.** PS `record_facts` keeps every item of the member's `needs-you.json` as words, whoever it is for.
  Each item already carries `kind` and `who`: `operator` for `question` and `drafts`, and `lead` for everything else,
  including `listener` (the lead isn't listening, or hasn't read its wakes). The hosted cut keeps `kind` and `who`
  (`render.NEED_FACTS`).
- **Waiting.** PS `held_on` names each lane `blocked` or `waiting` on something other than one of its own stories,
  and "a blocker" for a blocked lane that names nobody. Story holds (`story.held`, from `lead-hold`) carry only free
  text. `line_flags` sets Waiting for a candidate in the queue, an open ship pull request or a held lane.
- **The program.** PS `program_state` writes a headline sentence: the first line needing you, else the line furthest
  along, and so on. PJ draws the headline, a map, and a Lines list whose rows carry a state and a second row of flags.
- **A member that can't be read.** PV treats an unreadable member record as `record_facts({}, ...)`, which reads as
  Running and Out of date.
- **Record-side noise.** RD `listener_needed` lists every lane not idle or done, including a spent lane
  (`spent_assignment`, which only `close_holds` applies). `lead-suite`'s checkout stops `serve`, and the supervisor
  journals `blocker.recorded` for it. DS `wait` re-wakes on a seen load signal once the journal moves.

## Finish line

All of the following hold at the integration base's head when it merges into `main`.

1. A closed member's line is Closed, Ended, In QA or On main, with no need, wait or health mark, whatever its last cut
   carried. An open ship pull request is the one thing a closed line still adds: an attention-list row asking the
   operator to merge it.
2. A running member with no story building, in review or merging, and with a story or lane held on a named party,
   reads "Waiting on <party>" and is listed under that party in the attention list.
3. Only items addressed to the operator are a line's needs and reach the attention list. The lead not listening shows
   only as the "lead not listening" mark.
4. The hub page shows the attention list (every operator decision, then at most 5 parties and "N more people"), one
   phrase per line, health marks, folded closed lines and one stories count, with no headline sentence. Clicking a row highlights its lines.
   This works flat and grouped, and is tested with 30 lines and 10 parties.
5. The hosted viewer accepts and draws the new hub shape, and its typecheck and program tests pass.
6. A member whose folder can no longer be read keeps its built line.
7. `lead-hold --on` names a hold's party, and the record-side fixes hold: no listener for a spent lane, no wake for a
   seen load signal, no blocker for the lead's own suite run, and a check ties documented Needs you kinds to their
   producers.
8. Every story merged with its lenses aligned. Catalog, profiles and provenance are refreshed. The full suite passes
   on macOS with Python 3.11 inside `tests/suite-budget.json`, with no number in the budget raised.
9. A release carrying the epic is cut, published and applied in this repository, and the hosted viewer is deployed
   from it.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4219, V26-4221, V26-4079, V26-4089 | `skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/program.py`, `skills/delivery-views/scripts/render.py`, `skills/delivery-views/scripts/public_projection.py`, `skills/delivery-views/assets/program.js`, `skills/delivery-views/assets/program.css`, `skills/delivery-views/references/program.schema.json`, `skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/delivery-views/SKILL.md`, `hosted/delivery-viewer/src/program-store.ts`, `hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/test/program-store.test.ts`, `hosted/delivery-viewer/test/program-ingestion.test.ts`, `hosted/delivery-viewer/test/browser/program-hub.spec.ts`, `tests/test_program_state.py`, `tests/test_program_view.py`, `tests/test_program_hub_docs.py`, `tests/delivery_views_page/program-page.test.mjs`, `tests/delivery_views_page/program-fixtures.mjs`, `tests/delivery_views_page/program-crumb.test.mjs`, `tests/fixtures/delivery-views/hosted/program/` |
| 1 | 2 | V26-4222, V26-4205, V26-3952, V26-4005 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/SKILL.md`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/references/wait-words.json`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery_hooks.py`, `tests/test_lead_wait.py`, `tests/test_waits.py`, `tests/test_orchestration_state.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_journal_shape.py`, `tests/test_needs_kinds_docs.py`, `tests/test_own_deliveries.py`, `catalog.json`, `profiles/` |

Each lane's stories run in turn, since each edits the same files as the one before it. The two lanes touch disjoint
files except two:

- `skills/run-delivery/SKILL.md`: lane 1 holds a region, the `## Program hubs` section, for V26-4079's sentence about
  an unreadable member.
- RD's program-view functions, `program_member_facts` through the hub's build call: lane 1 holds a region there if
  V26-4219 or V26-4079 needs one.

The lead grants these regions with `--around` when the lane asks. `provenance.lock.json` is a declared shared
output.

## Stories

### V26-4219. Give each program hub line one state, keep health marks apart, and list what needs the operator

Lane 1, tier 1, not blocked. Test-first. Files: PS, PV, `skills/delivery-views/scripts/render.py`,
`skills/delivery-views/scripts/public_projection.py`, `program.schema.json`,
`hosted-program-snapshot.schema.json`, `hosted/delivery-viewer/src/program-store.ts`,
`hosted/delivery-viewer/test/program-store.test.ts`, `hosted/delivery-viewer/test/program-ingestion.test.ts`,
`tests/test_program_state.py`, `tests/test_program_view.py` and `skills/delivery-views/SKILL.md`.

Decisions:

1. **A line's state, the first that holds.** Closed-family first: Ended, In QA, On main or Closed for a record that
   closed, as today. Then, for a running record: Needs you (an operator item), Waiting (no story building, in review or
   merging, and at least one named hold), Merging (a queue item in flight and not pending), In review (a lane
   `reviewing`, a planned story at `review`, or a hand-off pending the lead), Building (a lane `working`, or a planned
   story at `building`), else Idle. Then the plan-side Ready, Planning or Proposed, which the page words as
   "Not planned". "Running" is no longer a line state, and a program with any line whose record hasn't closed is
   still Underway, as Running made it before. Drafting and Releasing keep their rules. Why:
   one word per line, and the words the operator reads say what is happening, not just that something is.
2. **Needs you is the operator's.** `record_facts` keeps the items whose `who` is `operator` as the line's needs, each
   with its words, kind and `since`. Items for the lead or a lane are not needs on the hub. An item without `who`, from
   an older cut, counts as the lead's. Why: the item's audience is already recorded, so the hub reads it rather than
   guessing by kind.
3. **Health marks.** A line's `marks` is a list of `{kind, since?}`, with kinds `listener` (an item of kind `listener`
   is on its list), `stale` (the hub's copy is over an hour behind: a live record whose list wasn't rewritten for over
   an hour, or a hosted copy last read over an hour ago) and `quiet` (no journal entry for 6 hours, and the line waits
   on nobody). A closed line has none. Marks never change the state, and never reach the attention list.
4. **Named waits.** `record_facts` gives `waits`: one `{party, since}` per named party, earliest `since` kept. A party
   comes from a lane `waiting` or `blocked` whose `waitingOn` isn't one of the delivery's own stories, nor one of its
   lane ids, nor `lead`, nor a name RD's `OPERATOR_NAMES` holds (the operator's wait is a Needs you item), nor empty,
   with its `since`. It also comes from a standing `story.held` whose data names `on` (V26-4222's shape), at
   that entry's time. An unnamed blocked lane names no party. Why: a wait is only what the record says, never inferred.
   `waitingOn` in program.json becomes the line's parties, in `since` order.
5. **The attention list.** program.json's `program` gains `closed: [n, m]` and `attention`:
   `{"needs": [{"rows", "text", "kind", "since"}], "waiting": [{"party", "rows", "since"}]}`. Needs come in line order,
   every one. Waiting rows are grouped by party across lines, longest wait first, all of them, bounded by the schema's
   maximum. The page does the capping. A closed line contributes nothing from its record. Its open ship pull request
   (`release.waiting`) adds one `attention.needs` row of kind `shipPullRequest`, "Merge its ship pull request", since
   merging it is the operator's call. `headline` and `note` stay in the document for older readers, and the page stops
   drawing them. A line's `flags` and `asks` are retired: the schema makes them optional, new documents omit them, and
   PV's validator rules keyed on `flags` go with them, including the one tying an open ship pull request to the
   Waiting flag. `waitingOn` is allowed on any line that isn't closed, such as a Building line with a held party.
6. **The page's refresh and the hosted projection.** `render.refreshed_program`, which re-reads each member on every
   local page load, recomputes `marks`, `attention` and `closed` with the line states, from the same PS functions.
   `public_projection.project_program`, which builds the hosted cut, carries `marks`, `closed` and `attention`.
7. **Schemas and the viewer.** `program.schema.json`, PV's validator and `hosted-program-snapshot.schema.json` take the
   new fields and the state list. `program-store.ts` accepts them. Every reader of a line's state that grep finds
   (`program-crumb`, `program-cut`, `snapshot.py`, the hosted projection) is checked and updated. A cut from an older generation, without
   `attention`, `marks` or `closed`, is still accepted and drawn with an empty attention list. Why: a hub published by
   an older watcher must not go blank after the viewer is redeployed.

Done when:

1. A closed member's line has no needs, waits or marks, even when its last cut's list carried an operator item and a
   listener item.
2. A running member whose stories are all handed off and merged or held, with a lane waiting on "Finance", is
   Waiting, has `waitingOn: ["Finance"]` and is under Finance in `attention.waiting`.
3. A listener item gives the `listener` mark and no need. A `question` item gives Needs you and an `attention.needs`
   row.
4. A live record with a journal entry 7 hours old and no wait has the `quiet` mark. One waiting on a party doesn't.
5. program.json validates against its schema, and the hosted viewer accepts both the new cut and an older one.

Test scenarios, in `tests/test_program_state.py` and `tests/test_program_view.py` on their fixtures:

- Every state from a hand-made record: a queue item checking (Merging), a lane reviewing (In review), a lane working
  (Building), all lanes idle with nothing held (Idle), and a lane waiting on a party with nothing active (Waiting).
- A record with both a working lane and a held party: Building, and the party is still listed in the attention list.
- A closed record whose `needs-you.json` still says `running: true` with a question: Closed, no needs.
- Ten parties across thirty lines: `attention.waiting` holds one row per party, longest first, with its rows.
- An item of kind `question` with no `who`: no need. An item of an unusual kind with `who: operator`: a need.
- `record_facts`'s whole dict, as `test_program_state` compares it, updated for the new members.
- **Order, one row per adjacent pair, on a record where both hold:** an operator item and a held party give Needs
  you; a queue item in flight and a lane `reviewing` give Merging; a lane `reviewing` and a lane `working` give In
  review; a held party and a queue item in flight give Merging; a held party and a lane `reviewing` give In review. A
  pending queue item with nothing else active gives Idle.
- **Where a party comes from:** a standing `story.held` with `on: "Legal"` and no held lane gives Waiting with
  `waitingOn: ["Legal"]`. The same hold, then released, gives no party. A lane waiting on `lead`, a lane waiting on one
  of the delivery's own stories, and a `blocked` lane with no `waitingOn` each give no party and no Waiting. A party held
  by a lane and by a story hold at different times keeps the earlier `since`.
- **Marks:** a live list rewritten 61 minutes ago gives `stale`, and 59 minutes ago doesn't. A hosted copy last read
  over an hour ago gives `stale`. A journal entry 5 hours old with no wait gives no `quiet`. A closed record with a
  lane waiting on a party, a 7-hour-old journal and a list over an hour old has no waits and no marks, and adds
  nothing to `attention`.
- **The program:** two closed lines of five give `closed: [2, 5]`, and needs on rows 3 and 1 come out in line order.
- **A ship pull request:** a closed line whose release is waiting is Closed with no needs or marks, and adds one
  `shipPullRequest` row to `attention.needs`.
- **Parties left out:** a lane blocked on `operator` and a lane waiting on another lane's id give no party.
- **The refresh and the projection:** `refreshed_program` on a record that changes from working to waiting moves the
  line to Waiting and its party into `attention`. `project_program` keeps `marks`, `closed` and `attention`.
- **The validator's `waitingOn` rule:** the rows at `tests/test_program_view.py` that pin today's flag rules are
  replaced by two contract rows: a Closed (or Ended, In QA, On main) line carrying `waitingOn: ["Finance"]` is refused at
  that line's `waitingOn`, and a Building line carrying it validates.
- **The older cut:** the hosted viewer's "older one" row uses
  `tests/fixtures/delivery-views/hosted/program/valid-cross-repository.json`, whose line state is `Running`.

### V26-4221. Program hub page: an attention list of decisions and named waits, one phrase per line, closed lines folded

Lane 1, tier 1, after V26-4219. Test-first. Files: PJ, `skills/delivery-views/assets/program.css`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/test/browser/program-hub.spec.ts`,
`tests/delivery_views_page/program-page.test.mjs`, `tests/delivery_views_page/program-fixtures.mjs`,
`tests/test_program_hub_docs.py` and `skills/delivery-views/SKILL.md`.

Decisions:

1. **Header.** An "N of M closed" eyebrow from `program.closed`, then the program title. The headline sentence is
   gone.
2. **Attention list, above Lines.** Needs you rows first, every one. Then Waiting on rows, at most 5, then
   "N more people" as one row that expands to show them. Each row shows up to 3 line chips (the number, in the line's
   colour), then "+N", and the age from `since`.
3. **Focus.** Clicking a row marks its lines highlighted and fades the rest. When one of its lines sits in a closed
   fold (a closed line's ship pull request row), the fold opens. Clicking the same row again clears it. The
   focus is the page's own state, kept across re-reads while its rows still exist.
4. **Lines.** One phrase per state ("Waiting on Finance", "Waiting on 2 people", "Merging", "In review", "Building",
   "Idle", "Closed", ...), with no second row. Health marks follow the key as faint words: "lead not listening",
   "stale since HH:MM", "quiet N h". The stories column shows ticks and one count: "3 of 5", "5 merged" when closed,
   or "after 4, 9" for a line not started that depends on others.
5. **Folding.** Within each plan group, or across the list when there are no groups, two or more closed lines fold
   into one row: "4 closed · 1, 4, 5, 7 · show". One closed line stays a line.
6. **Colours.** Lane colours repeat every 6 lines. The number identifies a line.
7. **V26-4081.** The re-read comparison includes the program-lines block, and a test changes only that block and
   sees the hub redrawn.

Done when:

1. The page shows the attention list from program.json: every Needs you row, then at most 5 party rows and
   "N more people".
2. Clicking a row highlights its lines, opens a fold that holds one, and a second click clears.
3. Each line shows one phrase for its state, its health marks as faint words, and one stories count.
4. Closed lines fold within each group, and in the flat list when there are no groups.
5. A re-read that changes only the program-lines block redraws the hub.
6. Page tests cover 30 lines and 10 parties, grouped and flat, and the hosted viewer's typecheck and program-hub spec
   pass.

Test scenarios, in `program-page.test.mjs` on `program-fixtures.mjs`:

- A 30-line, 10-party fixture with every state and mark, grouped: 5 party rows and "5 more people", and folds per
  group.
- The same fixture flat: one fold.
- Clicking a party row: its lines carry the highlight and the others fade. A second click clears both.
- A ship pull request row for a line inside a fold: clicking it opens the fold.
- A cut without `attention` (an older generation): no attention list, and the lines draw.
- The re-read with only the program-lines block changed.
- A group holding one closed line draws it as a line, not a fold.
- A party row on 5 lines shows 3 chips and "+2".
- A closed line reads "N merged", a started line "k of n", and an unstarted line that depends on others "after a, b".
- The eyebrow's numbers equal `program.closed`.
- Clicking "N more people" shows the remaining parties.
- A focused row stays focused after a re-read that keeps the row.
- The page holds no text from `program.headline`.

### V26-4079. Keep a member's built line when its record folder can no longer be read

Lane 1, tier 1, after V26-4221. Test-first. Files: PV, `skills/delivery-views/scripts/render.py`,
`tests/test_program_view.py`, `tests/test_delivery_views_render.py` and a region of `skills/run-delivery/SKILL.md`'s
`## Program hubs` section.

Decisions:

1. **A member that can't be read keeps its last built line.** The trigger is a member whose line in the previous
   `program.json` was found as `record` or `archive`, and that now finds neither (RD's `program_found`, the `find`
   callback PV's `build` takes, falls to preview, plan or none), or whose facts are None. Then PV takes the line from
   the previous `program.json` for that key. `render.refreshed_program`'s fallback for an unreadable folder does the
   same, keeping the built line rather than reading an empty record. A kept line that isn't closed
   gets the `stale` mark (since when it was built). A kept closed line stays final, with no marks, as every closed line
   is. With no previous line, it falls back to the plan-side state with the `stale` mark, never Running. Why: a folder
   cleaned after close is not a delivery under way.
2. The run-delivery page's sentence "its line reads Running and Out of date" changes to say this.

Done when:

1. A member whose folder was removed after a build keeps that build's state and stops. A kept closed line has no
   marks, and a kept line that isn't closed has the `stale` mark.
2. With no earlier build, it shows its plan-side state with the `stale` mark.
3. The run-delivery page says so, and `tests/test_program_hub_docs.py` pins the sentence.

Test scenarios: build a program with a closed member, delete its archive folder and build again (marks `[]`). Do the
same with a running member (marks `stale`). Build first with an unreadable `state.json`. A local page load after the
folder is gone draws the kept line. A member found as `plan` (Proposed) whose plan then reads Ready, still with no
record or archive, is Ready with no marks on the next build: only a line once found as `record` or `archive` is kept.

### V26-4089. Pin program.json's schema and validator on a line's release

Lane 1, tier 1, after V26-4079 and after lane 2's V26-4222. Test-first. Files: `tests/test_program_view.py`,
`tests/test_program_state.py`, and PV only if a test finds a disagreement.

Decisions:

1. Extend the schema parity test to the line's `release` sub-object: its required keys and its `state` enum,
   including null (V26-4089).
2. Add a contract row: the validator refuses an In QA release with a null or empty branch (V26-4088).
3. **The two lanes' seam.** Once V26-4222 has merged, add one row to `tests/test_program_state.py` that journals a hold
   on a fixture record by running RD's own `lead-hold KEY --text T --on Finance` against it (or the data builder
   `lead_hold` itself calls, never a copied constant), and asserts `record_facts` names Finance among its waits. Why: each lane tests only
   its own side of `story.held`'s `on`.

Done when:

1. The parity test fails when the schema and `program.validate` disagree on `release`.
2. A mutant accepting `branch is None` for In QA fails a contract row.
3. A hold journalled with `lead-hold`'s own data for `--on Finance` makes `record_facts` name Finance.

### V26-4222. Name whom a held story or lane waits on, and pin the waits the program hub reads

Lane 2, tier 1, not blocked. Test-first. Files: RD, DS, `skills/orchestrate-work/references/journal-kinds.json`,
`tests/fixtures/journal-kinds/vectors.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`tests/test_run_delivery.py`, `tests/test_waits.py` and `tests/test_orchestration_state.py`.

Decisions:

1. **`lead-hold KEY --text T --on PARTY`.** `on` is optional, one line of at most 120 characters, and goes into
   `story.held`'s data as `on`. The registry gives `story.held` an optional `on` fact. Its vectors and the guide's
   paragraph on holds say so.
2. **DS `_holds`** returns each standing hold with its `on` when it has one. The delivery views keep their words for a
   hold; only the program hub names its party.
3. **V26-3594's three findings.** V26-3552 r1-1 and V26-3426 r1-2 are refused on main today (`lead_hold`'s started
   check, and `focus`'s `_landed_subjects` check). Pin each refusal with a test that fails on its mutant, where none
   does. For V26-3426 r1-1, a lane that set `waiting` on its own handed story rests on landing
   (`lane_rows_after`): pin it the same way. Record each finding's outcome in the hand-off, for the lead to post on
   V26-3594.

Done when:

1. `lead-hold KEY --text T --on Finance` journals `story.held` with `on: "Finance"`. Without `--on` the entry is as
   today. A 120-character party is taken, and a 121-character one, or one holding a newline, is refused with nothing
   written.
2. `_holds` gives each standing hold's party.
3. Each of the three findings is pinned by a test that fails on its mutant, or recorded as already pinned with the
   test's name.

### V26-4205. Ask nothing of a lane seeded assigned whose stories are all closed

Lane 2, tier 1, after V26-4222. Test-first. Files: RD, `tests/test_run_delivery_supervisor.py`,
`tests/test_run_delivery_hooks.py` and `tests/test_run_delivery.py`.

As its ticket says. `listener_needed` takes the removed subjects and leaves out a lane `spent_assignment` judges
spent, as `close_holds` does. The settled and merged clauses of `spent_assignment` each get a case.

### V26-3952. Stop waking the lead for load it has seen, and for its own suite run's checkout

Lane 2, tier 1, after V26-4205. Test-first. Files: DS, RD, `skills/orchestrate-work/references/wait-words.json`,
`tests/test_lead_wait.py`, `tests/test_waits.py` and `tests/test_run_delivery_supervisor.py`.

Decisions:

1. **A seen load signal stays seen.** DS `wait` with `--seen-pressure=load` wakes on load only when the signal has
   cleared and come back since the wait started. New journal entries wake it by their own kinds, not as load.
2. **The lead's suite run is no blocker.** The supervisor tells a `lead-suite` checkout under the work folder, which
   `lead-suite` marks as its own, from any other checkout that stops `serve`. For the suite's checkout it journals no
   `blocker.recorded`. Needs you shows a `suiteRunning` item for the lead (`who: lead`, not holding), and the item
   clears when the run ends. Why: a healthy run is not blocked work, and the lead shouldn't resolve it by hand.
3. A new Needs you kind needs its template in `wait-words.json`, a `tests/test_waits.py` given entry and a
   `NEED_SCOPES` row (`queue`).

Done when:

1. `lead-wait --seen-pressure=load`, with load staying high and new journal entries arriving, wakes only on those
   entries' kinds, not on load. Load that clears and returns wakes it.
2. A `lead-suite` run journals no `blocker.recorded` for its own checkout. Needs you shows the run while it runs,
   and nothing once it ends.
3. A checkout under the work folder without `lead-suite`'s mark that stops `serve` still journals one
   `blocker.recorded`, and a marked checkout left behind after its run ends is handled as any other checkout.

### V26-4005. Pin that every Needs you kind a standing doc names is one the supervisor emits

Lane 2, tier 1, after V26-3952. Test-first. Files: `tests/test_needs_kinds_docs.py` (new) and
`tests/test_own_deliveries.py`. Also `catalog.json`, `profiles/` and the test catalogue files the binding's
`planReach` names for a new test module.

As its ticket says. The check runs after V26-3952, so its corpus includes `suiteRunning`. It reads producers from
RD's and `tracker_publisher.py`'s source, never from the docs. It asserts the documented set is non-empty and
includes `question`, `drafts`, `listener` and `suiteRunning`. One row runs the check's function on a corpus with a
planted kind no producer emits, and asserts it names that kind and its document.

### V26-4223. Don't show a ticket summary that ends in a lead-in to a list

Lane 1, tier 1, after V26-4089. Added mid-delivery: The operator saw V26-4219's story card show a summary that stopped at a colon, and asked for the gap to join this epic.

## Shared resources

- **`skills/run-delivery/SKILL.md`.** Lane 2's, except the `## Program hubs` section, which the lead grants lane 1
  as a region (`--around "## Program hubs"`) when V26-4079 starts.
- **RD.** Lane 2's. If V26-4219 or V26-4079 needs RD's program-view functions, the lead grants lane 1 a region there
  by anchor.
- **`provenance.lock.json`.** A shared output: each story refreshes its digests, and a conflict confined to it is
  settled by the writer.
- **`catalog.json` and `profiles/`.** Lane 2's. Lane 1 changes no catalog entry. If a delivery-views output listing
  changes, it asks the lead.
- **The hosted viewer.** Lane 1 only. Its tests run in the lane through `npm` in `hosted/delivery-viewer`. Nothing
  is deployed until the release.
- **The machine.** Module runs and the full suite claim slots through `gate` and `lead-suite`.

## Record shape and release

- **Record fields:** none. **Journal kinds:** none added. `story.held` gains an optional `on` fact (V26-4222).
- **Needs you kinds:** one, `suiteRunning` (V26-3952).
- **program.json:** new line states and `marks`, and `program.closed` and `program.attention`. `Proposed` stays the
  data value, and the page words it "Not planned". The hosted hub cut's shape changes the same way, and the viewer accepts both shapes.
- **Release:** minor. The hosted viewer must be redeployed before a watcher on the new generation publishes a hub,
  since an older viewer refuses the new cut. The release goes out as a candidate first: it is applied here, the
  viewer is redeployed from it, and the hub is checked. Then the final is tagged on the same commit, published and
  applied.

## Sensors

- **V26-4219:** `tests.test_program_state`, `tests.test_program_view`, `tests.test_program_hub_docs`,
  `tests.test_delivery_views_render`, `tests.test_delivery_views_hosted_projection`, `tests.test_delivery_views_hosted`, `tests.test_delivery_views_snapshots`, `tests.test_run_delivery_hosted`, and the
  hosted viewer's `npm run typecheck` and `npx vitest run test/program-store.test.ts test/program-ingestion.test.ts`.
- **V26-4221:** `tests.test_delivery_views_page`, `tests.test_program_hub_docs`, and the hosted viewer's typecheck
  and its program-hub browser spec.
- **V26-4079 and V26-4089:** `tests.test_program_view`, `tests.test_program_state`, `tests.test_delivery_views_render`
  and `tests.test_program_hub_docs`.
- **V26-4222:** `tests.test_run_delivery`, `tests.test_waits`, `tests.test_orchestration_state`,
  `tests.test_journal_kinds` and `tests.test_journal_shape`.
- **V26-4205:** `tests.test_run_delivery_supervisor`, `tests.test_run_delivery_hooks` and `tests.test_lead_wait`.
- **V26-3952:** `tests.test_lead_wait`, `tests.test_waits` and `tests.test_run_delivery_supervisor`.
- **V26-4005:** the new module, `tests.test_own_deliveries` and `tests.test_registry`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, `tests.test_registry` and `tests.test_linear_qualification`. Each lane greps `tests/` and
  `hosted/delivery-viewer/test/` for every changed symbol, and runs every module that hits.
- **The epic, on the integration candidate:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json`, on macOS with Python 3.11, through `lead-suite`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised. The program cases are pure functions
over hand-made records. The page cases run in the existing jsdom lane. V26-4205's and V26-3952's cases reuse their
classes' fixtures, and V26-4005's check reads files only. If the candidate's run goes over, the lane that added most
makes its cases cheaper before the epic closes.

## Tracker changes before setup

Each story's ticket carries the ticket template's eight sections, with Acceptance Criteria matching this plan's
"Done when" before `lead-setup`.

## Approval handoffs

1. The operator approved this epic's scope and finish line, and granted the lead every judgement call to land it
   (2026-12-15). That covers the plan approval, the delivery base (its own integration branch), lane authority,
   the integration merge into `main`, the release candidate and its final, and the viewer deploy.
2. The lead records each such call with `lead-decide`.

## Risks

- **The viewer and the generation move together.** A watcher on the new generation publishing to an old viewer is
  refused. The release order above avoids it. Until the viewer is redeployed, the hub's hosted page keeps its last
  accepted cut.
- **A state change reaches old readers.** "Running" stops being a line state.
  Anything else that reads program.json's states (the crumb, `program-cut`) is found by grep and updated in V26-4219.
- **Fixtures with exact dicts.** `tests.test_program_state` compares `record_facts`'s whole dict, so V26-4219 updates
  it in the same change.
- **Two lanes, one SKILL.md.** The region grant keeps V26-4079's sentence apart from lane 2's command rows.
