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
SHFT-7683, SHFT-7691 and SHFT-7750 are closed and merged into dev-alt-8 for QA; SHFT-7807 is planned and approved but
not set up. Each epic's integration branch was cut from the one before it. The operator's design canvas "Program hub
directions" holds direction A (the network), its state sheet and its scenario boards; this plan implements A plus
direction D (up and across from any delivery).

## Decisions recorded here

The operator chose these on 2026-12-03:

1. **The program plan is the source.** A program is a `plan.md` whose `## Epics` table names each epic. Nothing new
   is recorded on deliveries; a delivery belongs to a program when its plan sits in that plan's folder and the table
   names its key.
2. **Local and hosted from the start.** The hub is a page on the local live view server and on the hosted viewer.
3. **Release states are in.** In QA and On main come from each epic's ship pull requests.
4. **Up and across is in.** Each member delivery's live view links up to the hub and steps to its neighbours, and Go to
   lists the program's deliveries.

## Scope

### The program model (PH-1)

- **Program plan format.** `plan-work` gains "Plan format for a program": a `## Epics` table with the columns `#`,
  `Epic`, `Scope` and `Depends on`. `Epic` holds `[KEY](plan-file.md): Title` once the epic has a key, or the title
  alone while it has none. `Depends on` holds row numbers, or `none`. The admin data layer's plan already follows it.
- **Membership.** A delivery belongs to a program when its plan path sits in the program plan's folder and the
  table names its key. A delivery can belong to at most one program.
- **Finding each member.** For each row, the builder looks, in order, for the live record (the delivery's state
  directory), the run-delivery archive (`~/.local/share/run-delivery/archive/<repo>/<key>/latest`), and the plan
  preview (`.orchestration/plan-preview/<reviewSlug>/`). A member found in none is Proposed, or Ready when its key's
  plan file exists and is approved.
- **`program-view --plan <path>`.** Builds the hub's document (`program.json`) from the program plan and its
  members, like `plan-view` builds a plan's, and prints the local and hosted links. A program plan given to
  `plan-view` keeps working as today.

### Line states and the program's state (PH-2)

The state sheet's model, read only from records:

- **A line's life:** Proposed (a row with no plan), Planning (its plan is under plan review), Ready (plan approved, no
  record), Running (a record with lanes working), Closed (`delivery.closed`), In QA, On main, and Ended (closed
  without `finish.met`).
- **Flags on any state:** Needs you (the member's Needs you is not empty), Waiting (held by a reviewer, a pipeline or
  another line), Quiet (Running with no journal entry for 6 hours), and Out of date (the hub has not heard from a
  running member's record or hosted page for over an hour).
- **The program's state,** first that applies: Needs you, Underway, Releasing, Drafting, Complete. Out of date adds a
  note under the headline, never the headline itself.
- **Stacking.** An epic whose integration branch was cut from another's integration or ship branch is drawn branching
  off that line; otherwise it branches from the program's base. The base comes from the member's record
  (`baseBranch`, `integrationTarget`).

### Release states from ship pull requests (PH-3)

- An epic's ship pull requests are the forge snapshot's pull requests whose source branch starts with
  `ship/<KEY>`. One merged into a `dev-alt-*` branch makes the line In QA at that station; one merged into the
  program's default branch makes it On main. An open one is Waiting on that pull request.
- The forge snapshot the hub reads covers pull requests created since the first member's record started.

### The hub page (PH-4)

- **Layout (direction A):** the program's name and the state sentence; the network map; a three-part strip
  (deliveries closed, where it is, what needs you); and the Lines list, each row opening that delivery's live view or
  its plan preview.
- **The map:** each member a line in its lane colour with its stories as stops; stacked epics branch off the line
  they were cut from; lines converge on each QA station and then main; Proposed and Planning lines are dashed. Marks
  follow the state sheet.
- **Interactions:** picking a line in the list fades the others; pointing at a stop shows its story, lane and when it
  landed, and clicking it opens that story in the member's live view.
- **Built on the existing page:** Quiet Signal tokens, `page.js` for location, folds, focus and redraws, the corner
  with Go to and the theme switch, skeletons while loading, and a phone layout where the map runs top to bottom.
- **Local:** the live view server serves the hub at `/program/<slug>` beside a member's page, refreshed when any
  member's record changes.

### The hosted hub (PH-5)

- **A program page type** on the hosted viewer: `/p/<publicId>`, with its own snapshot schema
  (`hosted-program-snapshot/1`) and public projection, published and kept current by the same watcher model as a
  delivery, and archived terminally once the program is Complete.
- **Linking between hosted pages.** A hosted hub links to each member's hosted page, and each member's hosted page
  links back to the hub. Hosted cuts strip delivery-to-delivery links today; the program link is the one exception,
  limited to deliveries whose hosted identities this publisher holds, so a hub never publishes a capability it was not
  given. Anyone with the hub's link can open every member's page; SKILL.md and the command's output say so.
- **Reading members:** the hosted hub reads each member's current hosted snapshot by its public id, as siblings are
  read today, with the same freshness and terminal rules.
- **Deploy order:** the viewer is redeployed before any publisher at this release sends a program cut; a viewer
  without it refuses the cut with `invalid_projection`.

### Up and across from any delivery (PH-6)

- A member's live view, local and hosted, gains a crumb in the corner: the program's name, linking to the hub, and
  steps to the previous and next delivery in the table's order.
- Go to gains the program's deliveries and the hub.
- A delivery in no program shows neither.

### Documentation (PH-7)

- `delivery-views` SKILL.md: the hub page, its states, local and hosted, and the capability note.
- `plan-work`: "Plan format for a program".
- `run-delivery`: `program-view`.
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

- On eshyft-admin-dashboard, `program-view --plan docs/plans/admin-data-layer/plan.md` builds the hub, and the local
  page shows four lines: SHFT-7683, SHFT-7691 and SHFT-7750 In QA at dev-alt-8, each branching off the one before,
  and SHFT-7807 Ready (or Running once set up), with the program state Releasing (or Underway).
- The same hub is published to the hosted viewer and opens each member's hosted page; each member's hosted page links
  back to it.
- Each member's live view shows the crumb and steps to its neighbours; Go to lists the program's deliveries.
- The state model's scenarios pass in tests, including the scenario boards on the design canvas (Drafting, Underway
  with a held line, Releasing, Complete).
- The full local suite passes (`scripts/run-tests.py`), and the hosted viewer's conformance tests pass.

## Stories

### PH-1. The program model and `program-view`

Test-first. Parse the program plan's Epics table, find each member's record, archive or preview, and build
`program.json`.

### PH-2. Line states, flags and the program's state

Test-first, after PH-1. The state sheet as a pure function over members' documents, with the program's precedence
and stacking.

### PH-3. In QA and On main from ship pull requests

Test-first, after PH-1. Read each epic's ship pull requests from the forge snapshot.

### PH-4. The hub page on the local live view

Test-first, after PH-2. Direction A on the shared page controller, with the states drawn as the state sheet sets
them.

### PH-5. The hub on the hosted viewer

Test-first, after PH-4. Program page type, snapshot schema, projection, publisher, links between hub and members.

### PH-6. Up and across from any delivery

Test-first, after PH-1; its hosted links after PH-5.

### PH-7. Document the hub

Sensor-only, after every other story.

## Open questions for planning

- Lanes and file ownership: PH-4, PH-5 and PH-6 all touch `line-map.js`, `page.js` and the hosted build, so they may
  run in one lane, in order.
- Whether Waiting on another line (stacking) is shown for a line whose base has not reached `main`.
- How long a Complete program's hosted hub stays published.

## Approval handoffs

- The operator approves this plan once plan review aligns; the Linear epic and stories are created then, through
  `create-linear-ticket`, and the placeholder keys replaced.
- The hosted viewer is redeployed before the release that carries PH-5 is applied anywhere.
