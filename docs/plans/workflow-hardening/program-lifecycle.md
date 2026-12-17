---
title: Deliver a program as one thing, from plan to follow-up - Plan
type: feat
date: 2026-12-17
topic: program-lifecycle
reviewSlug: workflow-hardening-program-lifecycle
execution: code
status: approved
approved: 2026-12-17
---

# Deliver a program as one thing, from plan to follow-up - Plan

## Goal

A program is planned, followed, finished, released and followed up through the workflow's own commands, on one
machine or several, without the lead or the operator patching the hub, the Epics table or the forge by hand:

- the hub shows each member from its first plan preview to its close, wherever the member is planned, delivered or
  closed, moves its link from preview to delivery page by itself, and says when it can't see a member;
- a named party owed by a started story or by the epic itself is a recorded wait that the live view and the hub show,
  and an approval can hold a story's merge without stopping the queue;
- several deliveries join one integration base by command, and a lead shares a running delivery with another machine;
- a program's plans have one home, and a sync never asks the lead to arbitrate plan copies;
- the program's finish checks that an integration base is current with the default branch and builds;
- follow-up pull requests after an epic closes go through the same gates as a story, journalled.

This is epic 7 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4253.
Its items are V26-4234, V26-4255, V26-4240, V26-4215, V26-4213, V26-4181, V26-4172, V26-4247, V26-4246, V26-4245,
V26-4208 and the pins V26-4080, V26-4082 to V26-4087, V26-4090, V26-4091, V26-4093, V26-4095, V26-4096, V26-3944,
V26-3945 and V26-3947. V26-4092 and V26-4094 moved to epic 1 (V26-4174) and are not planned here.

## How it works today

Read from main at `0e386d19`. Epic 7 lands in wave 4, after epics 1, 2, 3, 4, 5 and 6 merge. Where a story meets a
function another epic's plan changes, the story says so and designs to that plan's decisions; "today" below is
`0e386d19`.

**The hub's members while planned (V26-4234).**

- `program.build` in `skills/delivery-views/scripts/program.py` reads each Epics row. For a same-repository member it
  reads the member's plan file from the program plan's working tree (`read`, `program_read` in
  `skills/run-delivery/scripts/run_delivery.py`), and asks `find` where the delivery is. `program_found` tries the live
  record (`program_record`), the archive (`program_archive`), then a plan preview, which it finds only by reading the
  plan file from that same tree to get its `reviewSlug` (`review_slug`, `preview_folder`). A plan written in a lead
  worktree is not in the main checkout's tree until its PR merges, so its preview (`<work>/plan-preview/<slug>/`, in
  the main checkout) is never found and the line stays plan-side.
- Each preview folder holds `preview.json` with `slug`, `plan` (the repository-relative plan path), `title`,
  `commit`, `live` and `hosted` (seen in `.orchestration/plan-preview/*/preview.json` here). Nothing reads it by plan
  path.
- A member from another repository is read only through the hosted page its row links (`program_hosted`, which keeps
  a copy in the hub's `members/<KEY>/`). Nothing puts that link there: the operator types the preview's URL, then the
  delivery's (a new public id at `lead-init`). With no readable page the line is `Planning` (its key links a plan) or
  `Proposed`.
- A keyed member with nothing found reads `Proposed` like a row that names no key. `program.validate` allows marks on
  a plan-side line only as `stale` (`MARKS` is `listener`, `stale`, `quiet` in `program_state.py`).

**A member closed on another machine (V26-4255).** `program_archive` reads
`<cleanup.archive>/latest/` on the machine the hub runs on. A member closed on another machine has neither a local
record nor a local archive, so the line is plan-side: `Ready` once its review aligned, which is how the delivery
commands program's epics 1 and 5 read on Olorin. `previous_lines` and `kept_line` keep a line only when its last
build found it in a record or an archive here.

**Named waits (V26-4240).** `lead_hold` refuses a story that has started ("has started: there is nothing to hold
back"), and V26-4222 pins that. `program_state.named_waits` reads a lane's `waitingOn` (`blocked` or `waiting`) and a
standing `story.held`'s `on`; it leaves out the lead and the operator. `record_facts` gives a closed record no waits,
`line` keeps waits only on a running line, and `program.validate` refuses `waitingOn` on a closed line ("a closed line
waits on nobody"). There is no wait at the delivery level.

**An approval holding a merge (V26-4215).** The delivery file's `approvals` are `{id?, text, state, who?,
blocking?}` (`delivery-plan.schema.json`). `plan_approval` (`lead-plan approval ID --state done|waiting`) changes one
and commits the delivery file. Only the line map reads `blocking`, to show "An approval is blocking work"
(`planFlags`); nothing in the queue reads approvals. `merge_queue.serve` takes every `queued` row that isn't
`pending`, and only `meta.hold` or a base awaiting repair holds it.

**Joining an integration base (V26-4213).** `lead_setup` with `--base` and no `--integration` drafts in the current
checkout (`draft_delivery`). `shelf_for` reads the working tree only when the checkout's branch is the binding's base
or a served base; on any other branch it reads `<remote>/<base>`, where a joining delivery's file isn't yet. So
`lead-init` and `lead-push --delivery KEY` on a `lead/<KEY>` branch refuse until the file is on the remote, and the
joining lead has to hold the base branch, which git lets one worktree do. `lead_push` already pushes
`<head>:refs/heads/<base>` from any branch but a detached HEAD, fast-forward only under the merge slot, and
`is_lead_checkout` accepts `lead/<KEY>`. `retire_lead` deletes the lead's local base branch when the remote has the
same tip, merged into the target or not.

**Integration setup from a detached checkout (V26-4181).** Already fixed. `setup_start` takes a HEAD equal to the
fetched target tip "on any branch or detached", since V26-3639 (`b34775c6`, #597, merged 2026-12-09). The refusal the
ticket quotes no longer exists; the subTest "a detached worktree at the remote tip" in `tests/test_run_delivery.py`
pins the behaviour, and `docs/own-deliveries.md` ("Later deliveries") says the same. The ticket was filed from a run on
the installed generation, which predated the fix.

**Sharing a running delivery (V26-4172).** `collab.open_record` makes a shared record only for a new record:
`record.started` is entry 1 and every value's origin is that entry. `plan_open` uses it before setup, and
`lead-setup`/`lead-init` take that record over in place. `collab_join` refuses an unshared record
(`collab.not_shared`). Every shared-record reader assumes each journal entry has `origin` (`build_partition`,
`journal_origins`, `seat_counts`), and `_store_state` records field origins only once `meta.collab` exists. No command
shares a running record.

**One home for plans (V26-4247).** No configuration names where plans live. Plans reach the default branch by docs
PRs and are edited on integration bases too. `lead_sync`'s default-to-integration merge (`--merge`) resolves only
`provenance.lock.json` by itself (`resolve_move_provenance`); any other conflict stops for the lead.
`check_lead_plan_commits` limits an older plan worktree's push to its own delivery file and plan, and nothing else
checks plan edits. `lead_decide` records `decision.recorded` with text, why, because and carries; nothing marks plan
text a decision supersedes.

**Release readiness (V26-4246).** Nothing checks an integration base against the default branch before its release PR.
`lead-suite` runs `fullHealth` at a delivery's head; no command runs a build configuration, and the binding declares
none.

**Follow-up after close (V26-4245).** `pr_review` (a lane's wait) and `review_gate` (`pr-review-current`, the queue's
reviewGate) wait for the pipeline and every required review at a head, found by branch through the forge adapter's
`find --source`. The forge adapters merge with `merge --url --head`. No command takes existing pull requests, waits on
them and merges them in order outside a delivery's queue.

**The close's archived mark (V26-4208).** `finish_close` runs the state tool's `close-finished --entry N --archived`
on the archived copy; `delivery_state.main` sets `_COLLAB.archived` and resets it in a `finally`. The state tool's side
is tested (`test_a_closed_shared_records_archived_copy_takes_the_finished_mark_with_no_seat` in
`tests/test_collab_partitions.py`); the call site is not, and the reset is never observed in one process.

**Pins.**

- **V26-4080.** Pinned: "In QA lines on two release branches each converge on their own branch's station, then main"
  in `tests/delivery_views_page/program-page.test.mjs`.
- **V26-4082.** Pinned: `HubTriggerTests.test_each_workflow_command_publishes_its_programs_hub` in
  `tests/test_run_delivery_hosted.py` runs `lead-assign` stubbed to exit through `SystemExit(1)` and asserts no kick.
- **V26-4083.** Fixed: `kick_hub` returns "hosted hub: not published: <error>" for an error before the kick, and the
  background `program-view` writes to `hosted-hub.log` in the hub's folder. Pinned by the rows in `HubTriggerTests`
  that assert both (`hosted hub: not published: PermissionError: plans unreadable`, the `HUB_LOG` file).
- **V26-4084.** Open, and the lead's to decide (decision 9): `republish_archived` records one republish per hub link
  (`HUB_REPUBLISH`, compared by `href` alone), so a neighbour that later gains a page never refreshes an archived
  member's crumb or Go to.
- **V26-4085, V26-4086.** Open. `tests/delivery_views_page/program-crumb.test.mjs` reads each Go to row's detail text
  ("No page to open here; opens the program's hub"), but never chooses a row and observes where it goes.
- **V26-4087.** Pinned: `ProgramViewTests.test_a_snapshot_that_fails_keeps_the_last_one_and_the_program_still_builds`
  in `tests/test_run_delivery_plan_preview.py` answers `[]` and asserts the kept `forge.json` and its warning. Its
  optional timeout branch is untested; it rides with V26-4091.
- **V26-4090.** A full-suite measurement at `b0a81c1a`. The suite's wall budget is epic 1's whole outcome.
- **V26-4091.** Two of its three gaps are pinned by `ReleaseContractTests` in `tests/test_program_view.py` (V26-4089,
  #681): the validator refusing an In QA release with a null or empty branch, and the schema parity reaching the
  release sub-object. Open: nothing tests that `program_forge_argv` passes the binding's `timeoutSeconds` to the
  program's forge snapshot, nor the "timed out after Ns" branch of `program_forge_snapshot`.
- **V26-4093.** The umbrella of V26-4085 and V26-4086, same finding ids.
- **V26-4095.** Open. `render_state.py`'s `/program/<folder>` route runs `render.py program --folder NAME` with no
  `--binding`, from the main checkout; `render.program` then reads `.agents/orchestration.json` there. A repository
  whose binding is elsewhere, or whose live server was started with another binding, gets `.orchestration`.
  `RefreshTracker.program_key` globs `*/program/*/program.json` under the main checkout, any work folder.
- **V26-4096.** Four items. (1) Three hub-folder resolutions: `hub_folder` (`c.main / c.work / PROGRAM_FOLDER`),
  `render.programs_folder` (the binding's `workRoot`'s parent) and `program_key`'s glob; open, and rides with
  V26-4095. (2) Which tree's plan revision builds a hub: `build_program_view` reads the working tree it runs in; open.
  (3) `program_view_command` prints the hosted hub's link but no local one; open. (4) `hosted.child_transport` passes
  its request child every variable `scrubEnv` doesn't name, plus the publishing token; a hub watcher's environment
  keeps the forge credentials (`watcher_environment`), so whether a request child of a hub watcher holds them depends
  on `scrubEnv`, and no test says it doesn't; open. Read at `0e386d19`, it leaks: `child_transport` builds the
  request child's environment by removing only `scrubEnv`'s names (`scrubEnv` defaults to `[]`), so a credential the
  forge snapshot names with `--token-env` or `--user-env` that `scrubEnv` doesn't list reaches the request child.
- **V26-3944, V26-3945, V26-3947.** Open, in `TwoMachinesTests.test_a_delivery_two_machines_share_from_its_first_draft`
  (`tests/test_collab_two_machines.py`). `published = self.snapshots()` is read before `collab give --scope delivery`
  returns (V26-3947); `snapshots()` counts snapshots from either machine and ignores each request's auth (V26-3944);
  the full-health assertion checks only that b's log is non-empty, not that its entry's `head` is the head FX-2's
  merge produced (V26-3945). The tickets' comments of 2025-11-25 record what is already done.

No note in `docs/solutions/` covers the hub's member discovery or follow-up merges. Four bear on this work:
`integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md` (a hub cut with new fields
needs the viewer redeployed first), `integration-issues/carry-a-new-journal-id-field-by-origin-2026-12-09.md` (a new
field naming an entry is carried by origin), `integration-issues/upgrade-the-lead-before-writing-a-shared-record-2026-11-13.md`,
and `best-practices/set-new-binding-keys-after-their-release-is-applied-2026-11-20.md`.

## Scope

**V26-4234: the hub sees a member from its first preview.**

- A same-repository member's preview is found by its plan path, read from each preview folder's `preview.json`,
  without the plan file in the hub's tree.
- A member's progress reaches any clone through a small member card on its repository's remote (decision 1). The hub
  reads a cross-repository member's card from that repository's remote, so its row needs no hosted link; while the
  member is planning, its row's key links its plan's file on the forge, the path its keyless card is matched by.
- From `lead-init` the card names the delivery's page, and the hub follows it; an Epics row linking an older page is
  warned about.
- A keyed member with nothing found is `Proposed` with an `unfound` mark saying why.

**V26-4255: a member closed elsewhere reads Closed.** The close writes the card. A member closed on another machine
reads Closed or Ended from its card, through its hosted page when the card names one. One whose card can't be read
keeps its last built line and says where its archive lives.

**V26-4240: named waits.** `lead-wait-on` records a wait on a started story, holding its merge, or on the delivery,
holding its release. The live view lists them; `lead-close` warns while a release wait stands. The hub's reading of
them is V26-4263's.

**V26-4215: an approval holds merges.** An approval may gate `merge`, for named stories or all. While it waits, the
queue leaves those stories queued and serves the rest. Recording it done releases them on the next turn.

**V26-4263: the hub reads what a delivery waits on and its follow-ups** (filed before setup). Running lines list
`lead-wait-on` waits; a closed line keeps its release waits until it reads On main; a closed member's line names its
follow-up's progress.

**V26-4213: join an integration base by command.** `lead-setup KEY --base B` on an existing served base makes a
`lead/<KEY>` checkout at its remote tip, and every lead command reads that checkout's own delivery file, so no joining
lead checks out the base. A base that lacks the delivery's plan gets the default branch's copy with the join.
`retire_lead` keeps an unmerged local base branch.

**V26-4172: share a running delivery.** `lead-share` makes an unshared running record shared in place, first seat
holding every scope, then pushes its partition; `collab join` and `collab give` work as on a record opened shared.

**V26-4247: plans have one home.** The configuration names where plans live. A plan edit on the other branch is
refused at `lead-push` and at hand-off; a default-to-integration sync resolves plan conflicts to the home's side and
lists them; `lead-decide --supersedes` marks the plan passages a decision replaces, in the plan chapter.

**V26-4096 (items 2 to 4): a hub's plan revision, its local link and its credentials.** The hub reads plans from
their home; `program-view` prints the local hub's address; a hub watcher's request child holds no forge credential.

**V26-4095, with V26-4096 item 1: one hub folder.** One resolution, from the binding, used by `program-view`,
`render.py` and the live server.

**V26-4246: release readiness.** `program-ready` checks an integration base against the default branch: how far
behind, a dry-run merge's conflicts, each declared build and the full suite at the merge. The hub shows the result,
stale once either branch moves.

**V26-4245: follow-up after close.** `followup` takes existing pull requests of this repository, waits on each head's
pipeline and required reviews, re-arms on a push, merges them in order, and journals each step in a follow-up record
the hub links to the closed member.

**Pins.** V26-4208 (the close's archived mark through `finish_close`), V26-3944, V26-3945 and V26-3947 (the
two-machine class), V26-4084 (one republish per hub link), V26-4085 and V26-4086 (where a Go to row leads), V26-4091
(the program forge snapshot's timeout).

## Decisions recorded here

The program's decisions bind this epic (program plan, "Decisions recorded here"): its own integration base, asked at
setup (1); the absorbed epics (2); deferred pins re-read and closed when overtaken (3); one release per wave, a
candidate first when a shape changes (4); every wave on Olorin until this epic lands (5); known flakes proceed (6).

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

1. **A member card on the member's own remote carries its progress across machines and repositories.** The hub can
   read git remotes it can fetch; it can't read another machine's archive or discover an unlinked hosted page.
   - A card is `member-card/1`: `key` (null while planning), `plan` (repository-relative path), `slug`, `phase`
     (`planning`, `running`, `closed` or `ended`), `page` (the hosted page: the preview's while planning, the
     delivery's from its first accepted cut; null without hosted publishing), `at`, and once closed `closedAt`,
     `finishMet`, `stops`, `integration` and `archive` (`{machine, path}`, the hostname and archive folder where it
     closed). No token, no record content beyond these.
   - It is one JSON file in a commit on its own ref, `refs/agent-skills/cards/key/<KEY>` for a delivery and
     `refs/agent-skills/cards/plan/<slug>` for a preview, pushed fast-forward. Delivery keys can't collide with
     `cards`, so collab's `refs/agent-skills/<KEY>/<seat>` refs are untouched. A rejected push fetches the ref, builds
     on its tip and tries once more, then says so; it never fails the command.
   - Written by `plan-view` when its hosted preview publishes and its content changes; by `lead-init` and `lead-close`
     through `hub_after`; and by a new supervisor step, `card`, when the delivery's page or phase changes. A copy of
     the last card written is kept beside the flow log (`<KEY>.card.json`), so an unchanged card pushes nothing.
   - Written only where it can be read: when the plan belongs to a program plan in this repository
     (`program_plan_of`), or when `.agents/run-delivery.json`'s new `program.cards` is `true`, which a repository
     sets when its deliveries are members of another repository's program.
2. **What the hub reads, first match wins:** the live record, the local archive, the card (through its `page` when the
   page reads, else the card's own facts), the preview by plan path, the plan.
   - A card that says `closed` or `ended` outranks a local record that doesn't: a close is final, and the local
     record of a seat that handed delivery on can lag.
   - A card-only `running` member with no readable page reads `Idle` with the `stale` mark since the card's `at`:
     the hub says it can't see it live rather than guessing.
   - A `planning` card is never read through its `page` as a delivery cut: it draws a plan-side `Planning` line that
     links its `page`. Only a `running`, `closed` or `ended` card's page is read through `program_hosted`.
   - The hub fetches its own remote's cards in the fetch `build_program_view` already makes. For a member from another
     repository it fetches `refs/agent-skills/cards/*` from that repository's remote into
     `refs/agent-skills-peers/cards/<owner>/<name>/*` and reads them there, so another repository's `plan/<slug>`
     never overwrites this repository's card of the same slug, and `publish_card` never builds on a foreign tip. That
     remote's address is the hub remote's with the path's owner and name replaced by the row's (`owner/name`, or
     `name` under the hub's own owner), in the same scheme. A fetch that fails is a warning and the line stays as it
     would today.
   - A cross-repository member's card is matched by key, else by plan path. A planning card has `key: null`, so it is
     matched by the plan path its row's forge link names: a card matches when its `plan` is a suffix, on a path
     segment boundary, of everything after the link's file route (`blob/`, `-/blob/`, `src/`, `raw/` or `browse/`,
     the file routes `FORGE` admits). The ref is not split off, so a ref holding a slash (`blob/integrate/x/<path>`)
     still matches. When several cards match, the longest matching `plan` wins, as the most specific. A folder
     route (`tree/`) names no plan. So a cross-repository member is found while planning
     only when its row's key links its plan's file on the forge. A row whose key links a tracker page and no plan
     matches no planning card, and reads `Proposed` with `unfound` until a card with its key exists.
3. **The link moves by itself.** From the first card naming a delivery page, the hub follows that page. An Epics row
   whose own link differs from a newer card's page is drawn from the card, with a warning naming the row and the
   newer page; the table is never edited.
4. **"Not found" is a mark with a reason**, as epic 3's `page` mark carries `why` (epic 3 decision 17). A keyed
   member with no record, archive, card, preview or plan file reads `Proposed` with `{kind: "unfound", why}`; the
   validator allows `unfound` on a plan-side line, beside `stale`. The reason names what was looked for and where.
5. **A member card read once is kept.** The hub keeps the last card it read in `members/<KEY>/card.json`, and a line
   built from a card is kept by `previous_lines`/`kept_line` as a record's or archive's is. When nothing can be read,
   the kept line's warning names the card's `archive.machine` and `archive.path`. This covers cross-repository lines
   too: `build`'s kept-line lookup drops its `entry["plan"] is not None` guard, and `previous_lines` takes `card`
   beside `record` and `archive`. A cross-repository line can't be built from a record or an archive (`validate`
   refuses both), so the only cross-repository lines this keeps are card-built ones.
6. **One wait mechanism for named parties and merge-gating approvals** (V26-4240, V26-4215).
   - Two journal kinds: `wait.named` (`subject` a story key or none; data `on`, `text`, `holds`: `merge` or
     `release`, and for an approval's wait `approval` and optional `stories`) and `wait.cleared`, which answers it.
   - `lead-wait-on KEY --on PARTY --text TEXT` waits on a started story's merge. `lead-wait-on --on PARTY --text TEXT`
     waits on the delivery's release. `lead-wait-on --clear ENTRY` clears either. A party is one line of 1 to
     `HOLD_PARTY` characters, as `lead-hold`'s.
   - `lead-hold` keeps its refusal of a started story, which V26-4222 pins; its message gains one clause naming
     `lead-wait-on`.
   - A wait holds nothing but what `holds` says. It never pauses or reassigns a lane.
7. **A merge wait is the queue's to honour.** `delivery_state.merge_held(journal)` gives the subjects standing merge
   waits hold: a story wait's subject, an approval wait's `stories`, or every subject when an approval wait names
   none. A release wait holds no queue subject. `merge_queue.serve` leaves held subjects out of the subjects it
   takes, in every place it reads the queue, including epic 2's join during a slot wait (its decision 29, "with the
   filters it already applies"). A held row stays `queued` with no new state field; the line map derives "held for"
   from the journal.
8. **An approval says what it gates.** Approvals gain `gates` (`start`, the default, today's meaning, or `merge`) and
   `stories` (keys). `blocking` keeps its display meaning. `lead-init` journals a `wait.named` for each waiting
   merge-gating approval; `lead-plan approval ID --state done` journals `wait.cleared` for its standing wait, and
   `--state waiting` on a merge-gating approval journals a new one; `lead-plan approval ID --gates merge [--stories
   KEY...]` sets both and journals the wait. An approval's wait has `on` set to the approval's `who`, else `approval
   <id>`; a merge-gating approval needs an `id`, since `lead-plan approval` addresses it by one, and `lead-init`
   refuses one without, naming it. An approval's wait clears only through `lead-plan approval`:
   `lead-wait-on --clear` refuses it, naming that command. A story an approval names that the delivery doesn't have is
   refused by `lead-plan` and `lead-init`, and doctor's new `approvals` row reports one a hand edit left.
9. **V26-4084: an archived member's crumb is not refreshed when a neighbour later gains a page.** The archive keeps
   its one republish per hub link. Its unlinked neighbour step and Go to row open the hub, which is current (V26-4085
   pins that). Republishing archives on every neighbour change would multiply hosted writes for a crumb the hub
   already covers.
10. **Named waits on the views.** Each standing wait is a "Needs you" item of kind `namedWait`, `who: operator`
    (only the operator can chase an outside party). A merge wait's item holds the close; a release wait's doesn't.
    So epic 6's parking (its decision 11) parks a delivery that waits only on named parties, once its in-flight test
    leaves out a queued row a merge wait holds; that one condition in epic 6's `parked_by` is edited here. The hub
    reads `namedWait` items as waits, not as the operator's own needs, so a line waiting on Finance reads Waiting on
    Finance, not Needs you (V26-4263).
11. **A release wait outlives the close on the hub, and ends with the release.** `lead-close` warns naming each
    standing release wait and its party, journals nothing more, and lists them in `closed.json`'s leftovers. The
    hub's closed line keeps them as `waitingOn` while it reads Closed, Ended or In QA, and drops them once it reads
    On main. The validator allows `waitingOn` on a closed line other than On main. No command clears a wait in an
    archive.
12. **Joining a base needs no base checkout** (V26-4213's "remove the need"). `lead-setup KEY --base B`, where `B` is a
    served base other than the binding's own that exists on the remote, makes the lead checkout at
    `lane_checkout(KEY)` on a new branch `lead/<KEY>` at `<remote>/B`'s tip, and drafts there. `shelf_for` reads the
    working tree for a checkout on `lead/<KEY>` whose own `<deliveries>/<KEY>.json` names a base the binding serves.
    `lead-push` from it publishes fast-forward under the merge slot, as today. A setup that finds `B` checked out in
    another worktree goes on, and says which. When `B`'s tip lacks the delivery's plan and the default branch's tip
    has it, the join commits the default branch's blob of the plan (and of its review record, when there is one) on
    `lead/<KEY>` before it drafts, so the draft reads the plan and the push carries it byte-equal to the default
    branch's; decision 14 exempts that commit. `retire_lead` deletes a local base branch only when its tip is merged
    into the target, and says what it kept or deleted. `adopting.md` documents the join, and says
    `RUN_DELIVERY_LOCAL=1` is not the way to join a shared base.
13. **Sharing in place stamps origins, and changes nothing else.** `lead-share` runs from the lead checkout while the
    record is unshared. Under the state lock, the state tool's new `share` writes `meta.collab` (the key, this
    checkout's seat as the first, admitted approver, holding every scope), gives each existing journal entry
    `origin: {seat, seq: id}` in one atomic rewrite of `journal.jsonl`, writes every current value's field origin as
    that seat's last entry, and journals `record.shared` and `seat.admitted`. Ids, kinds, data, times and links are
    byte-equal; only `origin` is added. Then it pushes the partition. Sharing a shared record is refused, naming it.
    Rejected alternative: reading a missing origin as the first seat's everywhere, which touches every reader of
    `origin` and leaves two shapes of shared record.
14. **Plans' home is configuration.** `.agents/run-delivery.json` gains `plans: {folder, home}`: `folder` defaults to
    `docs/plans`; `home` is `default` or `integration`, and absent means no rule, as today.
    - `default`: a plan is edited only on the default branch. `lead-push` to another base and a lane's `handoff` onto
      another base refuse a change under `folder`, naming the home and saying to land it through the default branch.
    - `integration`: a delivery's plan is edited on its integration base, and the default branch gets it with the
      integration's landing. The program plan, which spans several bases, lives on the default branch either way.
    - The workflow's own plan writes are exempt under either home. A commit the delivery's `lead-plan` or
      `lead-add-lane` made (subject `<KEY>: plan change ...` or `<KEY>: add lane ...`) whose every changed path is in
      the `own` set `check_lead_plan_commits` uses (the delivery's own file and its plan) or is that plan's review
      record is not refused by `plan_home_refusal`. So `lead-plan change --amendment` and `lead-add-lane` on an
      integration delivery under `default` still push, and the record and the base agree. The subject's key must be
      this delivery's, and a commit with any other path under `folder` is refused, naming that path.
    - Bringing the home's copy is not editing it, so it is exempt too. A commit whose only change under `folder` adds
      or updates the delivery's own plan, and its review record, to the default branch's blob of the same path (read
      at `<remote>/<default>` when the guard runs) is not refused by `plan_home_refusal`, whatever its subject. This
      is how a delivery joins a base that lacks its plan (decision 12). A copy whose bytes differ from the default
      branch's is an edit, and is refused.
    - A default-to-integration `lead-sync` resolves every conflicted file under `folder` to the home's side (the
      default branch's for `default`, the integration base's for `integration`) and lists them, beside
      `resolve_move_provenance`; any other conflict stops for the lead as today, with the plan files already
      resolved. This is wider than the ticket's "only conflicts" and meets it.
    - One exception keeps the workflow's amendments: under `default`, a conflict in the delivery's own plan where the
      integration side has an exempt commit since the merge base is not resolved. The sync stops for the lead, naming
      the plan file and that commit, rather than taking the default branch's side and dropping the amendment
      markers the plan chapter reads. Only a `lead-plan` or `lead-add-lane` commit counts here: a brought copy of the
      default branch's plan is no amendment, and a conflict over it resolves to the default branch's side.
15. **Supersession is a decision's field.** `lead-decide --supersedes HEADING` (repeatable) names a `## ` or `### `
    heading of the delivery's plan, refused when the plan has none such; `decision.recorded` gains `supersedes`. The
    plan chapter marks a superseded story or the Finish line block "Superseded by decision <id>", and lists other
    superseded headings at its top.
16. **The hub reads plans from their home.** With `plans.home` set, `build_program_view` reads the program plan, and
    each same-repository member's plan and review record, from `<remote>/<default>` (and a member's plan from its
    integration base's tip under `integration`), wherever the hub is built. Without it, the working tree, as today.
    That settles which tree owns a hub: the home's tip.
17. **One hub folder.** `views_common.programs_folder(root, binding)` is the one resolution: `render.py` and
    `run_delivery.hub_folder` both call it (render.py's own moves there), `render_state.py`'s route passes
    `--binding` with the binding the live server was started with, and `program_key` reads that one folder.
18. **`program-ready` is a command the program lead runs**, not a close step: it runs a full suite.
    - `program-ready --plan PATH [--base BRANCH]`. `--base` defaults to the one integration branch every member
      line that names one shares, and is refused naming them when they differ.
    - It fetches, counts the commits `--base` lacks from the default branch, and merges the default branch into a
      temporary detached checkout of `--base` under the work folder. Plan files resolve as decision 14 says. Any other
      conflict lists its files and ends the run there: no build or suite runs on a conflicted tree.
    - On a clean merge it commits the merge in that checkout with a tool identity, runs each build
      `.agents/run-delivery.json`'s `program.builds` declares (`{id, argv, cwd?, timeoutSeconds}`), then the
      binding's `fullHealth` with its budget, under the same machine claim `lead-suite` takes. Each failure keeps its
      whole log beside the result and its last lines in it.
    - It writes `ready.json` (`program-ready/1`) in the hub's folder: `base`, `default`, `baseHead`, `defaultHead`,
      `behind`, `conflicts`, `builds`, `suite`, `at`; removes its checkout; and rebuilds the hub.
    - The hub's `program.ready` reads it: `ready` when nothing failed, `failing` naming each failing item, `stale`
      once either remote head differs from the one recorded, `unchecked` with none.
    - plan-work's "Plan Format for a Program" says a program plan's Finish line names the base as release-ready, met
      only by a `ready` reading that isn't stale. Nothing else reads a program's finish line.
19. **A follow-up is its own small delivery record.**
    - `followup start KEY --of EPIC --base BRANCH --pr URL... [--after URL...]` opens a record at
      `record_apart(KEY)` with the state tool's `init`. `KEY` is the follow-up's own tracker item, and `meta.followUp`
      is `{of, base, prs: [{url, order, after?, head?, state, why?}]}`.
    - The `--pr` URLs merge in the order given, each after the one before. `--after` names pull requests, in this
      repository or another, that must read merged before the first is merged.
    - `followup run KEY` runs in the foreground until every pull request merged or one stopped, and resumes from the
      record when run again.
    - The record is not under `<work>/deliveries/EPIC/`, so the hub never reads it as the member's own record.
20. **A follow-up's gates are a story's.** For each pull request in turn, `followup run` reads its head and calls
    `review_gate` (as epic 2 and epic 6 leave it) through a `--url` form that `pr-review-current` gains beside
    `--branch`, waiting until the pipeline and every required review are current. A push re-arms the wait at the new
    head, journalled. It merges through the forge adapter's `merge --url --head`, so a head that moved is never merged.
    - A blocking verdict, a failed pipeline, or a merge the forge refuses (behind its base, say) stops that pull
      request with the forge's words; the ones after it keep waiting.
    - It never pushes to a pull request's branch.
    - Journal kinds: `followup.opened`, `followup.reviewed` (`url`, `head`, `verdict`), `followup.merged` and
      `followup.stopped`.
    - It merges only pull requests of this repository: another repository's is named only by `--after`, read through
      the forge's `get --url`. V26-4245's two-repository case is two follow-ups, the second naming the first's pull
      request with `--after`. Its forge calls go through epic 6's shared budget, as every adapter call does.
21. **Three lanes, split by function** (see Units and order and Shared resources). Lane 1 owns the hub: `program.py`,
    `program_state.py`, `program.js`, the `program_*` and `hub_*` functions, cards, `program-ready` and one line of
    `hosted.child_transport`. Lane 2 owns
    waits, approvals and plan homes: `needs_you`, `lead_close`, `lead_init`, `plan_approval`, `merge_queue.serve`,
    `push_guards`, `handoff`, `lead_sync`, `lead_decide`, the line map. Lane 3 owns sharing, bases and follow-ups:
    `collab.py`, `lead_share`, `shelf_for`, `lead_setup`'s join, `retire_lead`, `followup`, `review_gate`. V26-4263 is
    lane 1's because it edits the program files; it waits on lane 2's V26-4240 and lane 3's V26-4245.
22. **Decision 5 (machines) after this epic.** This epic runs on Olorin, as decision 5 says. Once its release is
    applied, a lead can share a running delivery with a second machine (V26-4172) and the hub reads every member
    wherever it closed (V26-4255), which is the condition decision 5 named. Wave 4 is the program's last, so no later
    wave of this program moves machines; the program's last finish-line condition, "the hub showing every epic Closed,
    on the machine the hub is read from", is then met from the members' cards on any machine.
23. **The plan-work seam with epic 8.** Epic 8 owns "Bound the Plan", "Plan Format for a Delivery" and the template;
    this epic owns "Handoff" (V26-4247: where a plan is saved and edited, its home) and "Plan Format for a Program"
    (V26-4234, V26-4255, V26-4246: cards, the `unfound` mark, release waits, readiness), as epic 8's decision 6 says.
    Confirmed. Epic 8's template names no plans folder, so a home of `default` or `integration` needs nothing from it.

## Out of scope

- Clearing a wait inside an archive, or editing a closed delivery's archived record.
- A follow-up that merges another repository's pull request, re-syncs a pull request onto its base, or pushes to a
  branch.
- A hosted-viewer registry of members; cards live on git remotes.
- Running `program-ready` by itself when the last member closes, or from CI.
- Setting `plans`, `program.builds` or `program.cards` in this repository's own `.agents/run-delivery.json`; that
  follows the release's application here (approval handoff 4).
- Program-level waits that belong to no delivery.
- Changing how plan-time collaboration (`plan-open`) works.
- Pushing a program's attention to its session (epic 3's `program-wait`); this epic adds no wake for a card or a
  readiness result.

## Finish line

1. A same-repository member whose plan exists only in a lead worktree, with a published preview in the main checkout,
   reads Planning on the hub and its line opens the preview.
2. A cross-repository member whose Epics row's key links its plan's file on the forge, with a published preview and
   no hosted link in the row, reads Planning and links the preview, read from its card on its repository's remote,
   matched by that plan path.
3. That member runs `lead-init`: within one hub pass its line links the delivery's page, with no edit to the program
   plan; a row still linking the old preview is drawn from the card, with a warning that its link is out of date.
4. A keyed member with nothing findable reads Proposed with an `unfound` mark naming why, including a
   cross-repository row whose key links a tracker page and no plan.
5. A member closed in another clone, with its own work folder and archive, reads Closed on the hub built in the first
   clone, from its card. With its card unreadable afterwards, its line keeps what it last read and the warning names
   the card's archive machine and path.
6. A started story carries a merge wait without leaving its lane's state; the queue leaves it queued while the rest
   merge; clearing the wait merges it with no restart. A release wait shows on the live view, `lead-close` warns naming
   its party, and the closed line keeps it until it reads On main.
7. An accepted story under a waiting merge-gating approval doesn't merge while the supervisor and queue keep running;
   `lead-plan approval ID --state done` merges it on the next turn; the live view shows "held for" with the party;
   doctor reports an approval naming a story the delivery lacks.
8. A second delivery joins an existing integration base with `lead-setup KEY --base B`, `lead-push`, `lead-init` and
   `lead-brief` while another checkout holds `B`, and no checkout of `B` is made. With `plans.home: default` and `B`
   lacking the delivery's plan, the join succeeds and `lead-push` publishes the plan byte-equal to the default
   branch's.
9. A running unshared delivery with stories in flight is shared with `lead-share`; a second clone joins, is admitted
   and is given a lane; the journal's entries are byte-equal but for `origin`, and the hosted identity is unchanged.
10. With `plans.home: default`, a plan edit pushed or handed off onto an integration base is refused naming the home;
    a default-to-integration sync conflicting in a plan file resolves it to the default branch's side and lists it;
    `lead-plan change --amendment` on an integration delivery still pushes; a decision with `--supersedes` shows its
    passage marked in the plan chapter.
11. `program-ready` on a base behind the default branch with a conflict shows both on the hub, with the conflicting
    files; a build failing at the merged tree is named with its error; a clean pass reads `ready` and goes `stale`
    when either branch moves.
12. Two follow-up pull requests in order each wait for their pipeline and required review and merge in order; a push
    re-arms the wait; a blocking verdict stops that one and leaves the next waiting; the record and the hub show
    each.
13. Every pin item is pinned by a test that fails when its behaviour is removed, or closed as obsolete with its reason.
14. The journal-kinds registry, the schemas, the hub's schemas and the guides list every new kind, field and key, and
    their pins pass.
15. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4095, V26-4091, V26-4084, V26-4085, V26-4086, V26-4234, V26-4255, V26-4096, V26-4246, V26-4263 | `skills/delivery-views/scripts/program.py`, `skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/render.py`, `skills/delivery-views/scripts/views_common.py`, `skills/delivery-views/scripts/hosted.py`, `skills/delivery-views/scripts/public_projection.py`, `skills/delivery-views/assets/program.js`, `skills/delivery-views/assets/program.css`, `skills/delivery-views/references/program.schema.json`, `skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/delivery-views/references/member-card.schema.json`, `skills/delivery-views/SKILL.md`, `skills/orchestrate-work/scripts/render_state.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/plan-work/SKILL.md`, `hosted/delivery-viewer/`, `tests/test_program_view.py`, `tests/test_program_state.py`, `tests/test_run_delivery_plan_preview.py`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted.py`, `tests/test_program_hub_docs.py`, `tests/test_orchestration_render.py`, `tests/test_collab_colead_runtime.py`, `tests/test_declared_mechanics_corpus.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4240, V26-4215, V26-4247 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/delivery-views/scripts/views_common.py`, `skills/delivery-views/references/delivery-plan.schema.json`, `skills/delivery-views/assets/line-map.js`, `skills/delivery-views/assets/line-map.css`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`, `skills/plan-work/SKILL.md`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py`, `tests/test_lead_plan_changes.py`, `tests/test_delivery_views_plan.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_waits.py`, `tests/test_needs_kinds_docs.py`, `tests/test_declared_mechanics_corpus.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 3 | V26-4208, V26-3947, V26-3944, V26-3945, V26-4172, V26-4213, V26-4245 | `skills/orchestrate-work/scripts/collab.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/references/config.md`, `tests/test_collab_partitions.py`, `tests/test_collab_two_machines.py`, `tests/test_collab_colead_runtime.py`, `tests/test_run_delivery_compounding.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/`, `provenance.lock.json` |

`skills/delivery-views/references/member-card.schema.json` is new; every other path exists at `0e386d19`. No Python
test module, script or catalogue check is added: new cases join existing classes, so no catalogue entry, registry
list or lock output is added by hand except the schema, which V26-4234 adds to delivery-views' outputs in
`provenance.lock.json` before the writer runs. Shared files are split by function under Shared resources. Lane 1's
V26-4096 waits on lane 2's V26-4247 and its V26-4263 on lane 2's V26-4240 and lane 3's V26-4245; V26-4246 waits on
V26-4247 for its plan-conflict resolver. Lane 3's V26-4213 waits on lane 2's V26-4247 for the exemption its join
under `plans.home: default` pushes through. V26-4263 is a placeholder key, filed before setup (see Tracker changes).

## Stories

### V26-4095. Serve a program's hub from the folder the binding names, through one resolution

Lane 1, tier 1, not blocked. Test-first. Files: `skills/delivery-views/scripts/views_common.py`,
`skills/delivery-views/scripts/render.py`, `skills/orchestrate-work/scripts/render_state.py`,
`skills/run-delivery/scripts/run_delivery.py`, `tests/test_program_view.py`, `tests/test_orchestration_render.py`,
`tests/test_run_delivery_plan_preview.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Carries V26-4096's first item (one hub-folder resolution).

**Design.** Decision 17.

- `programs_folder` moves from `render.py` to `views_common.py` unchanged; `render.py` imports it.
- `run_delivery.hub_folder` returns `views_common.programs_folder(c.main, c.binding) / <folder name>` through the
  release's delivery-views scripts (`plan_validator(c)` already puts them on the path), and keeps its own result for a
  repository outside git as today.
- `render_state.py`'s `/program/` route adds `--binding <path>` when the live server was started with one, the path
  `_live_flags` already knows, and `program_key` stats the resolved folder's `*/program.json` in place of the glob.

**Test scenarios.**

- `render.py program --folder NAME --binding B` with `B`'s `workRoot` at `.worktrees/x`: reads the hub under
  `.worktrees/program/NAME`. A binding with no `workRoot`: `.orchestration/program/NAME`.
- `hub_folder` and `programs_folder` agree for both bindings (in-process, one `subTest` each).
- The live route, started with a binding whose `workRoot` is not the default, serves a hub built there, and a 503
  without one. Joins the class in `tests/test_orchestration_render.py` that already starts the live server; no new
  server.

### V26-4091. Pin the program forge snapshot's timeout from the binding

Lane 1, tier 1, after V26-4095. Test-first. Files: `tests/test_run_delivery_plan_preview.py`.

Narrowed to its first gap (see Tracker changes); carries V26-4087's optional timeout branch.

**Test scenarios.** In-process over `program_forge_argv` and `program_forge_snapshot`, with `run` patched:

- A binding's `state.forgeSnapshot.timeoutSeconds` of 7 reaches `run(..., timeout=7)`; with none, 60.
- `run` raising `TimeoutExpired`: the warning reads "timed out after 7s; kept the last forge.json", and `forge.json` is
  the earlier bytes.

### V26-4084. Pin one republish per hub link, whatever a neighbour later becomes

Lane 1, tier 1, after V26-4091. Characterization-first. Files: `tests/test_run_delivery_hosted.py`.

**Design.** Decision 9. No code changes.

**Test scenarios.** In `ProgramLinkTests`, on its archived-member fixture: an archived member republished once with its
hub link; its neighbour then gains a hosted page and the hub's pass runs `program_links` again; no second
`hosted_call` is made for the archive, and `hosted-program-republish.json` is unchanged.

### V26-4085. Pin that an unlinked member's Go to row opens the hub, or nothing without one

Lane 1, tier 1, after V26-4084. Test-first. Files: `tests/delivery_views_page/program-crumb.test.mjs`.

**Test scenarios.** Choose the row (keyboard Enter on the launcher row) and observe the navigation the page asks for,
through the support helper's recorded location: with a followable hub, the hub's address; with a hub link the crumb
may not follow, no navigation.

### V26-4086. Pin that a held member's Go to row opens that member's own page

Lane 1, tier 1, after V26-4085. Test-first. Files: `tests/delivery_views_page/program-crumb.test.mjs`.

**Test scenarios.** Locally, choosing a held member's row navigates to its live view's address; hosted, to its `/d/`
page; never to the hub.

### V26-4234. Show members while they're being planned, and move a member's link from preview to delivery by itself

Lane 1, tier 1, after V26-4086. Test-first. Files: `skills/delivery-views/scripts/program.py`,
`skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/public_projection.py`,
`skills/delivery-views/assets/program.js`, `skills/delivery-views/assets/program.css`,
`skills/delivery-views/references/program.schema.json`,
`skills/delivery-views/references/hosted-program-snapshot.schema.json`,
`skills/delivery-views/references/member-card.schema.json`, `skills/delivery-views/SKILL.md`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `skills/plan-work/SKILL.md`, `hosted/delivery-viewer/`,
`tests/test_program_view.py`, `tests/test_program_state.py`, `tests/test_run_delivery_plan_preview.py`,
`tests/test_run_delivery_hosted.py`, `tests/test_program_hub_docs.py`, `tests/test_collab_colead_runtime.py`,
`tests/delivery_views_page/program-page.test.mjs`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 1 to 4.

- **Preview by plan path.** `program_found` reads `<work>/plan-preview/*/preview.json` and takes the one whose `plan`
  equals the row's plan path, when reading the plan for its slug finds no preview.
- **Planning without the plan file.** `build` passes the row's plan path to `find` whether or not the plan file reads
  (today it passes `None` when `read` returns nothing, and `program_found` returns `none` before any preview lookup).
  `plan_state` takes the found source: a line whose `found` is `preview`, or a planning card (below), reads `Planning`
  though its plan file is absent from the hub's tree. `validate`'s plan-side state rule accepts `Planning` for such a
  line, and its "a plan or preview source needs the plan file" rule keeps only `plan`.
- **Cards.** A new `member_card(c, phase)` builds the card; `publish_card(c, card)` commits it with `mktree` and
  `commit-tree` (as `collab.commit_partition` does) and pushes it fast-forward. Callers: `plan-view`'s hosted preview
  publish; `hub_after` for `lead-init` and `lead-close`; a new supervisor step, `card`, last in `Supervisor.one_pass`'s
  steps, which writes only when the page or phase differs from `<KEY>.card.json`. The step gets its row in the step
  table `StepTableTests` pins (`tests/test_collab_colead_runtime.py`), run on the delivery holder's machine
  (`SHARED_STEPS` gains `card: delivery`).
- **Reading cards.** `build_program_view` adds `+refs/agent-skills/cards/*:refs/agent-skills/cards/*` to its fetch.
  A new pure `card_remote(hub_remote, repository)` gives decision 2's address of a member repository's remote. A new
  `program_card(c, hub, key, plan, repository)` reads the member's card (own remote's refs, or, for another
  repository, the ones fetched into `refs/agent-skills-peers/cards/<owner>/<name>/*`), keeps it in
  `members/<KEY>/card.json`, and, with a `page` on a card that isn't `planning`, reads the page through
  `program_hosted`. `program_found` gains the `card` source between archive and preview; `build` takes a card found
  for a cross-repository row before the row's own link, and warns when they differ (decision 3). A cross-repository
  row's text for matching a keyless card comes from a new `forge_plan_path(link)` beside `FORGE`: everything after
  the link's file route, or none for a folder route or a link that isn't a forge file. A card matches when its `plan`
  is a suffix of that text on a path segment boundary (decision 2).
- **A planning card is plan-side.** Its `found` is `{source: "card", phase: "planning", page}`. A new
  `delivered(found)` (source in `DELIVERED_SOURCES` and not a planning card) replaces the bare membership test in
  `build` and `validate`. `validate`'s cross-repository rule accepts `card` beside `hosted`, `plan` and `none`, and
  `plan_state` gives `Planning` for a planning card, linking its `page`.
- **State from a card.** A new pure `program_state.card_facts(card, now)` gives `record_facts`' shape from a card:
  closed and `finishMet` from `phase`, `stops`, `integration`, no needs or waits; a `running` card's `lastEntry` and
  `listAt` are its `at`, so a card older than `STALE_SECONDS` draws `stale`. `program.SOURCES` and
  `DELIVERED_SOURCES` gain `card`.
- **Not found.** `MARKS` gains `unfound`; marks may carry `why` (as epic 3's decision 17 gives `page`); `validate`
  allows `unfound` on a plan-side line. `build` adds it to a keyed member whose `found` is `none`, with why: "no
  record, archive or preview here, no card on <remote>, and no plan at <path>".
- **Views.** `program.js` words `unfound` and a card-read line's source. The two program schemas take the new source,
  mark and `why`; `public_projection.project_program` carries them. The hosted viewer's program cut validation follows
  the schema.
- **Docs.** plan-work's "Plan Format for a Program" says a member is found by its card and a preview by its plan path,
  that a link moves by itself, and what `unfound` means; `config.md` names `program.cards`; the skill page's
  `program-view` row says the hub reads cards; `skills/delivery-views/SKILL.md`'s hub section the same.

**Extension pins this story owns.** `MARKS` and the mark-kind enums wherever `tests/test_program_state.py`,
`tests/test_program_view.py` and the hub page tests list them; `SOURCES` in `ContractTests`; `validate`'s plan-side
state rule, its preview-needs-the-plan-file rule and its cross-repository source rule, wherever `ContractTests` and
`CrossRepositoryTests` assert them; the hub doc pins in `tests/test_program_hub_docs.py`; the supervisor step table.

**Test scenarios.**

- In-process over `program.build` (`MembershipTests`, `CrossRepositoryTests`, with `Repository`'s `find` and `hosted`
  stubs): a plan absent from the tree with a preview found by plan path reads Planning, and the document passes
  `validate`; a cross-repository keyless planning card, matched by the plan path its row's forge link names, with a
  preview page and no hosted link in the row, reads Planning, linking the preview, and its page is never read as a
  cut: the `hosted` stub standing for `program_hosted` is never called; a card naming a delivery page and a row
  linking the preview reads from the card, with the warning; a keyed member with nothing reads Proposed with
  `unfound` and its why; a cross-repository row whose key links a tracker page and no plan, with only a keyless
  planning card on its remote, reads Proposed with `unfound`.
- In-process over `program_found`, with `program_record` and `program_card` patched: a running local record and a
  running card read from the record, with no `stale` mark.
- `card_remote`, in-process, one `subTest` each: a row naming `owner/name` and one naming a bare `name` (under the
  hub's own owner), over an `https://` and a `file://` hub remote, each giving the member's address in the same
  scheme.
- `forge_plan_path`, one `subTest` per file route `FORGE` admits (`blob`, `-/blob`, `src`, `raw`, `browse`): each
  link matches a card whose `plan` is `docs/plans/x.md`. A `blob/integrate/x/docs/plans/x.md` link (a ref holding a
  slash) matches the same card. A `tree/` (folder) link and a tracker page give none. A card whose `plan` is
  `plans/x.md` does not match a `blob/main/docs/myplans/x.md` link (segment boundary). With cards whose `plan` is
  `x.md` and `docs/plans/x.md`, a `blob/main/docs/plans/x.md` link reads the `docs/plans/x.md` card.
- `card_step`, in-process in `tests/test_run_delivery_hosted.py` with `publish_card` patched: with `<KEY>.card.json`
  naming the preview page and the delivery now holding a delivery page, it pushes one card naming the delivery page; run
  again unchanged, it pushes nothing; with phase `running` moved to `closed`, it pushes.
- `card_facts` (`StatesFromRecordsTests`): closed with `finishMet` true reads Closed, false Ended; running and older
  than an hour reads Idle with `stale`.
- In `ProgramViewTests` (`tests/test_run_delivery_plan_preview.py`), on its repository and bare origin: a member clone
  runs `lead-init` with `program.cards` set; one `program-view` in the main clone reads its card and links its page.
  A lead worktree's plan with a preview in the main checkout reads Planning and opens the preview. A
  cross-repository member with no row link: its card is pushed to a second bare `file://` origin in the fixture's
  temporary folder, which `card_remote` must derive from the hub's own remote; one `program-view` fetches it for real
  into `refs/agent-skills-peers/cards/<owner>/<name>/` and reads the line from it. On the same row, the hub's own
  repository also has a member with the same slug, whose card at `refs/agent-skills/cards/plan/<slug>` has a different
  `page`. After the build, the own ref's commit is unchanged, each line links its own card's `page`, and a following
  `publish_card` for the own member builds on the own ref's tip.
- `publish_card`: an unchanged card pushes nothing; a rejected push builds on the fetched tip once; a failure is said
  and the command's exit is unchanged.
- Page (`program-page.test.mjs`): an `unfound` line says "Not found" and its why.

### V26-4255. Read a member closed on another machine

Lane 1, tier 1, after V26-4234. Test-first. Files: `skills/delivery-views/scripts/program.py`,
`skills/delivery-views/scripts/program_state.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/plan-work/SKILL.md`, `tests/test_program_view.py`, `tests/test_run_delivery_plan_preview.py`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decisions 2 and 5.

- `lead-close`'s card (through `hub_after`) carries `closed` or `ended`, `closedAt`, `finishMet`, `stops`,
  `integration` and `archive` (`socket.gethostname()` and the archive folder).
- `program_found` lets a closed card outrank a live record that isn't closed.
- `previous_lines` keeps a card-built line; `kept_line`'s warning, when nothing reads, names the kept card's
  `archive.machine` and `archive.path`. `build`'s kept-line lookup drops its `entry["plan"] is not None` guard, so a
  card-built cross-repository line is kept too (decision 5).
- plan-work's "Plan Format for a Program" says a member closed anywhere reads Closed from its card.

**Test scenarios.** In `ProgramViewTests`, on its fixture's bare origin, with a second clone standing for the other
machine: its own work folder, archive folder and `HOME`.

- The second clone runs a member's close (the fixture's `closed` helper, through `hub_after` with cards on); the main
  clone has no record or archive of it; `program-view` there reads Closed, then Ended for a close with a finish line
  unmet.
- The card ref is deleted on the origin after one build: the next build keeps the Closed line, and its warning names
  the other clone's machine and archive path.
- A local record still running and a card saying closed: Closed.
- In-process (`MembershipTests`): a `card` source with a closed card is drawn Closed with no `stale` mark.
- In-process (`CrossRepositoryTests`): a cross-repository line built from a closed card, then a build where nothing
  reads, keeps Closed and its warning names the card's archive machine and path; a cross-repository line built from
  its row alone is not kept, as today.

### V26-4096. Read a hub's plans from their home, print the local hub's address, and keep forge credentials from the hub's request child

Lane 1, tier 1, after V26-4255 and V26-4247. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/hosted.py`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery_plan_preview.py`,
`tests/test_delivery_views_hosted.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

Items 2 to 4 of the ticket; item 1 is V26-4095's.

**Design.** Decision 16.

- `build_program_view`'s `read` and its sibling-plan scan read through a `Shelf` at the home's remote tip when
  `plans.home` is set (`default`: `<remote>/<default>`; a member's plan under `integration`: its integration branch's
  tip); otherwise the working tree.
- `program_view_command` prints `program-view: local hub: <address>/program/<folder>/` when a live server is
  registered for the repository (the `verified_entries` the live route reads), else one line naming the live view
  command that starts it.
- `hosted.child_transport` also removes `forge_credentials(arguments, inputs)` from the request child's environment,
  keeping the publishing token: one line, the environment comprehension. Read at `0e386d19`, it removes only
  `scrubEnv`'s names, so a forge credential `scrubEnv` doesn't list leaks to the request child today.

**Test scenarios.**

- With `plans.home: default` and a working tree whose program plan differs from `origin/main`'s: the hub's lines
  follow `origin/main`'s. Without the key: the working tree's, as today.
- `program-view` with a registered live server prints its hub address; with none, the start line.
- `child_transport` under a hub watcher, driven from the forge spec: the binding's `state.forgeSnapshot` argv names
  `--token-env GH_TOKEN`, so `forge_credentials` names `GH_TOKEN`, and `scrubEnv` does not list it; with `GH_TOKEN`
  and the publishing token in the environment, the request child's environment lacks `GH_TOKEN` and keeps
  `tokenEnv`. In-process in `tests/test_delivery_views_hosted.py`, `Popen` patched. Read against the base, this row
  fails, which is why the `hosted.py` line is in this story; the lane proves it red before the change.

### V26-4246. Check an integration base's release readiness and show it on the hub

Lane 1, tier 1, after V26-4096. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/program.py`, `skills/delivery-views/scripts/program_state.py`,
`skills/delivery-views/scripts/public_projection.py`, `skills/delivery-views/assets/program.js`,
`skills/delivery-views/references/program.schema.json`,
`skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/delivery-views/SKILL.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/plan-work/SKILL.md`,
`hosted/delivery-viewer/`, `tests/test_program_view.py`, `tests/test_run_delivery_plan_preview.py`,
`tests/test_program_hub_docs.py`, `tests/delivery_views_page/program-page.test.mjs`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 18.

- `program_ready_command(args)` and its parser entry. The dry-run checkout sits at
  `<work>/program-ready/<folder>-<random>/checkout`, with an `owner.json` (`pid`, `pidStarted`, `startedAt`) as
  `lead-suite`'s does, so the supervisor's cleanup and the queue's work-folder guard judge it alive or left behind
  as they judge a suite folder (epic 5's alive-or-left-behind helper).
- Plan-file conflicts resolve through lane 2's `resolve_move_plans` (V26-4247), called on the dry run's merge.
- `build` reads `ready.json` and the two remote heads (passed in by `build_program_view`, from its fetch) into
  `program.ready`; `validate` checks it; `program.js` draws the "Ready for release" line with each failing item.
- `config.md` names `program.builds`; plan-work's "Plan Format for a Program" says the readiness finish line.

**Test scenarios.** In `ProgramViewTests`, on its repository (a tiny `fullHealth` and builds that are shell
one-liners):

- A base two commits behind with a conflict in a source file: `behind` 2, the file listed, no build or suite run,
  the hub line names both.
- A clean merge with one build exiting 1: `failing`, naming the build and its error's last line; the suite ran.
- A clean merge with every build passing and a one-line `fullHealth` exiting 1: `failing`, naming the suite.
- A clean pass: `ready`; a new commit on the default branch, then `program-view`: `stale`. Again from a clean pass, a
  new commit on `--base`, then `program-view`: `stale`.
- A conflict only in a plan file with `plans.home: default`: resolved to the default side and listed, and the run goes
  on.
- A conflict in a member's own plan with `plans.home: default`, where the base carries that member's exempt `lead-plan
  change --amendment` commit since the merge base: the plan file is listed as a conflict, and no build or suite
  runs.
- `--base` omitted with two member branches: refused, naming both.
- Page: the Ready line in each state.

### V26-4263. Show a delivery's named waits and follow-ups on the hub

Lane 1, tier 1, after V26-4246, V26-4240 and V26-4245. Test-first. Files:
`skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/program.py`,
`skills/delivery-views/scripts/public_projection.py`, `skills/delivery-views/assets/program.js`,
`skills/delivery-views/references/program.schema.json`,
`skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/SKILL.md`, `skills/plan-work/SKILL.md`, `hosted/delivery-viewer/`,
`tests/test_program_state.py`, `tests/test_program_view.py`, `tests/delivery_views_page/program-page.test.mjs`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

Filed before setup (see Tracker changes). It carries V26-4240's hub criteria.

**Design.** Decisions 10, 11 and 19.

- `named_waits` reads standing `wait.named` entries' `on`, from their entry's time, beside `story.held`.
- `record_facts` leaves `namedWait` items out of `needs`, and keeps a closed record's standing release waits as
  `releaseWaits`. `line` keeps them on a closed line unless it reads On main.
- `validate` takes `waitingOn` on a closed line other than On main.
- `program_found` finds follow-up records whose `meta.followUp.of` is the member's key, under `<work>/deliveries/*/`,
  and the line gains `followUp: {key, merged, total, state}`, which `program.js` draws on a closed line.

**Test scenarios.**

- `program_state` in-process: a running record with a story wait on Finance reads Waiting on Finance, not Needs you;
  a closed record with a standing release wait reads Closed with `waitingOn` Finance; with a release On main, none.
- `build`: a closed member with a follow-up record of two pull requests, one merged, draws `followUp` 1 of 2.
- Page: a closed line's wait and follow-up.

### V26-4240. Named waits for a started story and for the delivery itself

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `skills/delivery-views/assets/line-map.js`,
`skills/delivery-views/assets/line-map.css`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`,
`tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py`, `tests/test_journal_kinds.py`,
`tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_waits.py`,
`tests/test_needs_kinds_docs.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 6, 7, 10 and 11.

- `lead_wait_on(args)`, its parser entry and the tool's usage text. It refuses, writing nothing, a story the record
  doesn't hold or that merged or settled, a bad party, empty text, `--clear` with `--on`, and `--clear` of an entry
  that is no standing wait. It journals through the state tool and prints the entry and how to clear it.
- `delivery_state.merge_held(journal)` and `standing_waits(journal)`, pure.
- `merge_queue.serve` filters the subjects it takes through `merge_held`.
- `needs_you` adds the `namedWait` items; `wait-words.json` gives the kind its headline, why and clears.
- `lead_close` prints a warning for each standing release wait and adds them to `closed.json`'s leftovers.
- Epic 6's `parked_by`: a queued row `merge_held` holds is not in flight.
- `lead_hold`'s started-story refusal names `lead-wait-on`.
- The line map: a queued row held by a wait reads "held for <party>: <text>"; the Needs you list draws the item.

**Extension pins this story owns.** Two new kinds: their `TABLE` rows, vectors for every bracket, `messaging: null`
(so `test_only_the_question_answer_reply_and_close_kinds_post_to_a_messaging_channel_and_each_says_where` doesn't move),
the guide's kinds table and the line map's `HISTORY` table; `tests/test_journal_shape.py`'s inventory (`lead_wait_on`
writes `wait.named` once and `wait.cleared` once); the new needs kind in `tests/test_waits.py` and
`tests/test_needs_kinds_docs.py`; a new command in the skill page's table and `test_every_command_the_guide_names_exists`.

**Test scenarios.**

- Command, in `tests/test_run_delivery.py`'s lead-command class: a wait on a building story is journalled and the
  lane's row is unchanged; a wait on the delivery; each refusal above; `--clear` answers the wait.
- Queue (`tests/test_merge_queue.py`, `BaseRepairTests`' fixture or the class with two queued candidates): with a merge
  wait on one, `serve --until-idle` merges the other and leaves the held one `queued`; after `wait.cleared`, the next
  turn merges it. On the same fixture: a merge-gating approval wait with no `stories` and two queued candidates:
  neither merges, and both merge after its clear; a standing release wait (`holds: release`) and two queued
  candidates: both merge.
- Queue, slot wait (`MergeSlotQueueTests`): a candidate held by a merge wait that becomes ready while another
  delivery's turn waits on the slot stays `queued` through epic 2's join.
- Needs you (`tests/test_run_delivery_supervisor.py`'s needs class): one `namedWait` item per standing wait, holding
  for a merge wait and not for a release wait, `who: operator`. In the same class, `parked_by`: a delivery whose only
  queued row is held by a merge wait is parked; the same row with no wait is in flight and not parked.
- Close: `lead-close` with a standing release wait closes, prints the warning naming the party, and `closed.json`
  lists it.
- `lead-hold` on a started story still refuses, and its message names `lead-wait-on`.
- Page: a held queue row and the Needs you item.

### V26-4215. Let an open approval hold a story's merge in the merge queue

Lane 2, tier 1, after V26-4240. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/views_common.py`, `skills/delivery-views/references/delivery-plan.schema.json`,
`skills/delivery-views/assets/line-map.js`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery.py`,
`tests/test_lead_plan_changes.py`, `tests/test_delivery_views_plan.py`, `tests/test_merge_queue.py`,
`tests/delivery_views_page/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 8.

- The delivery file's approval gains `gates` and `stories`, in `delivery-plan.schema.json` and the delivery file's
  check in `views_common` (beside `blocking`'s) and in `run_delivery.py`'s.
- `lead_init` journals a wait for each waiting merge-gating approval, after its `story.approved` loop and after epic
  6's `backfill_assignments`. Each wait's `on` is the approval's `who`, else `approval <id>`; it refuses a waiting
  merge-gating approval with no `id` or naming a story the delivery lacks, before anything is journalled.
- `plan_approval` journals the clear or the new wait in the same command that commits the delivery file; the
  journal write follows the commit, and a failed write is said with the `lead-wait-on` repair. `lead_plan`'s
  `approval` action takes `--gates` and `--stories`.
- `lead_wait_on --clear` refuses an approval's wait, naming `lead-plan approval ID --state done`.
- `Doctor.approvals`, a new row after the plan rows, reports a merge-gating approval naming a story the delivery
  lacks.
- The line map's plan chapter (`drawPlan`) says "gates merges" on such an approval and lists the stories it holds;
  a held queue row reads "held for approval <id> (<who>)".

**Test scenarios.**

- `tests/test_lead_plan_changes.py`, on its fixture: `--gates merge --stories FX-2` commits the delivery file and
  journals the wait; `--state done` journals the clear; `--state waiting` after it journals a fresh `wait.named` and
  `merge_held` holds FX-2 again; `--stories FX-99` is refused; `lead-wait-on --clear <the approval's wait entry>` is
  refused, naming `lead-plan approval ID --state done`, and writes nothing. A merge-gating approval with no `who`
  journals its wait with `on` = `approval <id>`; one with `who` set journals its wait with `on` = that `who`.
- Queue: an accepted story under a waiting approval stays queued while another merges; recording it done merges it on
  the next turn, with the supervisor running (`tests/test_run_delivery_supervisor.py` is not needed: `serve
  --until-idle` twice, with the approval done between).
- `lead-init` with a waiting merge-gating approval journals one wait; with a waiting merge-gating approval naming a
  story the delivery lacks, refused, naming it; with one that has no `id`, refused, naming it.
- Doctor: a hand-edited approval naming a missing story is `wrong`, naming it.
- Page: the plan chapter's approval and the held row.

### V26-4247. Give a program's plans one home, resolve plan conflicts to it, and mark superseded passages

Lane 2, tier 1, after V26-4215. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/assets/line-map.js`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/references/adopting.md`, `skills/plan-work/SKILL.md`,
`skills/orchestrate-work/references/journal-kinds.json`, `tests/test_run_delivery.py`,
`tests/test_lead_plan_changes.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/test_declared_mechanics_corpus.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 14 and 15.

- `plans_home(c)` reads and checks the key; doctor's configuration row refuses an unknown `home`.
- `plan_home_refusal(c, base, since, head)` lists the commits' paths under `folder` when the base isn't the home,
  leaving out the workflow's own plan writes (decision 14): a commit whose subject is `<KEY>: plan change ` or `<KEY>:
  add lane ` for this delivery and whose every path is in `check_lead_plan_commits`' `own` set or is the plan's
  review record; and a commit whose only change under `folder` adds or updates the delivery's own plan, and its
  review record, to the blob of the same path at `<remote>/<default>`. `push_guards` and `handoff` call it before
  anything is published or journalled.
- `resolve_move_plans(c, ours, theirs, home_side)` restores each conflicted path under `folder` from the home's side
  and returns them; `lead_sync` calls it beside `resolve_move_provenance` and prints the list; the base move's journal
  entry gains `plansResolved`. Under `default`, a conflict in the delivery's own plan with such an exempt commit on
  the integration side since the merge base is left unresolved: the sync stops for the lead, naming the plan file and
  that commit. A brought copy of the default branch's plan is not such a commit. `program-ready`'s dry run lists it
  as a conflict the same way.
- `lead_decide` takes `--supersedes`, checking each heading against the delivery's plan; `decision.recorded` gains
  optional `supersedes`.
- `drawPlan` marks superseded stories and the Finish line block, and lists other headings.
- plan-work's Handoff: where `plans.home` is set, save and edit a plan only on its home; the other branch's copy is
  never edited, and a sync brings it. `adopting.md` and `config.md` say the same.

**Extension pins this story owns.** `decision.recorded`'s row in `TABLE` gains `supersedes?`, with vectors; a base
move's entry gains `plansResolved?`; a corpus pin on plan-work's Handoff sentence.

**Test scenarios.**

- `lead-push` from an integration lead checkout whose commit edits `docs/plans/x.md`, home `default`: refused naming
  the home, nothing pushed; with no key, pushed as today; a commit outside the folder, pushed. `subTest`s on the same
  row: with `home: integration`, a program-plan edit pushed to the integration base is refused; with `folder: plans`,
  an edit under `docs/plans` is pushed and one under `plans/` is refused.
- `lead-plan change --decision N --amendment ...` on an integration delivery with `home: default`: committed, and
  `lead-push` publishes it; the same plan edit made by hand in an ordinary commit is refused. `lead-add-lane` the same.
  `subTest`s on the same row: a commit with subject `FX-1: plan change ...` that also edits `docs/plans/other.md` is
  refused, naming that path; a `FX-9: plan change ...` commit on FX-1's delivery editing FX-1's plan is refused; a
  commit adding FX-1's plan byte-equal to the default branch's blob is pushed; the same commit with one byte changed
  is refused; a commit adding FX-1's plan byte-equal to the default branch's and also editing `docs/plans/plan.md` is
  refused, naming `docs/plans/plan.md`.
- A lane's hand-off of the same change: refused before `handoff.checked`.
- `lead-sync --merge` where both sides edited one plan file and nothing else conflicts: completes, the plan file holds
  the default side, and the output and journal list it; with a source file conflicting too, the sync stops for the
  lead with the plan file already resolved. A `subTest` with `home: integration`: the plan file holds the integration
  side. With `home: default` and the conflict in the delivery's own plan, whose integration side carries a `lead-plan
  change --amendment` commit: the sync stops, naming the plan file and that commit, and the amendment is not dropped.
  The same conflict in the delivery's own plan with no exempt commit on the integration side: the plan file holds the
  default side and is listed. The same conflict where the integration side's only plan commit since the merge base is
  a brought copy: the plan file holds the default side and is listed, with no stop.
- Doctor: `plans.home: elsewhere` is `wrong`.
- `lead-decide --supersedes "Finish line"`: journalled; an unknown heading refused; the page marks the block.

### V26-4208. Pin lead-close's seatless mark on a shared record's archived copy

Lane 3, tier 1, not blocked. Test-first. Files: `tests/test_collab_partitions.py`,
`tests/test_run_delivery_compounding.py` and `tests/test_collab_two_machines.py`.

**Design.** The ticket's scope. No production change.

**Test scenarios.** The ticket's three: the real `finish_close` on a shared record whose archive is outside any
checkout returns "marked the close finished in the record and its archive", and the copy's
`meta.closing.finished.entry` names the closing entry; with `--archived` dropped (patched argv), refused with
`collab.seat_missing`; in one process, `delivery_state.main(["close-finished", "--archived", ...])` then a seatless
journal write to a shared record is refused. For item 3, the two-machine close's archive sits inside a checkout of
the fixture, which is why it passes without the flag; the story says so in the test's docstring rather than moving
the archive, since that class is the suite's most expensive.

### V26-3947. Read the hosted snapshot count after the delivery handover returns

Lane 3, tier 1, after V26-4208. Test-first. Files: `tests/test_collab_two_machines.py`.

**Test scenarios.** `published = self.snapshots()` moves after `collab give --scope delivery` returns, so `taken()`'s
wait is met only by a snapshot sent after it.

### V26-3944. Assert the snapshot after the handover came from b under a's identity

Lane 3, tier 1, after V26-3947. Test-first. Files: `tests/test_collab_two_machines.py`.

**Test scenarios.** `snapshots()` gains a filter: the fake origin's observed requests after `published`, whose auth
carries b's credential and whose body names a's `publicId`; `taken()` waits for one.

### V26-3945. Assert b ran full health for the head FX-2's merge produced

Lane 3, tier 1, after V26-3944. Test-first. Files: `tests/test_collab_two_machines.py`.

**Test scenarios.** The head `self.merged("FX-2")`'s merge produced is kept, and one of b's `full-health` entries has
that `head`.

### V26-4172. Let a lead share a running delivery so another machine can join it

Lane 3, tier 1, after V26-3945. Test-first. Files: `skills/orchestrate-work/scripts/collab.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_collab_partitions.py`, `tests/test_collab_colead_runtime.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 13.

- `collab.share_record(directory, *, key, label)` does the in-place share under the state lock; the state tool's CLI
  gains `share` for it. It refuses, writing nothing, a shared record (naming it) and a record with a base move or a
  close in progress, so the refusal holds under the lock whoever calls it.
- `lead_share(args)`, its parser entry and usage text: from the lead checkout, refuses a missing remote before it
  calls `share_record`, and passes on `share_record`'s refusals. It shares, pushes the partition
  (`collab.push`), and asks the running supervisor to restart its children, so the collab sync loop starts (the
  supervisor runs `collab` for a shared record, `Supervisor.child_argv`). It prints the `collab join --key KEY` line
  for the other machine and `collab admit`.
- `record.shared` is a new kind; `seat.admitted` is journalled as `open_record` does.

**Extension pins this story owns.** The new kind's `TABLE` row and vectors, `messaging: null`, the guide's kinds
table; `tests/test_journal_shape.py`'s inventory (`share_record` writes `record.shared` and `seat.admitted` once each);
the skill page's commands table and `test_every_command_the_guide_names_exists`.

**Test scenarios.**

- `tests/test_collab_partitions.py`, in-process on an unshared fixture record with queue rows and lanes: shared; every
  journal line equals its earlier bytes with `origin` added; `state.json` equals its earlier values but `meta.collab`;
  `hosted-identity.json` untouched; `build_partition` holds every entry; each current value's field origin names
  the first seat's last entry; sharing again refused. A record with a base move in progress, and one with a close in
  progress: each refused, with `journal.jsonl` and `state.json` byte-equal to before.
- `tests/test_collab_colead_runtime.py`, on `CoLeadFixture`'s two clones with the first clone's record set up
  unshared: `lead-share`, then `collab join --key` on the second clone builds the record and requests a seat; `collab
  admit` admits it; `collab give --scope lane:lane-2` gives it a lane.
- `lead_share` in-process, in `tests/test_collab_colead_runtime.py`: with no remote, refused and nothing shared; with a
  supervisor registered, the restart request (patched) is sent once after the partition is pushed.

### V26-4213. Join an existing integration base by command, with no checkout of the base

Lane 3, tier 1, after V26-4172 and lane 2's V26-4247. Test-first. Files:
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/adopting.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 12.

- `lead_setup` sends `--base B` (no `--integration`) to a new `join_checkout(c, key, base, plan)` when `B` is a served
  base other than the binding's own, exists on the remote, and the checkout isn't already on `B`: it adds the worktree
  on `lead/<KEY>` at `<remote>/B`, records the checkout and branch in the resource ledger, and drafts there. When
  `B`'s tip lacks the plan and `<remote>/<default>` has it, it first commits that blob of the plan, and of its review
  record when there is one, on `lead/<KEY>`, which decision 14 exempts. Epic 8's one line in `draft_delivery` is not
  touched.
- `shelf_for` reads the working tree for a `lead/<KEY>` branch whose own delivery file names a served base.
- `retire_lead` keeps an unmerged local base branch and says which; it deletes a merged one and says so.
- `adopting.md`: a section on joining an integration base, beside `bases` and "Commit it, publish it", with the
  `RUN_DELIVERY_LOCAL` sentence.

**Test scenarios.** In `tests/test_run_delivery.py`'s integration setup class, on its repository with a base another
delivery created:

- With the base checked out in another worktree, `lead-setup FX-21 --base integrate/x` makes `lead/FX-21`, prints which
  worktree holds the base, and `lead-push`, `lead-init` and `lead-brief --delivery FX-21` run there; the remote base
  gains the delivery file fast-forward.
- Two joiners in turn: the second's push after the first's is refused as behind, then succeeds after a rebase.
- With `plans.home: default` and the delivery's plan merged to the default branch after `integrate/x` was cut, so the
  base lacks it: `lead-setup FX-22 --base integrate/x` succeeds, `lead-push` publishes, and the remote base's plan is
  byte-equal to the default branch's.
- `retire_lead` with an unmerged base tip keeps the local branch and says so; merged, deletes it.

### V26-4245. Give follow-up pull requests after an epic closes a delivery path

Lane 3, tier 1, after V26-4213. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `tests/test_run_delivery_pr_review.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 19 and 20.

- `followup_start(args)` and `followup_run(args)` and their parser entries under `followup`.
- `review_gate` takes `--url` in place of `--branch`, skipping its `find`; everything after the `find` is unchanged.
- The state schema gains `meta.followUp`; the four kinds are registered with words the history page reads.
- `followup run` writes each wait's start and result as it goes, so an interrupted run resumes at the pull request
  and head it last journalled.

**Extension pins this story owns.** Four kinds' `TABLE` rows and vectors, `messaging: null`, the guide's kinds table;
`tests/test_journal_shape.py`'s inventory; the skill page's commands table; the state schema's `meta` pins.

**Test scenarios.** In `tests/test_run_delivery_pr_review.py`, on `PrReviewCase`'s fake forge:

- Two pull requests A then B, each green and reviewed: A merges, then B; the record journals each wait, verdict and
  merge, in order.
- A push to A during its wait: the next read sees a new head, journals the re-arm and waits at it.
- A blocking verdict on A: A stops with the reviewer's words; B never merges.
- `--after` a pull request reading open: A waits; once it reads merged, A merges.
- `--after` naming a pull request URL of a second repository, which the fake forge answers only through `get --url`:
  A waits while it reads open and merges once it reads merged; no `find` is made for it.
- `followup start` with a `--pr` URL of another repository: refused, naming `--after`, and no record is opened.
- A merge the forge refuses: A stops with the forge's words.
- `followup run` interrupted after A merged: run again, it starts at B.
- `pr-review-current --url`: the same verdicts as `--branch`, with no `find`.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-4080.** Pinned by "In QA lines on two release branches each converge on their own branch's station, then
  main" in `tests/delivery_views_page/program-page.test.mjs`.
- **V26-4082.** Pinned by `HubTriggerTests.test_each_workflow_command_publishes_its_programs_hub`'s `lead-assign` case
  that exits through `SystemExit(1)` and kicks no hub.
- **V26-4083.** Fixed: `kick_hub` says "hosted hub: not published: ..." for an error before the kick, and the
  background `program-view` writes to `hosted-hub.log`; pinned by `HubTriggerTests`' rows for both.
- **V26-4087.** Pinned by `ProgramViewTests.test_a_snapshot_that_fails_keeps_the_last_one_and_the_program_still_builds`,
  which answers `[]`; its optional timeout branch moves to V26-4091.
- **V26-4181.** Fixed by V26-3639 (`b34775c6`, #597, 2026-12-09): `setup_start` takes a detached HEAD at the fetched
  target tip, pinned by the subTest "a detached worktree at the remote tip" in `tests/test_run_delivery.py`; the doc
  and the code agree.

**Close as duplicates:**

- **V26-4093** of V26-4085 and V26-4086 (the same two findings).
- **V26-4090** of V26-4174: the suite inside its wall budget is epic 1's outcome; a measurement at `b0a81c1a` adds
  nothing to it.

**Rewrite:**

- **V26-4091.** Narrow to its first gap: "the binding's `timeoutSeconds` for the program forge snapshot is untested",
  and add V26-4087's timeout branch. The other two are pinned by `ReleaseContractTests` (V26-4089, #681).
- **V26-4096.** Its title is cut off. Replace the body with its four items. Item 1 rides with V26-4095. The story's
  criteria are items 2 to 4: the hub reads plans from their home (decision 16); `program-view` prints the local hub's
  address; a hub watcher's request child holds no forge credential, which takes a one-line `hosted.py` change.
- **V26-4084.** Record decision 9 as its ruling, and its criterion as V26-4084's story's scenario.
- **V26-4234.** Add decisions 1 to 4 to its Wanted. Criteria: the ticket's five, with "registers itself" read as "its
  card on its repository's remote", and a cross-repository member found while planning by the plan its row's key
  links on the forge.
- **V26-4255.** Done when: the card (decision 1) is the mechanism; its test runs a second clone with its own work and
  archive folders.
- **V26-4240.** Scope: `lead-wait-on` (decision 6). Criteria: a started story carries a merge wait without leaving its
  lane's state, and the queue holds its merge; a delivery wait clears with one command; `lead-close` warns naming the
  party; the live view lists both. Its hub criteria move to V26-4263.
- **V26-4215.** Add `gates` and `stories` (decision 8), and that `lead-wait-on --clear` refuses an approval's wait.
  Criteria unchanged.
- **V26-4213.** Chosen: "remove the need" (decision 12). Criteria: a second delivery joins with `lead-setup --base`,
  `lead-push`, `lead-init` and `lead-brief` while another checkout holds the base, including a base that lacks the
  plan under `plans.home: default`; `retire_lead` keeps an unmerged local base branch and says so; `adopting.md`
  documents it.
- **V26-4172.** The command is `lead-share` (decision 13).
- **V26-4247.** The configuration is `.agents/run-delivery.json`'s `plans` (decision 14); supersession is `lead-decide
  --supersedes` (decision 15). Criteria: the ticket's three, the sync's reading widened by decision 14.
- **V26-4246.** The check is the command `program-ready` (decision 18), not a close step; builds are `program.builds`.
  Criteria: the ticket's three.
- **V26-4245.** Narrow its first criterion to decision 20: "Two follow-ups in two repositories, the second naming the
  first's pull request with `--after`, each wait and merge in order, and each record shows its own."

**File:**

- **V26-4263** under V26-4253: "Show a delivery's named waits and follow-ups on the hub", with this plan's V26-4263 design,
  scenarios and V26-4240's moved criteria. Filed as V26-4263.

## Shared resources

- **`run_delivery.py`.** Every lane edits it, in different functions.
  - Lane 1: `program_found`, `program_hosted`'s callers, `build_program_view`, `program_view_command`, `hub_folder`,
    `hub_after`, `plan_view_command`'s hosted publish (one call), new `member_card`, `publish_card`, `program_card`,
    `card_remote`, `card_step` and `program_ready_command`, `Supervisor.one_pass`'s steps tuple (one entry) and
    `SHARED_STEPS` (one key), the `program-ready` parser entry.
  - Lane 2: new `lead_wait_on`, `plans_home`, `plan_home_refusal`, `resolve_move_plans`; `needs_you` (one block),
    `lead_close` (its warning), `lead_hold` (its message), `lead_init` (one block after `backfill_assignments`),
    `plan_approval`, `lead_plan`'s approval branch, `push_guards`, `handoff`, `lead_sync` (one call), `lead_decide`,
    epic 6's `parked_by` (one condition), new `Doctor.approvals` and one line in `Doctor.rows`, the parser entries for
    `lead-wait-on`, `lead-plan approval` and `lead-decide`.
  - Lane 3: new `lead_share`, `join_checkout`, `followup_start`, `followup_run`; `shelf_for`, `lead_setup` (one branch),
    `retire_lead`, `review_gate` (its `find`), `pr_review_current`'s parser entry, the parser entries for `lead-share`
    and `followup`.
  - The tool's usage text at the top of the file: each lane adds its own commands' lines.
- **Other epics' functions this epic meets, all merged before wave 4.**
  - Epic 2 edits `merge_queue.serve` (its turn-join) and `review_gate`/`pr_review_current` (exits 4 and 75). Lane 2
    adds one filter to `serve` wherever epic 2 reads the queue; lane 3's `--url` form sits before `review_gate`'s
    unchanged reading of the forge.
  - Epic 3 edits `program_state.py`, `program.js`, the two program schemas and `render.program_lines` (PS-1: the
    `page` mark with `why`, overdue items in `record_facts`), `hosted.py`'s watcher and `program_links`. Lane 1 builds
    on PS-1 as merged: `unfound` follows `page`'s shape, `card_facts` returns the shape PS-1 leaves `record_facts`
    returning, and the hub's `program-wait` reads `unfound` like any mark, with no change here.
  - Epic 4 edits `handoff` (its `--checks` refusal and merge-base line) and `lead_plan`'s `change` branch. Lane 2's
    hand-off refusal is one call before epic 4's checks; `lead_plan`'s `approval` branch is apart from `change`.
  - Epic 5 adds the alive-or-left-behind owner-file helper lane 1's `program-ready` checkout uses.
  - Epic 6 edits `lead_init` (`backfill_assignments`), `Supervisor.one_pass`'s needs step (`parked_by`, `park_step`),
    `Doctor.rows` (`forge-budget`) and every forge call (`forge_budget.py`). Lane 2 edits one condition of `parked_by`
    (decision 10) and adds one `Doctor.rows` line after epic 6's; lane 1 adds the `card` step after epic 6's steps.
  - Epic 8 (wave 4, beside this one) edits `draft_delivery` (one line), `needs_you` (one item at the end), `lead_brief`,
    plan-work's "Bound the Plan", "Plan Format for a Delivery" and the template, and adds kinds and needs kinds.
    Lane 2's `needs_you` block sits before epic 8's item; lane 3 doesn't touch `draft_delivery`. plan-work's sections
    split as decision 23 says. Whichever epic integrates second takes the other's merge at `lead-integrate merged` and
    re-runs both epics' journal-kinds, wait-words and plan-work pin modules.
- **`program.py`, `program_state.py`, `program.js`, the program schemas, `public_projection.py`.** Lane 1 alone, in
  story order.
- **`hosted.py`.** Lane 1 alone: one line in `child_transport` (V26-4096). Epic 3's watcher and `program_links`
  edits are merged before wave 4 and untouched.
- **`views_common.py`.** Lane 1: `programs_folder` (moved). Lane 2: the delivery plan's approval check. Different
  functions.
- **`delivery_state.py`.** Lane 2: `merge_held`, `standing_waits`. Lane 3: the `share` command and its CLI entry, and
  `meta.followUp`'s validation. Different functions.
- **`journal-kinds.json`, `vectors.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`.** Lanes 2 and
  3 each add their own kinds and rows; lane 2 also adds `supersedes` to `decision.recorded`. Whichever merges second
  rebases its rows onto the other's.
- **`line-map.js`.** Lane 2 alone: the queue row, the Needs you item, `drawPlan`.
- **`skills/run-delivery/SKILL.md`.** Each lane its own rows: lane 1 `program-view`, `program-ready`, `plan-view`;
  lane 2 `lead-wait-on`, `lead-hold`, `lead-plan`, `lead-decide`, `lead-push`, `lead-sync`, `lead-close`; lane 3
  `lead-share`, `lead-setup`, `lead-retire`, `followup`, `pr-review-current`.
- **`config.md`.** Lane 1: `program.cards`, `program.builds` (beside epic 3's `program.notify`). Lane 2: `plans`, and
  approvals' `gates`. Lane 3: the follow-up's paragraph.
- **`adopting.md`.** Lane 2: plans' home. Lane 3: joining a base.
- **`skills/plan-work/SKILL.md`.** Lane 1: "Plan Format for a Program". Lane 2: "Handoff".
- **`tests/test_collab_colead_runtime.py`.** Lane 1: the step table row for `card`. Lane 3: `CoLeadFixture`'s share
  case. Different classes.
- **`tests/test_run_delivery.py`.** Lane 2: the lead-command, push, sync and decide classes. Lane 3: the integration
  setup and retire classes. Different classes.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`. V26-4234 adds `member-card.schema.json` to delivery-views' outputs by hand first. A
  conflict in the lock alone is resolved by taking either side and running the writer.
- **`.agents/run-delivery.json`, `.agents/orchestration.json`.** Not changed (approval handoff 4).
- **Git remotes in tests.** Cards and partitions are pushed only to each fixture's own bare origin; no test reaches a
  real remote. Cross-repository cards use a second bare origin in the fixture's temporary folder, addressed by a
  `file://` remote whose path the hub rewrites as decision 2 says.
- **The machine.** Lane and lens runs claim slots through `gate` and `check`. `program-ready`'s tests run a one-line
  `fullHealth`; nothing takes a fixed port; the live-route row reuses the server its class starts.
- **Sensors that compare to the base.** `tests/test_journal_kinds.py`, `tests/test_needs_kinds_docs.py`,
  `tests/test_program_hub_docs.py` and `tests/test_declared_mechanics_corpus.py` read registries and guides that
  lanes 2 and 3, epic 8 and lane 1 all change; each is run again at the base after another story or epic touching
  them merges.

## Record shape and release

This epic changes record shapes, so it goes out as a release candidate first (program decision 4).

- **Journal kinds:** `wait.named`, `wait.cleared`, `record.shared`, `followup.opened`, `followup.reviewed`,
  `followup.merged`, `followup.stopped`.
- **Journal fields:** `decision.recorded` gains optional `supersedes`; the base move's entry gains optional
  `plansResolved`.
- **Record fields:** `meta.followUp` on a follow-up record; a shared-in-place record's entries carry `origin` as any
  shared record's do.
- **Needs you:** the kind `namedWait`.
- **Delivery file:** an approval's optional `gates` and `stories`.
- **The hub (`program.json`, `program-hub/1` cut):** the source `card`; the mark `unfound` with `why`; `waitingOn` on
  a closed line other than On main; `followUp` on a line; `program.ready`. Files in the hub's folder:
  `members/<KEY>/card.json` and `ready.json` (`program-ready/1`).
- **New formats:** `member-card/1`, on refs `refs/agent-skills/cards/key/<KEY>` and `refs/agent-skills/cards/plan/<slug>`;
  `program-ready/1`.
- **Configuration keys** in `.agents/run-delivery.json`: `plans.folder`, `plans.home`, `program.cards`,
  `program.builds`.
- **Commands:** `lead-wait-on`, `lead-share`, `program-ready`, `followup start`, `followup run`; `lead-plan approval
  --gates --stories`; `lead-decide --supersedes`; `pr-review-current --url`; `lead-setup --base` on an existing base.

Every addition is optional or a new enum value, so a record, configuration or hub document written before it stays
valid: a minor version. A record written after it is refused by an older generation, as any new field is. A hub cut
carrying `unfound`, `card`, `followUp` or `ready` is refused by a viewer deployed before it
(`integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md`), so the candidate's hosted
service bundle is deployed before the candidate is applied here, and the release's notes say so.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4095:** `test_program_view.py`, `test_orchestration_render.py`, `test_run_delivery_plan_preview.py`.
- **V26-4091, V26-4096, V26-4255:** `test_run_delivery_plan_preview.py`, `test_program_view.py`; V26-4096 also
  `test_delivery_views_hosted.py`.
- **V26-4084:** `test_run_delivery_hosted.py`.
- **V26-4085, V26-4086:** `test_delivery_views_page.py` (the page lane).
- **V26-4234:** `test_program_view.py`, `test_program_state.py`, `test_run_delivery_plan_preview.py`,
  `test_run_delivery_hosted.py`, `test_program_hub_docs.py`, `test_collab_colead_runtime.py`,
  `test_delivery_views_page.py`, and in `hosted/delivery-viewer`, `npm run typecheck` and `npm test`.
- **V26-4246, V26-4263:** `test_program_view.py`, `test_program_state.py`, `test_run_delivery_plan_preview.py`,
  `test_program_hub_docs.py`, `test_delivery_views_page.py`, and the viewer's `npm test`.
- **V26-4240:** `test_run_delivery.py`, `test_run_delivery_supervisor.py`, `test_merge_queue.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`, `test_waits.py`, `test_needs_kinds_docs.py`,
  `test_delivery_views_page.py`.
- **V26-4215:** `test_lead_plan_changes.py`, `test_delivery_views_plan.py`, `test_merge_queue.py`,
  `test_run_delivery.py`, `test_delivery_views_page.py`.
- **V26-4247:** `test_run_delivery.py`, `test_lead_plan_changes.py`, `test_journal_kinds.py`,
  `test_declared_mechanics_corpus.py`, `test_delivery_views_page.py`.
- **V26-4208, V26-3944, V26-3945, V26-3947:** `test_collab_partitions.py`, `test_run_delivery_compounding.py`,
  `test_collab_two_machines.py`, `test_collab_colead_runtime.py`.
- **V26-4172:** `test_collab_partitions.py`, `test_collab_colead_runtime.py`, `test_collab_join.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`.
- **V26-4213:** `test_run_delivery.py`, `test_own_deliveries.py` (it reads `adopting.md` and the binding).
- **V26-4245:** `test_run_delivery_pr_review.py`, `test_journal_kinds.py`, `test_journal_shape.py`,
  `test_orchestration_state.py` (the state schema).
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`, and the modules that name each changed symbol, found by
  grep over `tests/`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode
  under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised, and no unit is added to `serial`.

- Hub cases are in-process over `program.build` and `program_state` with the `Repository` stubs, except one
  `program-view` row per story in `ProgramViewTests`, which reuses that class's repository and origin; V26-4255's
  second clone is a `git clone` of that origin, not a new fixture class.
- V26-3944, V26-3945 and V26-3947 change assertions inside the two-machine test and add no run. V26-4208 adds one
  in-process case and one `finish_close` case on the compounding class's fixture.
- V26-4172's runtime case joins `CoLeadFixture`; its record case is in-process.
- V26-4245's cases share `PrReviewCase`'s fake forge, in-process.
- V26-4234's one real cross-repository fetch reuses `ProgramViewTests`' repository with a second bare origin in its
  temporary folder; every other card, address and kept-line row is in-process. The queue rows added for merge waits
  join existing `tests/test_merge_queue.py` fixtures; the `parked_by` and `lead_share` restart rows are in-process.
- `program-ready`'s suite-failing and base-moved rows run the same one-line suite and builds as its other rows.
- V26-4213's cases join the integration setup class's repository.
- `program-ready`'s cases run a one-line suite and builds.
- Page cases run in the page lane's one Node run.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant after its review aligns. Decisions 1 to 23 are the
   lead's rulings, recorded, not pending.
2. The tracker edits above, V26-4263's filing among them, are made before `lead-setup`. Epics 3 and 6 are merged before
   setup; epic 8 runs beside it.
3. The operator approves cutting the candidate that carries wave 4, deploying its hosted service bundle, and applying
   it here.
4. After the candidate is applied here, a follow-up outside this epic's stories sets `plans: {folder: "docs/plans",
   home: "default"}` in `.agents/run-delivery.json`, and nothing for `program.cards` (every member of this
   repository's programs is in this repository, so `program_plan_of` already writes their cards), per
   `best-practices/set-new-binding-keys-after-their-release-is-applied-2026-11-20.md`.
5. The operator approves promoting the final on the same commit.

## Risks

- **Cards add a remote write per member.** Each is one small ref, pushed only when it changes and only for program
  members. A forge that refuses non-branch refs refuses collab's partitions too; the card's push failure is said and
  never fails a command, and the hub falls back to what it reads locally.
- **A cross-repository fetch needs access.** The hub fetches another repository's cards with the machine's own git
  credentials. Without access the line stays as today, with a warning; the row's hosted link still works.
- **A card can lag.** A running card changes only on phase or page, so a card-only running member shows `stale` after
  an hour. That is the honest reading: the hub can't see it live without a page.
- **Rewriting `journal.jsonl` to stamp origins.** Done once, atomically, under the state lock, with every other byte
  equal; a reader holding the old file sees either version whole. A record mid-move or mid-close is refused.
- **A merge wait never cleared holds a story forever.** It is a "Needs you" item naming its party and its clear
  command, and epic 3's overdue marking ages it to the operator.
- **`program-ready` runs a full suite.** It takes the same machine claim as `lead-suite`, so it waits rather than
  overload the machine, and its checkout is judged alive or left behind by its owner file.
- **Size.** Lane 1 holds ten items, five of them pins of a few lines. If V26-4234's review doesn't converge, its card
  writes split from its card reads by a plan change, after the reads merge with a fixture-written card.
- **Two epics in the plan chapter.** Lane 2's `drawPlan` edits and epic 8's preview labels meet in the plan view; the
  second to integrate takes the other's merge and re-runs the page lane.
