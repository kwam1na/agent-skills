---
title: A program hub that lists every delivery under a plan - Plan
type: feature
date: 2026-12-03
topic: program-hub
reviewSlug: program-hub
execution: code
status: draft
---

# A program hub that lists every delivery under a plan - Plan

## Goal

An operator running a program (one plan delivered as several epics, each its own delivery) has one page that shows
every delivery under that plan and takes them to any of them. The page builds on the live view: each epic is a line
on one network map, its shape says where it is, colour appears only on what is wrong, and a sentence at the top says
where the whole program stands. It runs locally and on the hosted viewer. Every delivery in a program links up to the
hub and across to its neighbours.

`PH-n` keys are placeholders until the Linear epic and its stories exist.

## The worked example

The eshyft-admin-dashboard "Admin data layer" program: `docs/plans/admin-data-layer/plan.md` with four epics.
SHFT-7683, SHFT-7691 and SHFT-7750 are closed, archived and merged into dev-alt-8 for QA through their ship pull
requests. SHFT-7807 is planned, its review aligned, and its tickets filed, but it is not set up. Each epic's
integration branch was cut from the one before it: `integration-SHFT-7691` from `ship/SHFT-7683-main`,
`integration-SHFT-7750` from `integration-SHFT-7691`, and SHFT-7807's from `integration-SHFT-7750`. The operator's
design canvas "Program hub directions" holds direction A (the network), its state sheet and its scenario boards; the
parts this plan relies on are written out below (States, Scenario tables), so nothing depends on the canvas.

## Decisions recorded here

The operator chose 1 to 4 on 2026-12-03. 5 and 6 follow from them and are recorded for review.

1. **The program plan is the source.** A program is a `plan.md` whose `## Epics` table names each epic. Nothing new
   is recorded on deliveries.
2. **Local and hosted from the start.** The hub is a page on the local live view server and on the hosted viewer.
3. **Release states are in.** In QA and On main come from each epic's ship pull requests.
4. **Up and across is in.** Each member delivery's live view links up to the hub and steps to its neighbours, and Go to
   lists the program's deliveries.
5. **Closed members gain the back-link only when the operator asks.** A closed member's hosted page is terminal and
   its watcher has stopped. `program-view --publish --resume-members` resumes each archived member's hosted identity
   from its archive, as `hosted-retry --archive --resume` does, and publishes one cut that adds only the program link.
   Without the flag, archived members' pages stay as they are and the command names them.
6. **A line's cut point comes from git.** No record says where an integration branch was cut from, and decision 1
   rules out adding it, so the builder reads it from branch ancestry (Line states, Stacking).

## Scope

### The program model (PH-1)

- **Program plan format.** `plan-work` gains "Plan format for a program": a `## Epics` table with the columns `#`,
  `Epic`, `Scope` and `Depends on`. `Epic` holds `[KEY](plan-file.md): Title` once the epic has a key, or the title
  alone while it has none. `Depends on` holds row numbers, or `none`.
- **Which tree it reads.** `program-view --plan <path>` reads the program plan, and each member's plan file and review
  record, from the working tree that holds `<path>`. The hub's watcher re-reads the same path. A plan file named in
  the table but absent from that tree counts as absent.
- **Membership.** A delivery is a member when both hold: the table names its key, and its plan file sits in the
  program plan's folder. A delivery named by two program plans belongs to neither: `program-view` refuses each of
  them, naming both plans, and the delivery's live view shows no crumb.
- **Finding each member,** first match wins: the live record (the delivery's state directory), then the run-delivery
  archive (`~/.local/share/run-delivery/archive/<repo>/<key>/latest`), then the plan preview
  (`.orchestration/plan-preview/<reviewSlug>/`), then the plan file alone.
- **`program-view --plan <path>`** builds the hub's document (`program.json`), like `plan-view` builds a plan's, and
  prints the local and hosted links. A program plan given to `plan-view` keeps producing today's output.

Scenarios:

- A plan in the folder whose key the table does not name: not a member, no crumb, not in Go to.
- A key in the table whose plan sits outside the folder: not a member.
- A title-only row: Proposed. A row whose plan exists with an aligned review record and no record or archive: Ready.
- A delivery named by two program plans: both builds refuse, naming both plans; the delivery shows no crumb.
- A member with both a live record and an archive: the live record wins. One with an archive and a preview: the
  archive wins.
- `plan-view` given the program plan: today's output, unchanged.

### Line states and the program's state (PH-2)

**A line's state,** read only from what PH-1 found:

| State | Holds when |
| --- | --- |
| Proposed | The row has no key, or its plan file is absent |
| Planning | The plan file exists and its review record is absent or not aligned, and there is no record or archive |
| Ready | The plan file exists, its review record is aligned, and there is no record or archive |
| Running | A live record exists without `delivery.closed` |
| Closed | `delivery.closed` with `finish.met`, and no release state from PH-3 |
| In QA | Closed, and a ship pull request merged into a `dev-alt-*` branch (PH-3) |
| On main | A ship pull request merged into the program's default branch (PH-3) |
| Ended | `delivery.closed` without `finish.met` |

**Flags on any state:**

- **Needs you:** the member's Needs you list is not empty.
- **Waiting:** an open ship pull request, or a queued candidate held by a reviewer or a pipeline.
- **Quiet:** Running, and no journal entry for 6 hours.
- **Out of date:** Running, and the hub has had nothing new from the member's record or hosted page for over 1 hour.

**The program's state,** the first that holds:

| Program state | Holds when | Headline |
| --- | --- | --- |
| Needs you | Any line is flagged Needs you | "Line N needs you: <its first Needs you item>." |
| Underway | Any line is Running | "Line N is running: K of M stops." (the line furthest along) |
| Releasing | No line is Running, and any line is Closed or In QA | "N lines closed; K in QA." |
| Drafting | Every line is Proposed, Planning, Ready, On main or Ended, and at least one is Proposed, Planning or Ready | "Planning line N." (the first not yet started) |
| Complete | Every line is On main or Ended | "Delivered. Every line is on main." |

Out of date adds a note under the headline and never takes it over. The hosted hub is archived terminally only when
the program is Complete.

**Stacking.** Member B is drawn branching off member A when B's integration branch contains a commit reachable from
A's integration branch or one of A's `ship/<A-key>-*` branches and not from the program's default branch; of the
members that qualify, the latest in table order wins. Otherwise B branches from the default branch. A member with no
integration branch yet (Proposed, Planning, Ready) is drawn from the last member its `Depends on` names, dashed. The
builder reads the branches from the remote it is fetched from.

**Scenario tables,** the canvas's boards as text:

| Board | Lines 1 to 4 | Program state and headline |
| --- | --- | --- |
| Drafting | Planning, Proposed, Proposed, Proposed | Drafting: "Planning line 1." |
| Underway, needs you | Closed (ship pull request open, Waiting), Running 5 of 7 with Needs you, Proposed, Proposed | Needs you: "Line 2 needs you: …" |
| Releasing (today) | In QA, In QA, In QA, Ready | Releasing: "3 lines closed; 3 in QA." |
| Complete | On main, On main, On main, On main | Complete: "Delivered. Every line is on main." |

Scenarios beyond the boards:

- Needs you and Releasing both hold: Needs you. Underway and Releasing both hold: Underway.
- Out of date with Underway: the headline is Underway, with the note beneath.
- A closed record without `finish.met` (Ended) beside one with it (Closed).
- One epic cut from another's integration branch (stacked), one cut from the default branch (not stacked); the admin
  data layer's chain, 7683 then 7691 then 7750, built from its real branches in a fixture repository.
- Quiet at 5 h 59 min and 6 h 1 min, Out of date at 59 min and 61 min, with the clock injected.

### Release states from ship pull requests (PH-3)

- **The program takes its own forge snapshot,** owned by `program-view` and the hub's watcher, with the earliest
  member record's start as `--since`, so it outlives members' frozen snapshots.
- **Matching.** A member's ship pull requests are those whose source branch is exactly `ship/<KEY>` or starts with
  `ship/<KEY>-`. The forge snapshotters (`bitbucket_snapshot` and the others) gain `sourceBranch` and
  `destinationBranch` on every item, keep every ship pull request rather than one per subject, and keep epic keys.
- **Precedence.** Merged into the default branch: On main, whatever else exists. Otherwise merged into a `dev-alt-*`
  branch: In QA at that branch. A merged one beside an open one keeps the merged state and adds Waiting on the open
  one. Merged into any other branch: no release state.

Scenarios: keys `PH-1` and `PH-12` (and `SHFT-775` beside `SHFT-7750`), each getting only its own pull requests; one
epic merged into `dev-alt-8` and into the default branch (On main); one merged into `dev-alt-8` with another open
(In QA, Waiting); one merged into another branch (no release state); the snapshotters' new fields for Bitbucket and
GitHub.

### The hub page (PH-4)

- **Layout (direction A):** the program's name and headline; the network map; a three-part strip (deliveries
  closed, where it is, what needs you); and the Lines list, each row opening that delivery's live view or its plan
  preview.
- **The map:** each member a line in its lane colour with its stories as stops; stacked members branch off the line
  they were cut from; lines converge on each QA station and then main; Proposed, Planning and Ready lines are dashed.
  Marks follow the state sheet: shape says the state, colour only Needs you (held) and Waiting (wait).
- **Interactions:** picking a line in the list fades the others; pointing at a stop shows its story, lane and when it
  landed, and clicking it opens that story in the member's live view.
- **Built on the existing page:** Quiet Signal tokens, `page.js` for location, folds, focus and redraws, the corner
  with Go to and the theme switch, skeletons while loading, and a phone layout where the map runs top to bottom.
- **Local:** the live view server serves the hub at `/program/<folder>` beside a member's page, and redraws it when
  any member's record changes.

### The hosted hub (PH-5)

- **A program page type** on the hosted viewer: `/p/<publicId>`, with its own snapshot schema
  (`hosted-program-snapshot/1`) and public projection, published and kept current by the same watcher model as a
  delivery, and archived terminally once the program is Complete.
- **Links between hosted pages.** A hosted hub links to a member's hosted page, and a member's hosted page links back
  to the hub, only when this publisher holds that member's hosted identity. Sibling links stay stripped. Anyone with
  the hub's link can open every linked member's page; SKILL.md and the command's output say so.
- **Reading members:** the hosted hub reads each member's current hosted snapshot by its public id, as siblings are
  read today, with the same freshness and terminal rules.
- **Archived members (decision 5):** `--resume-members` republishes each archived member once with the program link;
  without it, the command lists the members whose pages carry no back-link.
- **Deploy order:** the viewer is redeployed before any publisher at this release sends a program cut.

Scenarios:

- A program with one member whose hosted identity the publisher does not hold: the member is listed by name, and its
  hosted link is absent from the program cut, the Lines list, Go to and its neighbours' previous and next steps.
- A held member: its link is present in each of those.
- A member record holding both a sibling link and the program link: the sibling link is stripped, and only the hub
  link survives. `test_a_siblings_hosted_link_is_left_out_wherever_the_record_holds_it` is kept unweakened.
- `--resume-members` on an archived member: one cut adding only the program link; without the flag, no cut and the
  member named in the output.
- A viewer without the program type refuses a `hosted-program-snapshot/1` cut with `invalid_projection` (a
  conformance row).

### Up and across from any delivery (PH-6)

- A member's live view, local and hosted, gains a crumb in the corner: the program's name, linking to the hub, and
  steps to the previous and next member in the table's order.
- Go to gains the program's members and the hub.
- A delivery in no program shows neither (PH-1's non-member scenarios, drawn).
- Hosted steps and links follow PH-5's rule.

### Documentation (PH-7)

- `delivery-views` SKILL.md: the hub page, its states, local and hosted, and the capability note.
- `plan-work`: "Plan format for a program".
- `run-delivery`: `program-view`, `--publish` and `--resume-members`.
- A short design note for the live view's Quiet Signal language (marks, colour, motion), which exists today only in
  CSS comments.

## Out of scope

- Programs that span repositories. A program's members are in one repository; siblings keep covering one epic across
  repositories.
- Listing every program or delivery a viewer may see: the hosted viewer keeps no list route.
- Changing how deliveries are set up or recorded.
- Any tracker write: the hub reads, and never moves a ticket.
- Cost or time charts beyond what the live view already shows.

## Finish line

Run from eshyft-admin-dashboard's checkout of the latest admin data layer plan (the `plan/admin-data-layer-epic-4`
worktree, or `integration-SHFT-7807` once pushed):

- `program-view --plan docs/plans/admin-data-layer/plan.md` builds the hub, and the local page shows four lines:
  SHFT-7683, SHFT-7691 and SHFT-7750 In QA at dev-alt-8, each branching off the one before, and SHFT-7807 Ready (or
  Running once set up), with the program state Releasing (or Underway).
- `program-view --publish --resume-members` publishes the hub to the hosted viewer; it opens each member's hosted page
  that exists, and each existing member page links back.
- Each member's live view shows the crumb and steps to its neighbours; Go to lists the program's members.
- Every scenario named above passes, including the scenario tables.
- The full local suite passes (`.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json`),
  and the hosted viewer's conformance tests pass.

## Stories

### PH-1. The program model and `program-view`

Test-first. Parse the program plan's Epics table, decide membership, find each member's record, archive, preview or
plan, and build `program.json`.

### PH-2. Line states, flags, stacking and the program's state

Test-first, after PH-1. The state tables as a pure function over PH-1's members, with an injected clock and stacking
from branch ancestry.

### PH-3. In QA and On main from ship pull requests

Test-first, after PH-1. The program's forge snapshot and the snapshotters' branch fields.

### PH-4. The hub page on the local live view

Test-first, after PH-2 and PH-3. Direction A on the shared page controller.

### PH-5. The hub on the hosted viewer

Test-first, after PH-4. Program page type, snapshot schema, projection, publisher, links, and `--resume-members`.

### PH-6. Up and across from any delivery

Test-first, after PH-1; its hosted links after PH-5.

### PH-7. Document the hub

Sensor-only, after every other story.

## Sensors

| Story | Scoped tests |
| --- | --- |
| PH-1 | `tests/test_program_view.py` (new), `tests/test_delivery_views_plan.py` (the program plan's `plan-view` output) |
| PH-2 | `tests/test_program_state.py` (new) |
| PH-3 | `tests/test_delivery_views_snapshots.py`, `tests/test_forge_adapters.py` |
| PH-4 | `tests/delivery_views_page/` (a program page suite), `tests/test_delivery_views_render.py` |
| PH-5 | `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_hosted.py`, `hosted/conformance/` |
| PH-6 | `tests/delivery_views_page/`, `tests/test_delivery_views_hosted_projection.py` |
| PH-7 | the corpus and documented-surface checks |

Every story also runs the full local suite before hand-off.

## Open questions for planning

- Lanes and file ownership: PH-4, PH-5 and PH-6 all touch `line-map.js`, `page.js` and the hosted build, so they may
  run in one lane, in order.
- How long a Complete program's hosted hub stays published.

## Approval handoffs

- The operator approves this plan once plan review aligns; the Linear epic and stories are created then, through
  `create-linear-ticket`, and the placeholder keys replaced.
- The hosted viewer is redeployed before the release that carries PH-5 is applied anywhere.
- `--resume-members` is run by the operator, never by an agent on its own.
