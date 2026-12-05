---
title: A program hub that lists every delivery under a plan - Plan
type: feature
date: 2026-12-03
topic: program-hub
reviewSlug: program-hub
execution: code
status: approved
approved: 2026-12-03
---

# A program hub that lists every delivery under a plan - Plan

## Goal

An operator running a program (one plan delivered as several epics, each its own delivery) has one page that shows
every delivery under that plan and takes them to any of them. The page builds on the live view: each epic is a line
on one network map in its own lane colour, a mark's shape says where it is, state colour appears only on what is wrong, and
a sentence at the top says
where the whole program stands. It runs locally and on the hosted viewer. Every delivery in a program links up to the
hub and across to its neighbours.

This plan answers epic V26-4066; its stories are V26-4067 to V26-4073.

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
5. **The workflows keep the hub and its back-links current; the operator runs nothing for it.** The operator said so
   on 2026-12-03 ("the workflows should handle this"). The workflow commands that already run at each point in a
   member's life rebuild and publish the hub: `plan-view` on the program plan or a member's plan, `lead-init` and
   `lead-close` of any member, and each member's hosted watcher when it publishes. A member that closes after the hub
   exists closes with the program link in its final cut. A member already closed and archived when the hub first
   publishes is republished once, by that same command, with one cut that adds only the program link: its hosted
   identity is resumed from its archive, as `hosted-retry --archive --resume` does. The republish is limited to
   members whose hosted identities this publisher holds, adds nothing but the program link, and runs once per member
   and hub, recorded in the member's archive so it never repeats.
6. **A line's cut point is written in the program plan.** No record says where an integration branch was cut from,
   and decision 1 rules out adding it to deliveries. Inferring it from branch ancestry fails both ways: a later
   epic's branch contains its parents' commits, and an epic cut from another's ship branch starts with that ship
   branch's merge. So the Epics table gains a `Cut from` column, written when an epic's base is chosen, and git only
   checks it (Stacking).

## Scope

### The program model (V26-4067)

- **Program plan format.** `plan-work` gains "Plan format for a program": a `## Epics` table with the columns `#`,
  `Epic`, `Scope`, `Depends on` and, optionally, `Cut from`. `Epic` holds `[KEY](plan-file.md): Title` once the epic
  has a key, or the title alone while it has none. `Depends on` holds row numbers, or `none`. `Cut from` names the
  branch the epic's integration branch was cut from (`integration-<KEY>`, `ship/<KEY>…`, or the default branch);
  empty, or a missing column, means the default branch.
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

### Line states and the program's state (V26-4068)

**A line's state,** read only from what V26-4067 and V26-4069 found; the first row that holds wins:

| Order | State | Holds when |
| --- | --- | --- |
| 1 | Running | A live record exists without `delivery.closed`, whatever its ship pull requests say |
| 2 | On main | `delivery.closed`, and a ship pull request merged into the program's default branch (V26-4069) |
| 3 | In QA | `delivery.closed`, and a ship pull request merged into a `dev-alt-*` branch (V26-4069) |
| 4 | Ended | `delivery.closed` without `finish.met` |
| 5 | Closed | `delivery.closed` with `finish.met` |
| 6 | Ready | The plan file exists, its review record is aligned, and there is no record or archive |
| 7 | Planning | The plan file exists, and there is no record or archive |
| 8 | Proposed | The row has no key, or its plan file is absent |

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
| Complete | Every line is On main or Ended | "Delivered: N lines on main." (and "K ended." when any did) |

Out of date adds a note under the headline and never takes it over. The hosted hub is archived terminally only when
the program is Complete.

**Stacking.** Member B is drawn branching off member A when B's `Cut from` names A's integration branch or one of
A's ship branches (`ship/<A-key>` exactly, or `ship/<A-key>-…`, matched as V26-4069 matches them). An empty `Cut from`,
or one naming the default branch, draws B from the default branch. A `Cut from` naming a member later in the table
draws B off that member all the same: table order and cut order may differ. A `Cut from` naming no member's branch and
not the default branch is drawn from the default branch, with a warning naming the row. `program-view` checks each
`Cut from` against git, on the remote it fetches from: the named branch's merge-base with B's integration branch must
not be reachable from the default branch; when it is (B shares no work with it), the hub warns and draws as written.
The check is skipped once A is On main, since A's work is then reachable from the default branch by design. A
`Cut from` that names B's own branch, or that forms a cycle with other rows, is drawn from the default branch with a
warning naming the rows. A member with no integration branch yet is drawn from its `Cut from` if given, else from the
last member its `Depends on` names, dashed.

**Scenario tables,** the canvas's boards as text:

| Board | Lines 1 to 4 | Program state and headline |
| --- | --- | --- |
| Drafting | Planning, Proposed, Proposed, Proposed | Drafting: "Planning line 1." |
| Underway, needs you | Closed (ship pull request open, Waiting), Running 5 of 7 with Needs you, Proposed, Proposed | Needs you: "Line 2 needs you: …" |
| Releasing (today) | In QA, In QA, In QA, Ready | Releasing: "3 lines closed; 3 in QA." |
| Complete | On main, On main, On main, On main | Complete: "Delivered: 4 lines on main." |

Scenarios beyond the boards:

- Needs you and Releasing both hold: Needs you. Underway and Releasing both hold: Underway.
- Out of date with Underway: the headline is Underway, with the note beneath.
- A closed record without `finish.met` (Ended) beside one with it (Closed).
- One epic cut from another's integration branch (stacked), one with an empty `Cut from` (not stacked), and one cut
  from a plain `ship/<A-key>` branch (stacked off A).
- The admin data layer's chain in a fixture repository built like its real branches: 7691 cut from
  `ship/SHFT-7683-main`, 7750 from `integration-SHFT-7691`, 7807 from `integration-SHFT-7750`. The hub draws 7683, then
  7691, then 7750, then 7807, never draws 7683 or 7691 off a later line, and raises no warning.
- The same chain once 7683 and 7691 are On main: drawn the same, and no warning.
- A program whose table order differs from its cut order (row 2 cut from row 3's branch): drawn as `Cut from` says.
- A `Cut from` naming a branch B shares no work with: drawn as written, with the warning.
- A `Cut from` naming no member's branch and not the default branch: drawn from the default branch, with the warning.
- A `Cut from` naming B's own branch, and two rows naming each other: drawn from the default branch, with the warning.
- A member closed without `finish.met` whose ship pull request merged into a `dev-alt-*` branch: In QA, not Ended.
- A member closed without `finish.met` whose ship pull request merged into the default branch: On main; with every
  other line On main, the program is Complete.
- A live record without `delivery.closed` beside a ship pull request merged into the default branch: Running, and the
  program Underway.
- Quiet at 5 h 59 min and 6 h 1 min, Out of date at 59 min and 61 min, with the clock injected.

### Release states from ship pull requests (V26-4069)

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
GitHub; a story subject with several pull requests still yields one item, beside the ship pull requests kept in
full, so the live view's one-per-subject choice is unchanged; and archived members' keys and starts feed the
program's snapshot as live ones do.

### The hub page (V26-4070)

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

### The hosted hub (V26-4071)

- **A program page type** on the hosted viewer: `/p/<publicId>`, with its own snapshot schema
  (`hosted-program-snapshot/1`) and public projection, published and kept current by the same watcher model as a
  delivery, and archived terminally once the program is Complete.
- **Links between hosted pages.** A hosted hub links to a member's hosted page, and a member's hosted page links back
  to the hub, only when this publisher holds that member's hosted identity. Sibling links stay stripped. Anyone with
  the hub's link can open every linked member's page; SKILL.md and the command's output say so.
- **Reading members:** the hosted hub reads each member's current hosted snapshot by its public id, as siblings are
  read today, with the same freshness and terminal rules.
- **Who publishes (decision 5):** the workflow commands, never the operator. `plan-view` on the program plan or a
  member's plan, `lead-init` and `lead-close` of any member, and each member's hosted watcher rebuild and publish the
  hub. A member closing after the hub exists carries the program link in its final cut.
- **The hub's own watcher.** The first of those commands to publish the hub starts the hub's watcher, detached, under
  the same supervisor model as a delivery's hosted watcher; later ones adopt it, or start it again if it has died. It
  belongs to the program, not to any member: it outlives every member's close, re-reads the program's forge snapshot
  and members on each pass, publishes whenever the hub's state changes, and stops only after publishing the terminal
  Complete cut. So the release transitions people make in the forge (a ship pull request merging into `main`) reach
  the hosted hub with no workflow command and no operator step.
- **Restarting it when no member is active.** Its state is kept like a delivery's `supervisor.json`, registered in the
  repository's common git directory beside the delivery registry. Every run-delivery command run in the repository,
  for any delivery or plan (`doctor`, `lead-run`, `plan-view`, `lane-start` and the rest), checks that registry and
  restarts a dead hub watcher whose program is not Complete, so any later delivery work in the repository, by any
  agent, brings it back.
- **A stopped hub reads as stopped.** This is the viewer's own staleness, not the per-member Out of date flag: the
  hub's watcher confirms its current cut on every pass, even when nothing changed, as delivery publishers do, and the
  viewer marks the program page stale, with when it last heard from the hub, once no confirm has arrived for
  `STALE_MS` (`sourceConfirmedAt` and `stale`, as delivery pages use them). A dead watcher therefore shows as stale on
  the hosted page without having to publish anything.
- A dead hub watcher whose program is Complete is never restarted: its terminal cut stands. A program cut whose state
  is Complete is terminal to the viewer, as a closed delivery's is, so its page reads as retained, never stale.
- **Archived members' one republish.** A member already archived when the hub first publishes is republished once,
  resumed from its archive, with one cut adding only the program link. The member's archive takes a lock before the
  resume, so two publishers never resume it at once, and records the republish only after the viewer accepts the cut.
  A republish that fails is retried on the hub's next pass.
- **Deploy order:** the viewer is redeployed before any publisher at this release sends a program cut.

Scenarios:

- A program with one member whose hosted identity the publisher does not hold: the member is listed by name, and its
  hosted link is absent from the program cut, the Lines list, Go to and its neighbours' previous and next steps.
- A held member: its link is present in each of those.
- A member record holding both a sibling link and the program link: the sibling link is stripped, and only the hub
  link survives. `test_a_siblings_hosted_link_is_left_out_wherever_the_record_holds_it` is kept unweakened.
- An archived member whose identity this publisher holds, when the hub first publishes: one cut, adding only the
  program link, and recorded in its archive; publishing the hub again makes no second cut.
- An archived member whose identity this publisher does not hold: no cut, and no resume attempted.
- A member that closes after the hub exists: its final cut carries the program link, with no extra republish.
- Each trigger publishes the hub with no operator step: `plan-view` on the program plan, `plan-view` on a member's
  plan, `lead-init` and `lead-close` of a member, and a member's hosted watcher pass.
- Every member closed, then their ship pull requests merge into the default branch with no workflow command run: the
  hub's watcher moves each line to On main, then the program to Complete, publishes the terminal cut, and stops.
- The hub's watcher killed after every member has closed, while the program is Releasing: once `STALE_MS` passes,
  the hosted program page shows the stale note with the last-heard time (viewer side, clock injected); then
  `run-delivery doctor`, run for an unrelated delivery in the repository, restarts it, and it catches up with the
  merges made meanwhile and the stale note clears.
- A live hub watcher whose passes change nothing confirms each time, and its program page never shows the stale note.
- A dead hub watcher whose program is Complete: a later `doctor` does not restart it, and the terminal cut stands.
- After the terminal Complete cut and the watcher's stop, past `STALE_MS` (viewer side, clock injected): the program
  page reads as retained, not stale.
- A second trigger while the hub's watcher is alive: it adopts the watcher and starts none.
- An archived member's first republish fails (the viewer refuses or is down): nothing is recorded, and the hub's next
  pass republishes it once.
- Two publishers reaching an archived member at once: one resumes it, the other waits on the lock and finds it done;
  one cut in all.
- A viewer without the program type refuses a `hosted-program-snapshot/1` cut with `invalid_projection` (a
  conformance row).

### Up and across from any delivery (V26-4072)

- A member's live view, local and hosted, gains a crumb in the corner: the program's name, linking to the hub, and
  steps to the previous and next member in the table's order.
- Go to gains the program's members and the hub.
- A delivery in no program shows neither (V26-4067's non-member scenarios, drawn).
- Hosted steps and links follow V26-4071's rule.

### Documentation (V26-4073)

- `delivery-views` SKILL.md: the hub page, its states, local and hosted, and the capability note.
- `plan-work`: "Plan format for a program".
- `run-delivery`: `program-view`, and which workflow commands publish the hub and republish archived members.
- A short design note for the live view's Quiet Signal language (marks, colour, motion), which exists today only in
  CSS comments.

## Direction A, as drawn (V26-4097)

The canvas's lane design, written into the plan so the build reads it here rather than from the canvas:

- **Lines:** each started line a 3px track in its row's lane hue (`--l1` to `--l6`; dark `#6ea6e6`, `#6cc28c`,
  `#ec7398`, `#b48ee0`; light `#2f6fb3`, `#2f7d4f`, `#b8395f`, `#7f52ad`), its stories as ticks 3 wide and 12 tall
  across it in that hue, rows 90 apart. A line cut from another leaves that line's end on a 90-long S-curve.
- **Words:** above a line, its row and title in Geist 14px 500 in ink; under it, its key and progress in Geist Mono
  11px in the faint colour, in the held colour while it needs you.
- **Ends:** a closed line ends in a 6px ink dot and runs on as a 1.5px stroke in its hue into its QA station (solid
  at .55 once merged, dotted at .7 while its ship pull request is open) or main. A running line's mark (a ring with a
  halo, held while it needs you) sits between its landed stories and those to come, which sit on a hair track as
  short edge ticks. A Proposed, Planning or Ready line is a 2px dashed edge track ending in a dashed ring; a started
  line with no integration branch yet is dashed in its own hue.
- **Stations:** QA an 11px ring with an ink core once merged into, named under it with a mono note; main a 10px edge
  ring after a dashed edge trunk, named above, on the first station's row; a reached main's note stands beside it. QA
  stands past the furthest started line, so a plan-side line may run on under it. Before anything has merged into QA,
  a closed line waiting on its ship pull request runs dotted into a QA station not yet started, drawn as main is, on
  the running line's row.
- **Rhythm:** a line's stops spread evenly from 30 in (10 after a curve) to 18 short of its end, and a running line's
  mark sits halfway between its last landed stop and its first still to come. A plan-side line's note follows its ring
  on its row when it fits inside the map, and otherwise stands under the line. The map fills its holder from its viewBox, never narrower than the boards' 1080, so its stations are
  always in view.
- **Heading:** a mono 12px meta line in the faint colour; the program's name in Newsreader 300 at 76px, line-height
  1.02, letter-spacing -0.02em; the rest of its title as a 17px tagline in the soft colour. While a line needs you, the
  program's sentence follows in Newsreader 26px, its lead in the held colour; otherwise the sentence says where the
  program is, in the strip.
- **Strip and Lines:** three open columns: calm, a 44px Newsreader 300 count over a bar of one segment per line,
  where it is, and what waits; while a line needs you, that on a held wash, the running line's stops, and what waits.
  A Lines list in six columns: a lane dot, the row and title over its key, stories and lanes, when or what it depends
  on, its state ("Closed · in QA", "Not planned"), and an open link.

## Out of scope

- Programs that span repositories. A program's members are in one repository; siblings keep covering one epic across
  repositories.
- Listing every program or delivery a viewer may see: the hosted viewer keeps no list route.
- Changing how deliveries are set up or recorded.
- Any tracker write: the hub reads, and never moves a ticket.
- Cost or time charts beyond what the live view already shows.

## Finish line

Run from eshyft-admin-dashboard's checkout of the latest admin data layer plan (the `plan/admin-data-layer-epic-4`
worktree, or `integration-SHFT-7807` once pushed), after its `plan.md` gains the `Cut from` column for rows 2 to 4
(a plan edit committed there through its own PR, by the operator's leave):

- `program-view --plan docs/plans/admin-data-layer/plan.md` builds the hub, and the local page shows four lines:
  SHFT-7683, SHFT-7691 and SHFT-7750 In QA at dev-alt-8, each branching off the one before, and SHFT-7807 Ready (or
  Running once set up), with the program state Releasing (or Underway).
- The workflows publish the hub to the hosted viewer with no operator step (a `plan-view` on the program plan, or the
  next member `lead-init` or `lead-close`); it opens each member's hosted page that exists, and each existing member
  page links back, the three archived members through their one republish.
- Each member's live view shows the crumb and steps to its neighbours; Go to lists the program's members.
- Every scenario named above passes, including the scenario tables.
- The full local suite passes (`.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json`),
  and the hosted viewer's conformance tests pass.

## Stories

### V26-4067. The program model and `program-view`

Test-first. Parse the program plan's Epics table, decide membership, find each member's record, archive, preview or
plan, and build `program.json`.

### V26-4068. Line states, flags, stacking and the program's state

Test-first, after V26-4067. The state tables as a pure function over V26-4067's members, with an injected clock, and
stacking from the `Cut from` column, checked against git.

### V26-4069. In QA and On main from ship pull requests

Test-first, after V26-4067. The program's forge snapshot and the snapshotters' branch fields.

### V26-4070. The hub page on the local live view

Test-first, after V26-4068 and V26-4069. Direction A on the shared page controller.

### V26-4071. The hub on the hosted viewer

Test-first, after V26-4070. Program page type, snapshot schema, projection, publisher, links, the workflow hooks that
publish the hub, the hub's own watcher through to Complete, and the one-time republish of archived members.

### V26-4072. Up and across from any delivery

Test-first, after V26-4067; its hosted links after V26-4071.

### V26-4073. Document the hub

Sensor-only, after every other story.

### V26-4074. Feed each line's release state into program-view from the program's forge snapshot

Lane 1, tier 1, after V26-4068 and V26-4069. Added mid-delivery: V26-4069 delivers the program-mode snapshot and release_of without touching lane-1's run_delivery.py, and V26-4068 hands off with an empty release map, so the wiring between them is its own story (decision 50)

### V26-4076. Publish the program hub from the workflows and keep it current with its own watcher until the program is complete

Lane 3, tier 1, after V26-4071. Added mid-delivery: V26-4071 split into three sequential reviewed hand-offs at lane-3 request (decision to follow); this is the second

### V26-4077. Link the hosted hub and its members both ways, and republish archived members once with the hub link

Lane 3, tier 1, after V26-4076. Added mid-delivery: V26-4071 split into three sequential reviewed hand-offs; this is the third and carries the admin data layer hosted criterion

## Sensors

| Story | Scoped tests |
| --- | --- |
| V26-4067 | `tests/test_program_view.py` (new), `tests/test_delivery_views_plan.py` (the program plan's `plan-view` output) |
| V26-4068 | `tests/test_program_state.py` (new) |
| V26-4069 | `tests/test_delivery_views_snapshots.py`, `tests/test_forge_adapters.py` |
| V26-4070 | `tests/delivery_views_page/program-page.test.mjs` (new), `tests/test_delivery_views_render.py` |
| V26-4071 | `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_hosted.py`, `hosted/conformance/` |
| V26-4072 | `tests/delivery_views_page/program-crumb.test.mjs` (new), `tests/test_delivery_views_hosted_projection.py` |
| V26-4073 | the corpus and documented-surface checks |

Every story also runs the full local suite before hand-off.

## Open questions for planning

- Lanes and file ownership: V26-4070, V26-4071 and V26-4072 all touch `line-map.js`, `page.js` and the hosted build, so they may
  run in one lane, in order.
- How long a Complete program's hosted hub stays published.

## Approval handoffs

- The operator approves this plan once plan review aligns; the Linear epic and stories are created then, through
  `create-linear-ticket`, and the placeholder keys replaced.
- The hosted viewer is redeployed before the release that carries V26-4071 is applied anywhere.
