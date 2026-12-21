---
title: Push every stop, stall and stale page to whoever must act - Plan
type: feat
date: 2026-12-17
topic: push-stops
reviewSlug: workflow-hardening-push-stops
execution: code
status: approved
approved: 2026-12-17
---

# Push every stop, stall and stale page to whoever must act - Plan

## Goal

A stop, a stall or a stale page reaches whoever must act on it, without anyone having to ask:

- `lead-wait` hears every stop journalled after the last one the lead saw, a listener that ends itself says so, and
  the supervisor says when a live listener has not woken for a stop it should have heard;
- a "Needs you" item the lead leaves standing past a limit is marked overdue, wakes the lead's wait once, and past a
  second limit goes to the program hub and the operator; a lane that has gone quiet is an item of its own;
- a program's coordinating session is woken when a member's attention changes, and the operator gets a short digest
  through a command the repository configures;
- a hosted publisher that loses its lease resumes it by itself while its seat still publishes the delivery, one that
  stops says so on every `hosted:` line, in "Needs you", in a wake and in `doctor`, and never reads `current` while it
  is not;
- a closed delivery's final page is retried until it is published, after a long delivery, a viewer redeploy or a
  retire, and an archive whose terminal cut never published can be republished by command or by its program's hub;
- the hub says a member's page is out of date instead of repeating the page's old "Needs you" items;
- the hosted page keeps up with the local view when a record holds text longer than the hosted schema allows;
- every fact the views show has a producer, and the views and the close say only what the record holds.

This is epic 3 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4249.
Its stories are V26-4206, V26-4189, V26-4243, V26-4236, V26-4262, V26-4030, V26-4204, V26-4233, V26-3711, V26-4110,
V26-4224, V26-4169, V26-4231, V26-4008, V26-3601, V26-3861, V26-3859, V26-3637 and V26-4033. V26-4262 is a new story
split from V26-4236 and V26-4233, filed before setup. V26-3580 closes as a duplicate of V26-3711, and five items close
as obsolete (see Tracker changes before setup).

## How it works today

Read from main at `12a782df`. Functions are named by file; line numbers are left out because they move. Epic 2 (in
delivery on `integrate/queue-verdicts`), epic 4 and epic 6 (wave 2) change some of these functions before this epic
starts; where they do, this plan says so and designs to their plans.

**The lead's listener (V26-4243, V26-4189, V26-4206).** All in `skills/run-delivery/scripts/run_delivery.py` unless
named.

- `lead_wait` runs the state tool's `wait` (`delivery_state.py wait`, `wait_for_lead` in
  `skills/orchestrate-work/scripts/delivery_state.py`) under a lease, `lead-wait.json` in the record, through
  `hold_lease` and `Listener`. Without `--after` it starts after the journal's last entry at the moment it starts
  (`load_state()["journal"][-1]`), whatever the lead has seen. `lead_wait_command`, which `lead-wake`, the stop hook and
  the lead commands print, uses the last wait's own `restart` (`last_restart`) instead, so a lead that runs the printed
  command hears everything since its last wait, and a lead that types `lead-wait --follow` bare skips whatever was
  journalled since. That is the likely miss in V26-4243: plain `lead-wait`, restarted from `lead-wake`'s printed
  command, heard every stop.
- `wait_for_lead` reads the journal each poll (15 s) and returns on any entry after `--after` whose kind is in
  `WAIT_KINDS` (`candidate.stopped` among them), a newly blocked lane, a standing break, machine pressure or a long
  claim wait. Its `restart` carries `--after <through>` and the conditions it has seen, so an entry written after a
  read is past `through` and the next wait sees it. A follow listener restarts from `restart` (`Listener.wait`).
- `Listener`'s `ended` callback is `parent == 1 or os.getppid() != parent or listener_ended(c)`. When it holds at a
  check (every `LEAD_WAIT_REFRESH_SECONDS`, 60 s), the listener terminates its wait and exits 0, writing nothing to
  the wake log and nothing to its output: a follow listener whose starter went away, or whose starter was pid 1 from
  the start, ends silently. `parent_gone` reads a lease whose `parent.pid` is 1 as detached. On a host that is a
  container's entrypoint, pid 1 is the real starter, so `--follow` ends at its first check (V26-4189). The test
  `test_a_listener_whose_starter_was_gone_before_it_read_its_parent_ends` in `tests/test_lead_wait.py` pins today's
  rule.
- The supervisor has no way to tell a live listener that hears nothing from one that hears everything: a live lease
  with an `after` behind a stop it should have woken for reads the same as a healthy one.
- `lead_wait` runs `check_replace`, then `require_scope(c, "delivery", ...)` for `--target-quiet`, then
  `replace_listener`. `test_only_the_delivery_holder_sets_the_settle_window` in `tests/test_collab_colead_runtime.py`
  refuses a seat without `delivery`, but with no other session's live lease, so moving `require_scope` after
  `replace_listener` keeps it green (V26-4206).

**Attention and stalls (V26-4236).**

- `needs_you` builds the lead's "Needs you" items each pass, each `{holding, source, text, clears, kind, who, since?,
  fields}`; `write_needs` writes them to the record's `needs-you.json` (`delivery-needs-you/1`). Most lead items carry
  `since`: a stopped candidate (`record_needs`, kind `stopped`, from its `candidate.stopped`), a broken base, a
  blocker, an unaccepted merge, a blocked lane. Nothing ages them: an item stands with the same words for minutes or
  hours, and nothing wakes anyone when it gets old.
- A quiet lane is only wait information: `_quiet_lanes` in `delivery_state.py` (row unmoved for `--quiet-seconds`,
  default 3600) rides on a wake and is never a "Needs you" item.
- The lead's listener is already a heartbeat: the lease's `updatedAt` is rewritten every 60 s and `live_lease`
  drops a lease older than 180 s or whose pid is gone, and `needs_you` then lists the `listener` item. The hosted
  watcher's heartbeat is its owner record, `hosted-owner.json`, which `process_matches` checks.
- The hub (`skills/delivery-views/scripts/program_state.py`) reads each member's `needs-you.json` and keeps only items
  whose `who` is `operator` (`record_facts`), so a lead item left standing never reaches the hub. A list with `running:
  false` gives no items. `line_marks` gives `listener`, `stale` and `quiet` marks; `attention` lists the operator's
  items and the named waits.
- Nothing wakes a program's coordinating session: there is no program wait, and the hub's watcher (the hosted
  publisher in its program kind, `program-cut` each pass) only publishes. The hub registry (`programs/*.json` beside the
  deliveries registry, read by `hub_troubles`) names each hub's plan, folder and root.

**Hosted publishing (V26-4224, V26-4233, V26-4204, V26-4030).** In `skills/delivery-views/scripts/hosted.py` unless
named.

- `Publisher.reconcile` raises `resume_required`, which is not transient, when the viewer's lease has lapsed; only a
  program hub resumes on its own. `watch` then sets `halted`, writes `hosted-status.json` as `failed`
  (`resume_required`) and publishes nothing until `hosted-retry --resume` writes `hosted-retry.json`. A transient error
  (a timeout, a 429, a 5xx) backs off by `retry_delay` (2 to 60 s) and stays `retrying`; a backoff longer than the lease
  ends in `resume_required`.
- `hosted_info` in `run_delivery.py` returns `status()`'s state as written. A watcher that died leaves the last state
  it wrote, `current` included, so every `hosted:` line says `current` while nothing publishes. `hosted_line` prints the
  state and the URL, never the code. `Doctor.hosted` prints `hosted_line` and, when the token is unset, "export it".
- A close requests a terminal cut (`request_terminal`), starts the watcher and waits `HOSTED_CLOSE_SECONDS` (30) in
  `finalize_hosted`. The watcher retries the terminal cut for `FINAL_RETRY_SECONDS` (600) and then writes
  `final-publication-pending`. Once `lead-retire` removes the live record, the watcher's `alive()` fails and it exits;
  nothing retries the archive by itself.
- `hosted-retry --archive` (`hosted_retry`) refuses only while the archive's recorded owner runs without holding the
  lock; with a watcher holding it, `start` stops that watcher and starts another, so two retries fence each other
  (`writer_fenced`). `terminal_step` refuses `terminal_source_changed` when the archived record's digest no longer
  matches the terminal notice, which a write after the archive (by `lead-retire`) causes, even when the viewer already
  holds the final cut. A delivery watcher's output goes to `/dev/null`, so why an attempt failed is lost (the hub's
  goes to `hosted-hub.log`). V26-4204's comment of 2026-12-11 records all four.
- The program hub's pass republishes an archived member once, for its hub link (`republish_archived`, called from
  `program_links`); it does not look for members whose final cut never published.
- `public_projection.project` builds the cut and `validate` refuses any string over 65,536 characters
  (`snapshot.text_bound`, from `hosted-snapshot.schema.json`'s `value`). A journal entry holding a longer diagnostic
  makes every later cut refused; `refused()` makes the refusal transient, so the watcher retries the same refused cut
  forever and the page stays where it was (V26-4030).
- The page side is delivered: `view-store.ts` reads a receipt unconfirmed for 120 s as `stale` ("Progress is stale ·
  publisher contact lost") and the live line shows "Source confirmed ... · Published ..." on hover or focus.

**The close's skipped full run (V26-4231).** `record_focused` writes the full-health log's `skipped` entry, the
`fullhealth.skipped` journal entry and, through `closed_full_health`, `closed.json`'s `fullHealth`, with `posture_said`
of the declaration on the base. Its `reason` is the declaration's own text, and `.agents/delivery-posture.json` on
`main` still reads "V26-3406's close-out: the operator chose to skip ... passed on b8a60a9", so every focused close
since quotes another delivery's ticket and commit. A `lead-suite` run at the same head, in `<delivery>.suite.jsonl`,
is not read.

**The latest copy (V26-4169).** `copy_latest` copies the record into `.latest.<pid>` under the state lock, releases
it, mirrors the hosted sidecars (`copy_hosted`), then swaps the copy in with `os.replace`, unlocked. A copy that
started first can swap last, so `latest/needs-you.json` can say `running: true` after the stopping supervisor's own
copy said `false`.

**The narrator's counts (V26-4008).** `narrator._pieces` drops plan units marked `removed`, then adds every subject a
`PIECE_KINDS` entry names, so a story added and later removed counts. `landed` counts `candidate.merged` subjects
only, so a story settled with no change never counts. `_digest` gives the headline and the `pieces` and `landed` the
hosted snapshot and the close-out read.

**Folded lists (V26-3601).** The line map's beat row unfolds `check.selected`'s checks and `handoff.checked`'s notes
(`FOLDED_LISTS` in `line-map.js`). `render_state.py`'s Markdown view and its built-in page print only each beat's
registry line, which counts them. Both kinds' `instruction` in `journal-kinds.json` says the notes and selection
"show in the record and the views".

**The Now page (V26-3861, V26-3859, V26-3637).** In `skills/delivery-views/assets/line-map.js`.

- `baseAwaitsRepair` reads the journal's last `base.broken` against `base.repaired`; no Now fixture has a repair
  after a break. The lane marks fold past three into "N more lanes"; every Now fixture has three lanes or fewer.
- `render.needs_summary` counts `item.get("who") or "lead"`, `run_delivery.needs_summary` `item.get("who", "lead")`,
  so an item whose `who` is null is counted under different holders.
- The forge-checks fact: `render.read_forge_block` reads `checks` from the forge snapshot's item for the integration's
  change request and the Now page words it. `work-snapshot/1` forbids `checks` on an item and `snapshot.py` never
  writes it, so the fact exists only in fixtures.
- The line map was redrawn since V26-3637 was filed: `Delivered.` and `FINISH_X` are gone. `nowState` takes
  `rejoinStage` when an integration step exists and every story landed, before the own-part sentence `across.partDone`
  gives, and the rejoin's finish post is `mergeX + geometry.streamEnd`. No test holds which sentence wins when both
  apply, nor where the post sits relative to the last step stop.

**The round card (V26-4033).** `run-summary.css` lays a round's findings out as a grid (`.run-findings`) of
`details.run-closures`, whose summary is a three-column grid; nothing gives the grid's items `min-width: 0`, so a long
code span or path widens the finding past the card.

**Overtaken items.** V26-3710, V26-4109, V26-4108, V26-3631 and V26-3633 are already fixed or pinned at `12a782df`,
and V26-3580's finding no longer holds; see Tracker changes before setup.

**What epics 2, 4 and 6 change first.**

- Epic 2 journals a pause, a candidate put back to the queue (`forge_unavailable`, `base_moved`), as
  `candidate.stopped` with `requeued: true` (its decision 20), adds `base.unverified` and `turn.joined`, and adds
  "behind exclusive ..." words to `wake_words` (its V26-4075). Its plan leaves `lead-wait`'s wake rules to this epic.
- Epic 4 adds the Needs you kinds `readyToStart` and `assignmentStranded`, a wake on a `lane.assigned` answering an
  `assignment.queued` (`wait_for_lead`, `WAIT_KINDS`, `wake_words`), and leaves the supervisor's attention and
  `missing_listener` to this epic.
- Epic 6's FT-2 parks a delivery waiting only on people: `parked_by(doc, needs)` and `park_step` inside the
  supervisor pass's `derive`, `parked.json`, a `parked` Needs you item holding nothing, and serve's slow refresh
  (`delivery_state.parked_interval`). A delivery is parked only when every holding item's `who` is `operator`.

Notes in `docs/solutions/` that bear on this work:
`integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md` (a cut carrying a member the
deployed viewer doesn't know is refused, which V26-4262's new hub mark meets) and
`integration-issues/hosted-viewer-hooks-the-line-map-by-exact-text-2026-11-20.md`.

## Scope

**V26-4206: pin `lead-wait`'s scope check before it replaces another listener.**

**V26-4189: read pid 1 as a real starter where it is not the system's init**, and say so in the orchestration guide.

**V26-4243: hear every stop.** A bare `lead-wait` starts from the last wait's restart; a listener that ends itself
logs a wake saying why; the supervisor names a live listener that hasn't woken for a stop it should have heard.

**V26-4236: age the lead's items, and wake on them.** A lead item left standing past `attention.leadSeconds` is
overdue, past `attention.operatorSeconds` it is the operator's to see; a lane quiet past
`attention.laneQuietSeconds` is an item; the wait wakes once when an attention item appears or turns overdue; a pause
wakes no wait.

**V26-4262: push a program's attention.** `program-wait` and `program-wake` for a program's coordinating session, a
configured notifier for the operator's digest, the hub listing a lead item overdue at the operator's level, and a
`page` mark for a member whose hosted page is out of date (V26-4233's want 4).

**V26-4030: bound the hosted cut's text.** A string longer than the schema allows is cut, saying so, in the cut only;
a stalled delivery catches up on its original link.

**V26-4204: republish an archive's final cut, and claim with no delivery.** One watcher per archive; a terminal cut
the viewer already holds is final; post-close writes don't refuse the final cut; each failed attempt is logged;
`claim` with no delivery open claims unattributed.

**V26-4233: retry finals until published, and resume a lapsed lease.** A delivery watcher resumes its own lapsed
lease while its seat publishes the delivery; a close whose final cut is pending leaves the archive's watcher running;
`hosted-retry --pending` and the hub's pass republish every archive whose final never published.

**V26-3711: document where the publishing token lives**, and have `doctor` say it.

**V26-4110: make the hosted viewer's second-publication test steady.**

**V26-4224: say when a publisher has stopped.** `hosted:` lines, Needs you, a wake and `doctor` read the publisher's
own state, never `current` while it is not.

**V26-4169: order the latest copy's swap with the record's writes.**

**V26-4231: the close's skipped full run gives this delivery's own reason**, and records a `lead-suite` run at the
final head instead of a skip.

**V26-4008: count pieces without removed stories, and a no-change settle as landed.**

**V26-3601: list the folded checks and notes in the Markdown view and the built-in page**, and say so in the registry.

**V26-3861: pin the Now page's repaired base and lane fold, and align `needs_summary`'s missing holder.**

**V26-3859: drop the forge-checks fact**, which nothing produces.

**V26-3637: pin the Now page's integration headline against a sibling's part, and the rejoin's finish post.**

**V26-4033: keep a round's findings inside its card.**

## Decisions recorded here

The operator's rulings, from the program plan:

1. **Candidate first** (program decision 4). This epic changes record shapes (see Record shape and release), so its
   wave goes out as a candidate.
2. **The base is asked at setup** (program decision 1).
3. **Known flakes proceed** (program decision 6), in this epic's own deliveries' suites, as epic 2 delivers it.

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

4. **A stall is a "Needs you" item that stood too long, not a missing lead action.** The journal doesn't record which
   writer acted, so "no lead action" can't be read from it. An item stands until its cause is answered, which is the
   lead's action. So `mark_overdue(items, now, limits)`, pure, called at the end of `needs_you`, gives an item
   `overdue: {level, seconds, limit}` when its `who` is `lead`, its kind is in `OVERDUE_KINDS` and its `since` is older
   than `attention.leadSeconds` (`level: "lead"`) or `attention.operatorSeconds` (`level: "operator"`).
   - `OVERDUE_KINDS`: `stopped`, `baseBroken`, `baseHealth`, `blocker`, `runnerHold`, `unaccepted`, `laneBlocked`,
     `laneAsks`, `healthFailed`, `readyToStart`, `assignmentStranded` (epic 4), and this epic's `laneQuiet`,
     `listenerDeaf` and `hostedStopped`. Progress and holds the lead chose are not stalls: `healthRunning`,
     `suiteRunning`, `paused`, `parked` (epic 6), `report`, `stale`, `feedbackOpen`, and an item with no `since`
     (the `listener` item, whose own mark already reaches the hub) never age.
   - Defaults: `leadSeconds` 1800, `operatorSeconds` 3600, `laneQuietSeconds` 3600, `deafSeconds` 120, in an
     `attention` block of `.agents/run-delivery.json` beside `leadWait`. Each is a whole number from 0 to 86400; 0 turns
     that rule off; `operatorSeconds` below `leadSeconds` is refused by `doctor`. A view never refuses over them: a
     bad value reads as the default, as `listener_grace_seconds` does.
   - Overdue changes no item's `holding`, `who` or `text`; the item's row says how long it has stood from `since`, as
     it does today, and wait-words gains the overdue phrase for the hub and the wake.
5. **A lane gone quiet is an item.** `quiet_lanes` (today's `_quiet_lanes`, made public and pure over `at`) gives a
   `laneQuiet` item, `who: lead`, holding nothing, for each lane `assigned`, `working` or `reviewing` whose row hasn't
   moved for `laneQuietSeconds`; its `since` is the moment it turned quiet (the last move plus the limit), so it ages
   from there.
6. **Heartbeats are what exists.** The lead's listener's heartbeat is its lease (`updatedAt` every 60 s, dead after
   180 s or with its pid), and the hosted watcher's is its owner record and `process_matches`. No new heartbeat file is
   written. A dead listener is today's `listener` item; a dead watcher is V26-4224's `hostedStopped` item.
7. **The wait wakes on attention, read from the record; no journal kind is added.** `wait_for_lead` reads the
   record's `needs-you.json` each poll, when it is the running supervisor's list and not stale (`running` and
   `staleAfter`, as `needs_count` reads it). An attention token is `kind@source@level`, `level` the item's overdue level
   or `new`; it covers items whose kind is `listenerDeaf`, `laneQuiet` or `hostedStopped`, and every item with
   `overdue`. A token not seen wakes once (`woke: "attention"`, the result's `attention` list giving each item's kind,
   text, since and level); `restart` carries `--seen-attention=<token>` for every standing one, and a token that
   clears is forgotten, as a blocked lane's is. Reason: the supervisor already derives these items each pass; a journal
   kind would duplicate them in the record and need clearing entries.
8. **A pause wakes no wait.** A `candidate.stopped` with `data.requeued` true, which epic 2 journals for a candidate
   put back to the queue, is left out of `wait_for_lead`'s events. It needs no lead action, and a stopped candidate
   (`requeued` absent or false) still wakes. `wake_words` is unchanged for it. A candidate paused again and again is
   still in the queue's row and history; a stop it ends in wakes.
9. **A bare `lead-wait` starts where the lead last stopped listening.** `lead_wait` without `--after` takes the last
   wait's restart when it fits the journal (`last_restart`, as `lead_wait_command` already does), with its seen
   conditions; any argument the lead gives overrides that argument. With no restart that fits, it starts after the
   journal's last entry, as today. It prints "listening after journal entry N" with where N came from. A wait that
   starts behind events wakes at once with them, which V26-4243's second acceptance asks.
10. **A listener that ends itself says so.** When `Listener`'s `ended` holds for any reason but `listener_ended`
    (the record gone or its close finished), it logs a wake `{"ok": false, "code": "listener_ended", "error": <why>}`
    (`starter_gone`), and under `--follow` prints its one line, before it exits 0. The unread wake then holds the stop
    hook, lists the `listener` item and is shown by `lead-wake` with the lead-wait to start. A close-finished end logs
    nothing, as today.
11. **A live listener that hears nothing is named.** `deaf_listener(c, doc, lease, now)` gives a `listenerDeaf` item,
    `who: lead`, holding nothing, when a live lease's `after` is below the id of an entry the wait would wake for (a
    `WAIT_KINDS` entry that decision 8 doesn't drop) journalled more than `attention.deafSeconds` ago. Its text names the
    entry, its kind, the listener's pid, and says to stop that listener by its pid and start the lead-wait `lead-wake`
    names. `since` is the entry's time. It clears once the lease's `after` passes the entry.
12. **Pid 1 is a starter unless it is the system's init.** At `lead_wait`'s start, when `os.getppid()` is 1, it reads
    pid 1's command name once (`ps -o comm= -p 1`, basename). `launchd`, `init`, `systemd`, `tini`, `dumb-init`,
    `catatonit` and `docker-init` mean the listener was re-parented: it started detached, and ends at its first check
    as today. Any other name means pid 1 started it: the lease's `parent` gains `starter: true` with pid 1's start time,
    `ended` compares `os.getppid()` with 1 as with any parent, and `parent_gone` judges it by its start time. An
    unreadable name is read as an init. The guide's lead-wait paragraph says this.
13. **A parked delivery (epic 6) is not stalled.** `parked` is not in `OVERDUE_KINDS`. Every item this epic adds holds
    nothing, so `parked_by` (every holding item is the operator's) reads the same list as before. A parked delivery's
    non-holding lead items (a stopped publisher, say) still age and reach the hub.
14. **Program push is a program wait, like the lead's.** `program-wait --plan PATH [--follow]` polls every `--poll`
    (default 60 s) with `program_refresh(c, plan, forge_after=HUB_FORGE_SECONDS)`, so it needs no hosted hub, and
    compares the hub's attention (decision 15's `needs` rows, and each line's `listener` and `page` marks) with what it
    has seen, by token `row@kind@since@level`. A token not seen is a wake: logged to `program-wakes.jsonl` in the hub's
    folder, one JSON line on standard output under `--follow`, and, when the wake carries an item that is new or turned
    operator-level, the configured notifier runs once. `program-wake --plan PATH` prints unread wakes and marks them
    read (`program-wakes.read`). No lease and no stop hook: the program session holds no delivery's stop. A host that
    can't keep a background command running is told to run it one-shot, as `lead-wait` is.
15. **The hub lists a lead item overdue at the operator's level.** `record_facts` keeps, beside the operator's items,
    each item whose `overdue.level` is `operator`, worded through wait-words as "The lead hasn't acted on this since
    {since}: {headline}". Such a line reads Needs you, since only the operator can move a lead who isn't acting.
16. **The operator's digest goes through a command.** `program.notify` in `.agents/run-delivery.json` is an argv; the
    program wait runs it with a `program-digest/1` document on standard input (`program`, `hub` link when hosted,
    `items`: `{row, key, what, since, waitingOn}`, where `waitingOn` is `lead` or `operator`), under a 30 s timeout. Its
    exit and last line go into the wake. A failure is said, not retried; the next wake carries the item again only if it
    changed level. No adapter ships here: messaging adapters are out of scope.
17. **The hub's `page` mark.** A member read from its record or archive whose hosted identity this publisher holds
    gets `{kind: "page", since, why}` when its `hosted-status.json` says `failed`, `stopped` or
    `final-publication-pending`, or a closed member's terminal cut isn't `final-published`; `since` is the status's
    `since` (V26-4233) or the receipt's `publishedAt`. It gets the same mark when its status says `current`, `pending`
    or `retrying` and its `hosted-owner.json` no longer matches a running process (`hosted.process_matches`, as decision
    20 reads it): a watcher that died leaves its last status, `current` included. Its `since` is then taken as decision
    20 takes it. A member from another repository, read from its hosted page,
    gets it when the cut's `/current` confirmation is older than `STALE_SECONDS`; then its copy's "Needs you" items are
    not listed, and the line's state is computed without them. A member read from its own record keeps its items: they
    are true locally whatever its page says. A record whose list says `running: false` gives no items, as today.
18. **A delivery watcher resumes its own lapsed lease while its seat publishes the delivery.** In `reconcile`, a lapse
    on a delivery is resumed, as a hub's is, when `render.review_state._collab().delivery_taken(directory)` is not
    `False` (an unshared record, or this seat holds `delivery` and has taken what was carried). Otherwise
    `resume_required` stands, as today: a seat that passed delivery on never takes it back. The adopt check still
    refuses any other owner.
19. **`hosted-delivery-status/1` gains `since`.** The watcher writes `since` (epoch milliseconds) with `retrying`,
    `failed`, `stopped` and `final-publication-pending`: the moment the current stretch away from `current` began,
    kept across writes of the same stretch. `status()` accepts it. Older status files without it stay valid.
20. **`hosted_info` reads the publisher's own state, and its liveness.** A status of `current`, `pending` or
    `retrying` whose owner record no longer matches a running process reads `stopped` with code `owner_gone`, and
    `since` the newest of the owner, status and identity files' modification times, or the receipt's last confirmation
    when that is later. The owner file alone won't do: `watch` writes it once, when it starts, so a watcher that ran for
    hours and died a moment ago would read as stopped for hours. `hosted_line` prints `hosted: <state> (<code> since <time>)
    <url>` for any state but `current` and the finals, and for `failed`, `stopped` and `owner_gone` adds the fix:
    `hosted-retry --resume`, or `lead-run --resume` when the token is unset. It never prints `current` unless the status
    says so and its owner runs.
21. **One watcher per archive, and a final the viewer holds is final.**
    - `hosted-retry --archive` while the archive's watcher holds its lock prints the archive's status and starts
      nothing, unless `--resume` and the status is `failed` or `stopped`, when it stops that watcher by its owner record
      and starts one.
    - In `terminal_step`, when the identity's receipt (after `reconcile`'s adopt) has the terminal cut's digest, the
      cut is published: the intent becomes `published` and the status `final-published`, whatever the local pending
      state said.
    - A record digest that changed after the notice while `finished_entry` is the same `delivery.closed` entry is a
      re-cut, not a refusal: the intent's `recordDigest` takes the record's, its `digest` and `sourceFingerprint` are
      cleared and the cut is captured again. Only a changed finished entry, or a record that reopened, is
      `terminal_source_changed`.
    - Every watcher, a delivery's too, appends one line per failed attempt (`{at, code, transient}`) to
      `hosted-watch.log` beside the record it watches, as a hub's watcher does to `hosted-hub.log`; `copy_latest` and
      `mirror_hosted` don't copy it.
22. **A pending final keeps a watcher, and is swept.** When `finalize_hosted` ends `final-publication-pending`, it
    first stops the live record's watcher (`hosted_call(c, "stop", c.state, c.delivery, ...)`, which writes its last
    mirror into the archive), and only then starts the archive's own watcher (`hosted_call(proxy, "retry", archived
    record, resume=True)`, as `hosted_retry --archive --resume` does), so the retry outlives `lead-retire` and at most
    one watcher publishes the identity at a time. Without the stop, the live watcher keeps retrying the terminal cut
    and its `mirror_hosted` overwrites the archive's `hosted-owner.json`, identity and status under only
    `hosted-mirror.lock`, so the archive's owner record names the wrong pid and two writers race on one epoch. `hosted-retry --pending` runs that retry for every
    archive under the archive location whose terminal isn't `final-published` and whose watcher isn't running, and
    prints one line each. The hub's pass (`program_links`) does the same for its own archived members, beside its
    link republish. `FINAL_RETRY_SECONDS` stays 600: a viewer down longer is caught by the next sweep. The terminal
    intent's shape doesn't change.
23. **`claim` with no delivery claims unattributed.** When `cfg()` can't tell the delivery and `--delivery` isn't
    given, `claim` builds its config with no delivery, claims with `delivery: None`, labelled by `--label`, and says
    "no delivery: the claim is unattributed". `--now` with no delivery records its override in the machine ledger only,
    since there is no journal. A delivery that can be told is used as today.
24. **The hosted cut bounds its text; the record keeps it whole.** `public_projection.project` walks the cut after
    projection and before `validate`, and cuts each string value over 65,536 characters to its first 65,000, followed
    by " … (N characters; the record holds them whole)". Keys are not cut: a key over 2,048 characters still refuses
    the cut. A cut that was refused only for length publishes, on the same link, when its watcher runs the fixed
    generation: a running watcher keeps the old `public_projection` loaded until the generation changes and it restarts.
25. **The close's skip reason is the close's own.** `record_focused` composes `reason` from this delivery's facts:
    "the base declares the focused posture on <source> at <tip>; no full run at <head>". The declaration's own text is
    not copied into the skip's log entry, `fullhealth.skipped`'s `why`, the plan's `closeOut` or `closed.json`.
    `posture.changed` keeps the declaration's text: it reports the declaration. Before skipping, it reads the suite log:
    a `lead-suite` run whose `commit` is the final head, or whose tree is the head's tree, is recorded as the head's
    result (`{head, result, source: "lead-suite", commit, log}`) with no skip, whatever its result; under `focused` the
    close isn't held by it. `.agents/delivery-posture.json` is not changed: the close no longer quotes it.
26. **The latest copy swaps under the state lock.** `copy_latest` mirrors the hosted sidecars into the staging copy
    and swaps it in while it still holds the state lock it copied under, so copies land in the order they read. The
    mirror's own lock is the staging folder's, so no lock is taken twice.
27. **Counting pieces.** `_pieces` leaves out every subject the plan marks `removed`, whatever entry names it.
    `landed` counts `candidate.merged` subjects and stories settled with no change (a planned row at stage `settled`,
    or a `handoff.accepted` with `settled` true). The headline says "Nine pieces landed, one with no change needed",
    built from the narrator's own word helpers; with no no-change settle it reads as today, and every story golden
    stays byte-identical.
28. **The folded lists are listed.** The Markdown view lists `check.selected`'s checks and `handoff.checked`'s notes
    as sub-items under the beat, and the built-in page as a nested list, in full, as the line map's fold names them.
    Both kinds' `instruction` says the views name each note and check.
29. **A missing holder is the lead's, in both copies.** `run_delivery.needs_summary` takes `item.get("who") or
    "lead"`, as `render.needs_summary` does, so a null or empty `who` counts as the lead's.
30. **The forge-checks fact is dropped.** `read_forge_block`'s checks, the Now page's "N forge checks fail" fact and its
    "checks are still running" stage, and their paragraph in `skills/delivery-views/SKILL.md` go. Producing it would
    mean two more forge reads per refresh per delivery (the request's checks and the target's) through epic 6's shared
    budget, in two adapters, for a fact the merge queue's own checks already give. `work-snapshot/1` and the hosted
    snapshot schema are not changed, so no cut or snapshot written before is refused.
31. **V26-3637 is re-read against today's line map.** Its pins become: with an integration step whose stories have
    all landed and `across.partDone` set, the Now count says the rejoin's sentence and `#now .say-across` holds nothing
    until the step lands, then the own-part sentence and the rest; and the rejoin's finish post sits past the last
    `#line .mg-step` stop. Each is proved by a mutant of today's code: swapping the `rejoinStage` and own-part
    precedence, and drawing the post at a fixed x.
32. **The round card's grid items may shrink.** `.run-findings > li`, `.run-closures` and their summary's text column
    get `min-width: 0`; code spans and file references in a finding wrap with `overflow-wrap: anywhere`. Keyboard
    expansion and the focus ring are unchanged.
33. **The second-publication test reads now.** In `hosted-viewer.spec.ts`, after the second publish the test calls
    the page's own store to read at once (`window.deliveryStateStore.poll()`, which `viewer.ts` exposes), rather than
    waiting on the store's 5 s timer under a loaded browser, and then waits for the text under the same 25 s cap. What the test proves (the deployed assets, the signed-out page and a later publication) is unchanged.
34. **Three lanes.** Lane 1 owns the listener, the wait, attention and the program wait. Lane 2 owns hosted
    publishing, `claim` and the token's docs. Lane 3 owns the views' facts and the close's records. Two lanes edit one
    function only in `needs_you`, where lane 2 adds one line (see Shared resources).

## Out of scope

- Lease length and renewal cadence on the viewer (V26-4224 scope 4).
- A shared forge rate budget (epic 6, V26-4228), which knocked publishers over in V26-4233; this epic makes them recover.
- Which stops the queue makes and how they are journalled (epic 2). This epic only decides which of them wake.
- A timed-out or failed check's evidence and logs (epic 5). The 164,896-character diagnostic in V26-4030 is cut in the
  hosted cut only; how a check's diagnostic is kept is epic 5's.
- The hub's member states while planned, a member closed on another machine, named waits (epic 7). V26-4262 builds on
  `program_state.py` as it is; epic 7 builds on V26-4262.
- Messaging adapters and a Slack or Discord notifier (V26-4171).
- A general check that every field a view reads is written by some producer. This epic removes the one orphan found
  (decision 30); a schema-to-reader cross-check over the page's several hundred reads is a design of its own, filed at
  close if the lead judges it worth it.
- Changing the hosted viewer's stale threshold or its live line's words.
- Changing `.agents/delivery-posture.json` or `.agents/run-delivery.json` in this repository (approval handoff 4).

## Finish line

1. A queue stop journalled during a follow listener's first check, and one journalled between two of its waits, each
   wake it; a bare `lead-wait --follow` started after an unseen stop delivers it at once; a follow listener whose
   starter goes away logs a `listener_ended` wake that `lead-wake` shows; a live listener whose `after` stays behind a
   stop for `deafSeconds` gives a `listenerDeaf` item; a pause (`requeued: true`) wakes no wait.
2. A listener started by a pid 1 that is not an init keeps listening past its first check; one re-parented to an init
   ends as today. The guide says so.
3. A seat without `delivery` running `lead-wait --target-quiet N` over another known session's live listener is
   refused with `scope.not_held`, sends no signal, and changes neither the lease nor the record; the mutant that moves
   `require_scope` after `replace_listener` fails it.
4. A stopped candidate the lead leaves for `leadSeconds` is overdue at `lead` in `needs-you.json`, wakes a running
   wait once, and past `operatorSeconds` shows on the hub as the operator's, in `program-wait`'s wake and in the
   notifier's digest, naming the stop and how long it has stood; it clears when the stop is answered. A lane quiet past
   `laneQuietSeconds` is a `laneQuiet` item. A parked delivery stays parked.
5. A program member's attention changes and a running `program-wait --follow` prints a wake within one poll; the
   notifier gets a `program-digest/1` document for a new or newly operator-level item.
6. A delivery publisher whose lease lapses resumes by itself while its seat publishes the delivery; one on a seat that
   passed delivery on stops at `resume_required`. A publisher that gets three 429s and then success reaches `current`
   without `resume_required`.
7. A stopped publisher (`failed`, `stopped`, or a watcher that died) shows on every `hosted:` line with its code and
   since when, never `current`; Needs you lists one `hostedStopped` item naming the fix, a running wait wakes once, and
   `doctor` warns; all clear once the page is current.
8. A delivery closed while the fixture viewer is down leaves the archive's watcher running after `lead-retire`; when
   the viewer returns within its window the page reaches `final-published` with no command; after the window,
   `hosted-retry --pending` or the hub's pass publishes it.
9. A second `hosted-retry --archive` while a retry's watcher runs starts nothing; an archive `lead-retire` wrote beside
   reaches `final-published` with one `hosted-retry --resume`; a terminal cut the viewer already holds reads
   `final-published`; each failed attempt is a line in `hosted-watch.log`.
10. `claim --slots 1 -- true` on `main` with no delivery open exits 0 under an unattributed claim.
11. A journal entry holding a string at the limit, one over and 164,896 characters long publishes, with the long
    strings cut and marked in the cut and whole in the record; local and hosted Now, line map and history agree on
    status, counts, decisions and final head after a later merge and close; a delivery already stalled on
    `snapshot.text_bound` catches up on its original link when its watcher runs the fixed generation.
12. The hub shows a `page` mark, and no "Needs you" from the page, for a member whose page is out of date; a paused
    member with an empty list never shows Needs you.
13. `docs/own-deliveries.md` says where the publishing token is kept and exports it from `~/.zshenv`; `doctor`'s hosted
    row names that place when the variable is unset.
14. The second-publication browser test passes ten runs in a row on the mobile project while the machine is loaded.
15. `latest/needs-you.json` matches the record once the supervisor stops, under two copies forced to swap out of
    order; the named supervisor test passes ten runs under load.
16. A focused close's skip names no other delivery's key and no commit outside this delivery's history; a `lead-suite`
    run at the final head is recorded as the head's result.
17. A record with eight merged stories, one settled with no change and one added then removed reads "Nine pieces
    landed, one with no change needed", with the digest's `pieces` and `landed` 9 and 9; every story golden is
    unchanged.
18. The Markdown view and the built-in page list a `check.selected`'s checks and a `handoff.checked`'s notes.
19. The repaired-base and lane-fold mutants each fail a page test; both `needs_summary` copies count a null `who` as the
    lead's; no page text or doc names the forge-checks fact; V26-3637's two mutants each fail a page test.
20. An expanded fixed finding with long code and paths, beside a collapsed sibling, stays inside its round card at
    1683x1191 and at 390 wide, in a browser test.
21. Every new Needs you kind, wait field, status field, mark kind and configuration key is in the wait-words table,
    the schemas, `config.md` and the guide, and their pins pass.
22. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4206, V26-4189, V26-4243, V26-4236, V26-4262 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/render.py`, `skills/delivery-views/assets/program.js`, `skills/delivery-views/references/program.schema.json`, `skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/delivery-views/SKILL.md`, `tests/test_lead_wait.py`, `tests/test_collab_colead_runtime.py`, `tests/test_waits.py`, `tests/test_needs_kinds_docs.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_run_delivery.py`, `tests/test_program_state.py`, `tests/test_program_view.py`, `tests/test_program_hub_docs.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4030, V26-4204, V26-4233, V26-3711, V26-4110, V26-4224 | `skills/delivery-views/scripts/hosted.py`, `skills/delivery-views/scripts/public_projection.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/wait-words.json`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `docs/own-deliveries.md`, `hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_waits.py`, `tests/test_needs_kinds_docs.py`, `tests/test_own_deliveries.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 3 | V26-4169, V26-4231, V26-4008, V26-3601, V26-3861, V26-3859, V26-3637, V26-4033 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/narrator.py`, `skills/orchestrate-work/scripts/render_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/delivery-views/scripts/render.py`, `skills/delivery-views/assets/line-map.js`, `skills/delivery-views/assets/run-summary.css`, `skills/delivery-views/SKILL.md`, `skills/run-delivery/references/config.md`, `hosted/delivery-viewer/test/browser/run-summary-layout.spec.ts`, `tests/test_run_delivery_supervisor.py`, `tests/test_narrator.py`, `tests/test_orchestration_render.py`, `tests/test_journal_kinds.py`, `tests/test_delivery_views_render.py`, `tests/test_delivery_views_hosted.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_page.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |

Every path exists at `12a782df` except `hosted/delivery-viewer/test/browser/run-summary-layout.spec.ts`, a Playwright
spec the viewer's browser run picks up by folder; no Python test module, script or catalogue check is added, so no
catalogue entry, registry list or lock output is added by hand. Shared files are split by function under Shared
resources.

## Stories

### V26-4206. Pin lead-wait's delivery-scope check before it replaces another listener

Lane 1, tier 1, not blocked. Test-first. Files: `tests/test_collab_colead_runtime.py`.

**Design.** No change to `lead_wait`. One method beside `test_only_the_delivery_holder_sets_the_settle_window`, on the
fixture that test already builds.

**Test scenarios.**

- A live lease on the record from another known session, with a matching `pidStarted`, `process_started` patched and
  `os.kill` recorded; this session, which doesn't hold `delivery`, runs `lead-wait --target-quiet 5`: refused with
  `scope.not_held`, no signal sent, the lease file and every record file byte-identical.
- The same on the seat holding `delivery`: the other listener is signalled, the lease is taken and the settle window is
  written.
- Proved red by moving `require_scope` after `replace_listener` (and restored), with the provenance digest refreshed
  beside the mutant as `AGENTS.md` describes.

### V26-4189. Keep a follow listener whose real starter is pid 1, and say how pid 1 is read

Lane 1, tier 1, after V26-4206. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_lead_wait.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 12.

- A pure `init_name(name)` says whether a command name is one of the init names; `pid_one_starts(read=...)` reads pid
  1's name once and returns whether pid 1 is a real starter.
- `lead_wait` decides at start: a real starter gives the lease `parent: {pid: 1, started, starter: true}` and an
  `ended` that compares `os.getppid()` with 1 as with any parent; otherwise today's `parent == 1` rule.
- `parent_gone` reads a `parent.pid` of 1 as detached unless `starter` is true, when it compares the start time.
- The guide's lead-wait paragraph names the rule and the init names.

**Test scenarios.** In `LeaseTests` and `ListenerEndedTests`.

- `getppid` 1 with pid 1 named `node`: the listener's `ended` is false at its first check, the lease records
  `starter: true`, and `lead_listener` reads it as live.
- `getppid` 1 with pid 1 named `launchd`, `systemd`, `tini`, or unreadable: ends at its first check, as
  `test_a_listener_whose_starter_was_gone_before_it_read_its_parent_ends` pins today.
- A `starter` lease whose pid 1 now has another start time reads as gone.

### V26-4243. Hear every stop: start from what the lead last saw, say when a listener ends, and name a deaf one

Lane 1, tier 1, after V26-4189. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_lead_wait.py`, `tests/test_waits.py`,
`tests/test_needs_kinds_docs.py`, `tests/test_run_delivery_supervisor.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 8 to 11.

- `lead_wait` without `--after`: `last_restart` when it fits, merged under the lead's own arguments; prints where it
  starts.
- `Listener.wait`: when `ended()` holds and `listener_ended(c)` doesn't, log the `listener_ended` wake (and print its
  line under follow) before setting the code. `Listener` takes a `why` callback alongside `ended` so it can name the
  reason; `lead_wait` passes one.
- `wait_for_lead` leaves out `candidate.stopped` entries with `data.requeued` true.
- `deaf_listener` in `run_delivery.py`, pure over the record, the lease and the clock; a new `attention_needs(c, doc)`
  returns it, and `needs_you` calls `attention_needs` once, after its listener items. `NEED_SCOPES` gains
  `listenerDeaf: "seat:<writer>"`; wait-words gains its headline, why, clears and who.
- `config.md` gains the `attention` block with `deafSeconds` (the rest comes with V26-4236); the guide's listener
  paragraph and `SKILL.md`'s `lead-wait` row say decisions 9 and 10.

**Extension pins this story owns.** The Needs you kind tables in `tests/test_waits.py` (the headline table and the
`NEED_SCOPES` table) and `tests/test_needs_kinds_docs.py` gain `listenerDeaf`.

**Test scenarios.** In `FollowTests`, `FollowRecordTests`, `RestartTests`, `EventTests` and `LeadWakeTests` of
`tests/test_lead_wait.py`, with `FakeWait` and `Inner` as those classes use them, and one supervisor pass row.

- A `candidate.stopped` appended while the follower's first wait is reading (the fake wait's first read hook) wakes
  it; one appended between two follow waits (after one returns, before the next starts) wakes the next.
- A bare `lead-wait --follow` after a wait whose restart says `--after 10`, with entry 11 a `candidate.stopped`: wakes
  at once with entry 11. With no prior wait output, it starts at the journal's end, as today.
- The lead's own argument wins over the restart: a prior restart says `--after 10` and the lead runs
  `lead-wait --after 5`, with entry 7 a `candidate.stopped`: it wakes with entry 7. A prior restart whose `--after`
  exceeds the journal's last id doesn't fit: the wait starts at the journal's end.
- A follower whose `getppid` changes logs one `listener_ended` wake and prints one line; `lead-wake` shows it and names
  the lead-wait to start; a follower whose close finished logs nothing.
- A `candidate.stopped` with `requeued: true` wakes no wait; one without `requeued` wakes; one with `requeued: false`
  set explicitly wakes.
- A live lease with `after` 10 and a `candidate.stopped` at 11 journalled 200 s ago (`deafSeconds` 120): one
  `listenerDeaf` item naming entry 11 and the pid; at 60 s ago, none; with `after` 11, none; `deafSeconds` 0, none.
- A live lease with `after` 10 where entry 11, journalled 200 s ago, is a kind outside `WAIT_KINDS`: no item. The same
  with entry 11 a `candidate.stopped` with `requeued: true`: no item.

### V26-4236. Mark a lead item that stood too long, raise a quiet lane, and wake once for each

Lane 1, tier 1, after V26-4243. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `tests/test_waits.py`,
`tests/test_lead_wait.py`, `tests/test_needs_kinds_docs.py`, `tests/test_run_delivery_supervisor.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 4 to 7 and 13.

- `attention_limits(c)` reads the `attention` block (decision 4's bounds, defaults on anything else); `doctor` warns on
  a bad value or `operatorSeconds` below `leadSeconds`.
- `mark_overdue(items, now, limits)`, pure, adds `overdue` to qualifying items; `needs_you` returns
  `mark_overdue(items, ...)` as its last step.
- `delivery_state.quiet_lanes(state, limit, at)` replaces `_quiet_lanes`, with the wait's call unchanged;
  `attention_needs` adds a `laneQuiet` item per quiet lane. `NEED_SCOPES` gains `laneQuiet: "lane:<lane>"`.
- `wait_for_lead` gains `seen_attention` and the attention read (decision 7), `woke: "attention"`, `attention` in the
  result, `--seen-attention` in `restart` and the parser (`_add_wait_arguments`, `wait_arguments`). `is_wake` treats
  `attention` as a wake. `wake_words` prints one line per attention item.
- wait-words gains `laneQuiet`'s rows and the overdue phrase ("has stood for {age}, past the lead's limit", and the
  operator's form) used by `wake_words` and V26-4262.
- `config.md` documents the `attention` block; the guide says what ages, what wakes and that a pause doesn't;
  `skills/orchestrate-work/SKILL.md` states the stall rule in a sentence.

**Extension pins this story owns.** `laneQuiet` in the Needs you kind tables; the wait result's keys and `restart`'s
flags wherever `tests/test_lead_wait.py` lists them (`OutputTests`, `RestartTests`); the `attention` block in any
`config.md` pin.

**Test scenarios.** `mark_overdue` and `quiet_lanes` in-process with a fixed `now`; the wait in `tests/test_lead_wait.py`
with its record fixture and a written `needs-you.json`; one supervisor pass in `tests/test_run_delivery_supervisor.py`
on an existing pass fixture.

- A `stopped` item with `since` 31 min ago: `overdue.level` `lead`; 61 min: `operator`; 29 min: none. `leadSeconds` 0:
  none. A `stopped` item 61 min old with `operatorSeconds` 0: overdue at `lead`, never at `operator`.
- A `healthRunning`, `parked` or `listener` item of any age: never overdue.
- A working lane unmoved for 61 min with `laneQuietSeconds` 3600: one `laneQuiet` item whose `since` is the last move
  plus 3600 s; unmoved for 59 min with `laneQuietSeconds` 3600: none; unmoved for 61 min with `laneQuietSeconds` 0:
  none; a lane `idle`: none.
- A wait with a `hostedStopped` item in a running, fresh list: wakes `attention` once; restarted with its `restart`,
  stays quiet; the item cleared and raised again with a new `since`: wakes again. A list with `running: false` or past
  `staleAfter`: no attention wake.
- A wait over a running, fresh list holding a `stopped` item that isn't overdue and a `healthRunning` item: no
  `attention` wake. A new `laneQuiet` item in the list: wakes `attention` once.
- A `stopped` item turning overdue at `lead`, then at `operator`: two wakes, one for each level.
- `attention_limits` given `"abc"` and 90000: each reads as its default. In `RunDeliveryDoctorTests`: `operatorSeconds`
  600 with `leadSeconds` 1800 warns; a value of `-1` or `"abc"` warns.
- One pass of a delivery whose only holding item is the operator's (epic 6's parked case), with a stopped publisher
  item standing: still parked, the publisher item still ages.

### V26-4262. Push a program's changed attention to its coordinating session and the operator

Lane 1, tier 1, after V26-4236 and V26-4233. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/delivery-views/scripts/program_state.py`, `skills/delivery-views/scripts/render.py`,
`skills/delivery-views/assets/program.js`, `skills/delivery-views/references/program.schema.json`,
`skills/delivery-views/references/hosted-program-snapshot.schema.json`, `skills/delivery-views/SKILL.md`,
`skills/orchestrate-work/references/wait-words.json`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_program_state.py`, `tests/test_program_view.py`,
`tests/test_program_hub_docs.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 14 to 17.

- `program_state.record_facts` keeps operator-level overdue items (decision 15), worded by `need_words` through the
  overdue phrase; `folder_facts` reads the member folder's `hosted-status.json`, `hosted-identity.json`,
  `hosted-owner.json` and terminal state, checks the owner with `hosted.process_matches` (called, not edited; the
  liveness check is a parameter so the pure function stays testable) and passes them to a new pure `page_mark(...)`; `line_marks` adds the `page` mark; for a hosted copy whose
  confirmation is stale, `record_facts` is given no needs. `MARKS` gains `page`.
- `program.schema.json` and `hosted-program-snapshot.schema.json` add `page` to the mark kinds; `program.js` words it
  ("page out of date since ..."); `render.program_lines` passes it as it passes the others.
- `run_delivery.py`: `program_hosted` keeps the cut's `/current` confirmation time beside the copy, for decision 17;
  `program_wait_command` and `program_wake_command` with their parser entries; `attention_tokens(doc)`, pure;
  `notify_digest(c, doc, items)` running `program.notify`.
- `skills/run-delivery/SKILL.md` gains the two commands' rows; `config.md` documents `program.notify` and
  `program-digest/1`; `skills/delivery-views/SKILL.md`'s hub section names the `page` mark and the escalated items.

**Extension pins this story owns.** `MARKS` and the mark-kind enums wherever `tests/test_program_state.py`,
`tests/test_program_view.py` and the hub page tests list them; the hub doc pins in `tests/test_program_hub_docs.py`.

**Test scenarios.** In-process over `program_state` (`MarksTests`, `RecordFactsTests`, `AttentionTests`), `program-wait`
over the `Repository` fixture in `tests/test_program_view.py` with `--poll` small and a fake clock where the command
takes one, and one page case in the hub page tests.

- A member record with a lead `stopped` item overdue at `operator`: the hub line reads Needs you with "The lead
  hasn't acted on this since ..."; at `lead`: not listed.
- A member whose `hosted-status.json` says `failed` since T: a `page` mark since T, its record's items still listed. A
  hosted copy whose confirmation is two hours old: a `page` mark and no items. A closed member whose terminal is
  `final-publication-pending`: a `page` mark.
- A member whose `hosted-status.json` says `current` and whose owner pid is gone: a `page` mark, its `since` taken as
  decision 20 takes it.
- The deny side, in `MarksTests`: a running member whose `hosted-status.json` says `current` with its owner running has
  no `page` mark and its items are listed; a closed member whose terminal is `final-published` has no marks; a hosted
  copy confirmed 5 minutes ago has no `page` mark and its operator items are listed.
- `test_a_closed_record_has_no_waits_and_no_marks_and_adds_nothing` (`tests/test_program_state.py`) is narrowed, not
  deleted: it keeps its pin for a closed record whose terminal is `final-published` (or that has no hosted identity),
  and the pending-final case moves to the row above.
- A member list with `running: false` and no items, paused: never Needs you (pinned).
- `program-wait` over a program whose member gains an operator item between two polls: one wake, logged, printed
  under `--follow`; the same item at the next poll: no wake; `program-wake` prints it and marks it read.
- With `program.notify` set to a fixture script: it receives one `program-digest/1` naming the row, key, what, since and
  `waitingOn`; a script that exits 1 is said in the wake; without `program.notify`, nothing runs.
- The hub page shows "page out of date since ..." for a `page` mark.

### V26-4030. Bound the hosted cut's text so the hosted page keeps up with the local view

Lane 2, tier 1, not blocked. Test-first. Files: `skills/delivery-views/scripts/public_projection.py`,
`tests/test_delivery_views_hosted_projection.py`, `tests/test_delivery_views_hosted.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 24. A pure `bounded(value)` in `public_projection.py`, called by `project` before `validate`. The
cut's `sourceFingerprint` is unchanged by it, since it is the source's.

**Test scenarios.** Projection rows in `tests/test_delivery_views_hosted_projection.py` beside the `text_bound` rows;
one end-to-end row in `tests/test_delivery_views_hosted.py` on its fixture viewer and publisher.

- A `candidate.stopped` whose diagnostic is 65,536 characters: unchanged in the cut; 65,537 and 164,896: cut to
  65,000 plus the marker; the record's journal still holds all of it.
- A key of 2,049 characters: still `snapshot.text_bound`.
- End to end: a delivery whose journal gains a 164,896-character diagnostic, then a merge and a close, publishes each
  cut; the hosted cut's Now, line map and history data equal the local view's on status, counts, decisions and final
  head.
- A delivery whose watcher is `retrying` `snapshot.text_bound` under the old projection reaches `current` on the same
  public id once the projection bounds the text, with its journal untouched.

### V26-4204. Republish an archive's final cut once, from its terminal state, and let claim run with no delivery

Lane 2, tier 1, after V26-4030. Test-first. Files: `skills/delivery-views/scripts/hosted.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 21 and 23.

- `hosted_retry` (archive path) and `start`: decision 21's one-watcher rule.
- `terminal_step`: the published-receipt test and the re-cut on a changed record digest with the same finished entry;
  `request_terminal` accepts a re-cut of the same entry.
- `watch`: the `hosted-watch.log` line in its error handler, for both kinds; `start` keeps the hub's log as it is.
- `claim`: decision 23; the parser's `claim` entry and `SKILL.md`'s `claim` row say it.

**Test scenarios.** On the fixture viewers and archives `tests/test_run_delivery_hosted.py` and
`tests/test_delivery_views_hosted.py` already build.

- A closed fixture delivery whose writer lease expired before close: the watcher's retry publishes the final cut.
- A fixture archive gains a file beside it and a journal entry after `delivery.closed`, with the same finished entry:
  `hosted-retry --archive --resume` reaches `final-published`.
- An archive whose viewer already holds the terminal digest, with local state `final-publication-pending`: one retry
  reads `final-published` and sends no snapshot.
- Two `hosted-retry --archive` while the first's watcher runs: the second starts no process and prints the status.
- On the same fixture archive, the archived journal's `delivery.closed` entry replaced by a later one:
  `terminal_source_changed`, no snapshot sent. The record reopened after the notice: `terminal_source_changed`.
- A forced `writer_fenced` and a `source_missing`: one line each in `hosted-watch.log`.
- `claim --slots 1 -- true` in a fixture repository on `main` with no open delivery: exits 0, the ledger's claim has no
  delivery and the given label.

### V26-4233. Resume a lapsed lease by itself, keep a pending final's watcher past retire, and sweep pending finals

Lane 2, tier 1, after V26-4204. Test-first. Files: `skills/delivery-views/scripts/hosted.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery_hosted.py`, `tests/test_delivery_views_hosted.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 18, 19 and 22.

- `Publisher.reconcile`: a delivery's lapse resumes when `delivery_taken` is not `False`; the watcher passes the check
  in as a callback so `Publisher` stays testable.
- `watch` writes `since` with each non-current status, kept across one stretch; `status()` accepts it.
- `finalize_hosted`, when it ends pending, stops the live record's watcher and only then starts the archive's watcher
  with `resume=True` (decision 22); `hosted_retry` gains `--pending` (decision 22) and
  its parser entry; `program_links` sweeps its own archived members' pending finals beside `republish_archived`.
- `config.md`'s hosted section and `SKILL.md`'s `hosted-retry` row say decision 18 and 22.

**Test scenarios.**

- A delivery publisher whose fixture viewer's lease is forced to lapse: resumes on its own, `current`, no
  `resume_required`. The same on a fixture shared record whose seat passed delivery on: `failed` `resume_required`.
- A publisher whose fixture viewer answers three 429s and then success: `current`, with `retrying` and its `since` in
  between; the `since` written with the first `retrying` equals the one written with the third, and `current` carries
  none. A stretch that returns to `current` and then fails again gets a later `since`.
- A delivery closed while the fixture viewer is down, then retired: the archive's watcher runs after the live record is
  gone; the live record's owner is not running once the archive's watcher has started, and the archive's
  `hosted-owner.json` names the archive watcher's pid through `lead-retire`; the viewer back within the window:
  `final-published` with no command.
- An archive pending past its window with no watcher: `hosted-retry --pending` starts one and it publishes; an archive
  already `final-published` is not touched; the hub's pass publishes its member's pending final.

### V26-3711. Say where the publishing token is kept, export it in the recipe, and have doctor name the place

Lane 2, tier 1, after V26-4233. Sensor-only for the docs, test-first for `doctor`. Files:
`docs/own-deliveries.md`, `skills/run-delivery/scripts/run_delivery.py`, `tests/test_own_deliveries.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.**

- `docs/own-deliveries.md`: "Credentials" adds the store step for the publishing token and its export line, `export
  AGENT_SKILLS_DELIVERY_PUBLISH_TOKEN="$(security find-generic-password -s v26.hosted-delivery-publishing -a
  agent-skills -w 2>/dev/null)"`, and "Then export them from `~/.zshenv`"; "Hosted progress" says the recipe supplies it
  to every shell, so `lead-init` and `lead-run --resume` find it, and that a running supervisor still needs a restart
  to take a later export.
- `Doctor.hosted`: with the variable unset, the row says where `docs/own-deliveries.md` says it is kept: "export it
  from where the repository's own guide keeps it (`docs/own-deliveries.md`, Hosted progress), then restart the
  supervisor with lead-run --resume". The words name the guide, never a value.

**Test scenarios.** The pins of `test_the_credentials_give_an_agent_shell_the_key_from_the_keychain` move to "export
them" and gain the token's line; a hosted section pin; one `RunDeliveryDoctorTests` row with the variable unset.

### V26-4110. Make the hosted viewer's second-publication browser test read the publication at once

Lane 2, tier 1, after V26-3711. Characterization-first. Files: `hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts`.

**Design.** Decision 33.

**Test scenarios.** First, at the base, the spec's mobile project run with `--repeat-each 20` while another
delivery's suite or `run-tests.py --workers 8` occupies the machine, recording whether it times out (the evidence of
the flake; if it never fails at the base, that is recorded and the change still lands, since it removes a timer race).
After the change: ten runs in a row on the mobile project under the same load pass.

### V26-4224. Say a publisher has stopped wherever the lead looks, and never call it current

Lane 2, tier 1, after V26-4110 and V26-4236. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/wait-words.json`, `skills/run-delivery/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery_hosted.py`, `tests/test_run_delivery_supervisor.py`,
`tests/test_waits.py`, `tests/test_needs_kinds_docs.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decisions 7 and 20.

- `hosted_info`: the owner-liveness read; `hosted_line`: the code, since and fix.
- `hosted_needs(c)`: one `hostedStopped` item, `who: lead`, holding nothing, `since` from the status, when the
  delivery publishes on this seat (`delivery_publishes`) and `hosted_info` says `failed`, `stopped`, or `retrying` for
  longer than `attention.leadSeconds`; its text names the code and the command. `needs_you` gains one line, `items +=
  hosted_needs(c)`, before `mark_overdue` (see Shared resources). `NEED_SCOPES` gains `hostedStopped: "delivery"`.
- The wake is V26-4236's attention wake, which already covers `hostedStopped`.
- `Doctor.hosted` warns on a stopped publisher with the same words; `config.md` and `SKILL.md` say what the `hosted:`
  line shows.

**Extension pins this story owns.** `hostedStopped` in the Needs you kind tables in `tests/test_waits.py` and
`tests/test_needs_kinds_docs.py`.

**Test scenarios.**

- A status file `failed` / `resume_required` read by `hosted_line`: "hosted: failed (resume_required since ...)" with
  the fix; by Needs you: one `hostedStopped` item; by a running wait: one wake; the status then `current` with its
  owner running: no item, no line but `current`.
- A status `current` whose owner pid is gone: `stopped` `owner_gone`, never `current`.
- The owner file's mtime 3 hours old, `hosted-status.json` `current` with an mtime 1 minute ago, the owner pid gone:
  `stopped` `owner_gone` with `since` the status file's mtime, and Needs you gives a `hostedStopped` item with no
  `overdue`. With the receipt's last confirmation later than every file, `since` is that confirmation.
- In `RunDeliveryDoctorTests`: a status `failed` / `resume_required` warns, naming the fix.
- `retrying` for 10 minutes: no item; for 31 minutes: one.
- On a shared record's seat that doesn't publish: no item.

### V26-4169. Swap the latest copy in under the state lock, so a later copy can't be replaced by an earlier one

Lane 3, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_run_delivery_supervisor.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 26.

**Test scenarios.**

- Two `copy_latest` calls whose copies are forced out of order (the first's copy patched to pause until the second has
  read and written): the later record state is the one in `latest`.
- `SupervisorTrackerTests.test_the_line_map_shows_each_pass_s_needs_you_and_none_once_the_supervisor_stops` ten runs
  under load (another suite or `run-tests.py --workers 8` running), all passing.

### V26-4231. Give a focused close's skipped full run its own reason, and record a lead-suite run at the final head

Lane 3, tier 1, after V26-4169. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `tests/test_run_delivery_supervisor.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 25. A pure `suite_at(entries, head, tree_of)` reads the suite log for a run at the head;
`record_focused` calls it before its skip and composes the reason. `config.md`'s posture section says what a focused
close records.

**Test scenarios.** On the close-out fixtures of `tests/test_run_delivery_supervisor.py` that already declare a focused
posture.

- A declaration whose reason names another key and commit: the skip's reason, `fullhealth.skipped`'s `why` and
  `closed.json` name neither, and say the posture, source, tip and head.
- A `lead-suite` run at the final head that passed: recorded as the head's result with `source: lead-suite` and its
  log; no skip, no `fullhealth.skipped`. One whose commit differs but whose tree is the head's: the same. One that
  failed: recorded as failed, and the close isn't held.
- No run at the head, with the suite log holding a passed `lead-suite` run at an earlier commit with a different tree:
  the skip and `fullhealth.skipped`, as above, and no result with `source: lead-suite`.

### V26-4008. Count a delivery's pieces without removed stories, and count a no-change settle as landed

Lane 3, tier 1, after V26-4231. Test-first. Files: `skills/orchestrate-work/scripts/narrator.py`,
`tests/test_narrator.py`, `tests/test_delivery_views_page.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 27.

**Test scenarios.**

- The V26-3993 shape (eight merged, one settled with no change, one added then removed): red today ("Eight of ten"),
  then "Nine pieces landed, one with no change needed", the digest's `pieces` 9 and `landed` 9.
- A story settled with no change through a `handoff.accepted` with `settled` true, and no planned row at `settled`:
  counted as landed, the same as the planned-row case.
- A removed story with no other entries: not counted.
- A plain delivery: every story golden byte-identical.

### V26-3601. List a beat's chosen checks and lead's notes in the Markdown view and the built-in page

Lane 3, tier 1, after V26-4008. Test-first. Files: `skills/orchestrate-work/scripts/render_state.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `tests/test_orchestration_render.py`,
`tests/test_journal_kinds.py`, `tests/delivery_views_page/`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 28. One helper, `folded_list(entry)`, in `render_state.py`, used by the Markdown view and named
the same in the built-in page's script, reading the same two fields `FOLDED_LISTS` reads.

**Test scenarios.**

- A `check.selected` naming three checks: three sub-items under its beat in the Markdown view and a three-item list on
  the built-in page; a `handoff.checked` with two notes: two each; an entry whose list holds a non-string: no list, as
  the line map does.
- The registry's two instructions say the views name each; their `test_journal_kinds.py` pins move with them.

### V26-3861. Pin the Now page's repaired base and lane fold, and count a missing holder as the lead's in both copies

Lane 3, tier 1, after V26-3601. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/delivery_views_page/`, `tests/test_delivery_views_page.py`, `tests/test_delivery_views_render.py`,
`tests/test_run_delivery_supervisor.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 29. Page fixtures for a break then a repair, and for five lanes, in the Now fixtures.

**Test scenarios.**

- Broken then repaired: Now names no stop; the mutant of `baseAwaitsRepair` that ignores `base.repaired` fails it.
- Five lanes: four marks, the last "2 more lanes"; the no-fold mutant fails it.
- An item with `who: null`, and one with `who: ""`: the same sentence from `render.needs_summary` and
  `run_delivery.needs_summary`.

### V26-3859. Drop the Now page's forge-checks fact, which nothing produces

Lane 3, tier 1, after V26-3861. Test-first. Files: `skills/delivery-views/scripts/render.py`,
`skills/delivery-views/assets/line-map.js`, `skills/delivery-views/SKILL.md`, `tests/test_delivery_views_render.py`,
`tests/test_delivery_views_hosted.py`, `tests/test_delivery_views_hosted_projection.py`, `tests/delivery_views_page/`,
`tests/test_delivery_views_page.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 30. `read_forge_block` and its callers go, with the `forge` argument `line_map_data` and `project`
pass only for it; the Now page's fact and stage go; fixtures that set `checks` drop it. The hosted snapshot schema
keeps whatever optional member held it, so a cut is never refused for it.

**Test scenarios.** A forge snapshot whose item carries `checks` (built by hand, as no producer writes it) renders
nothing about forge checks; no page text, `render.py` docstring or `SKILL.md` line names the fact (an absence pin on
"forge check"); the Now stages without it read as today.

### V26-3637. Pin the Now page's integration headline against a sibling's part, and the rejoin's finish post

Lane 3, tier 1, after V26-3859. Test-first. Files: `tests/delivery_views_page/`, `tests/test_delivery_views_page.py`.

**Design.** Decision 31. No change to `line-map.js`.

**Test scenarios.** In `tests/delivery_views_page/line-map-integration.test.mjs`.

- An integration step with every story landed and `across.partDone` of two sentences: the Now count says the rejoin
  stage's sentence, `#now .say-across` is empty; once the step lands and the delivery closes, the count says the first
  `partDone` sentence and the rest sit under it. The precedence mutant fails it.
- The rejoin's finish post's x is past the last `#line .mg-step` stop's; the fixed-x mutant fails it.

### V26-4033. Keep expanded and collapsed review findings inside the round card

Lane 3, tier 1, after V26-3637. Test-first. Files: `skills/delivery-views/assets/run-summary.css`,
`hosted/delivery-viewer/test/browser/run-summary-layout.spec.ts`, `tests/delivery_views_page/`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decision 32.

**Test scenarios.** A Playwright spec on the viewer's served page with a cut holding a round whose fixed finding has
inline code and long file references, expanded, beside a collapsed sibling: at 1683x1191 and at 390x844, the
finding, its divider, its resolution panel, and the sibling's severity and chevron each lie inside the round card's
box; the summary still expands with Enter and shows its focus ring. A jsdom row asserts the three rules are present.

### V26-4356. Hand the hosted publisher its credential on lead-sync --merge's automatic supervisor restarts

Lane 2, tier 1, after V26-3711. Added mid-delivery: Found in wave 2: every lead-sync --merge restart left the hosted page stale until a manual lead-run --resume; it is this epic's push-stops scope (a stopped publisher no one is told about).

### V26-4381. Refuse a configured hosted secret that holds whitespace, so the bounded cut can never keep part of one

Lane 2, tier 1, after V26-4030. Added mid-delivery: V26-4030's bounded cut keeps no part of a whitespace-free secret; review (outcome-correctness-r3-1, P2) found a spaced or multi-line secret such as a PEM key straddling the cut would publish its leading lines.

### V26-4384. Read an over-budget lead suite as passing at the close, so a gate close isn't held when every test passed

Lane 3, tier 1, after V26-4231. Added mid-delivery: Found in V26-4231's review (adversarial r2): at gate posture an over-budget all-passing lead suite holds the close with no run to repair.

### V26-4385. Carry a hosted publisher's refusal code and variable name through to the lead, and write a running watcher's refusal to hosted-watch.log

Lane 2, tier 1, after V26-4381 and V26-4204. Added mid-delivery: V26-4381's review (outcome-correctness-r1-1, P2) and its hand-off: the lead sees 'unavailable' and never learns which variable to fix.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-3710.** Fixed: `viewer.ts`'s `quiet` is `current`, or `retained` without a problem, so a retained page whose
  connection failed says "Saved completed delivery · connection unavailable" in its live line. Pinned by
  `keeps a completed delivery's saved and retained publication quiet in its closed line until its connection fails` in
  `hosted/delivery-viewer/test/viewer.test.ts`, since `d1cf0706`.
- **V26-4109.** Fixed: both shells in `hosted/delivery-viewer/scripts/build-assets.mjs` load the viewer script with
  `defer blocking="render"`, since `8e3e8386`.
- **V26-4108.** Pinned by `keeps a drawn hub's words for assistive technology when a later read fails` in
  `hosted/delivery-viewer/test/viewer.test.ts`, since `f14a8f33`: a hub holding its cut that goes unavailable keeps
  `hosted-announce`, which fails when `program-viewer.ts` stops reading `store.held()`.
- **V26-3631.** Pinned in `tests/test_siblings.py`: `test_a_read_too_old_to_take_is_stale_and_the_forge_snapshot_beside_it_still_applies`
  asserts a refused read never moves `lastAttemptAt` back, and
  `test_a_field_kept_from_an_earlier_read_clears_when_a_later_read_lacks_it` that a kept field clears.
- **V26-3633.** Pinned: `test_a_wait_on_a_sibling_not_fresh_says_since_when_its_outcome_began` in `tests/test_waits.py`
  holds the `readAt` fallback for a row with stories and no outcome or attempt ("Not read fresh since ...").

**Close as a duplicate of V26-3711: V26-3580.** Its finding no longer holds: the login Keychain on Olorin holds the
token under the documented service `v26.hosted-delivery-publishing` and account `agent-skills`, and the operator's
`~/.zshenv` exports it from there (checked by name on 2026-12-17, no value read). Its remaining step, `doctor`'s
words, is V26-3711's.

**File V26-4262** under V26-4249: "Push a program's changed attention to its coordinating session and the operator", with
this plan's Scope as its Summary, its Test Scenarios, Execution Posture `test-first`, Expected Sensors from Sensors,
Compounding Opportunity "None expected" and Dependencies "V26-4236 and V26-4233". Acceptance criteria:

1. A lead item overdue at the operator's level shows on the hub as the operator's, saying the lead hasn't acted since
   when; one overdue at the lead's level doesn't.
2. A member whose hosted page is out of date (its publisher stopped, its final pending, or a hosted copy unconfirmed
   for over an hour) shows a `page` mark, and a stale hosted copy's "Needs you" items are not listed; a paused member
   with an empty list never shows Needs you.
3. `program-wait --follow` wakes within one poll when a member's attention changes, and not again for the same item;
   `program-wake` prints unread wakes.
4. With `program.notify` set, a new or newly operator-level item sends one `program-digest/1` naming the member, what,
   since when and who it waits on.

**V26-4236.** Remove want 3 (moved to V26-4262) and the acceptance row "A program member's attention list changes: the
coordinating session is woken within one hub pass" (V26-4262's). Replace "Listeners report they're alive" with decision 6.
Acceptance criteria:

1. A lead-held stop, break, blocker, unaccepted merge or lane question standing past `attention.leadSeconds` is marked
   overdue and wakes a running wait once; past `attention.operatorSeconds` it is the operator's to see.
2. A lane quiet past `attention.laneQuietSeconds` is a Needs you item.
3. A pause (`candidate.stopped` with `requeued`) wakes no wait.
4. Every limit is set in `.agents/run-delivery.json`'s `attention` block; 0 turns a rule off.

**V26-4233.** Move want 4 and its two acceptance rows to V26-4262. Want 2's "and in doctor" is V26-4224's. Acceptance
criteria: the ticket's first three rows, and "an archive pending past its retry window is published by `hosted-retry
--pending` or its hub's pass".

**V26-4243.** Add: "A follow listener that ends itself logs a wake saying why", and "a bare `lead-wait` starts from the
last wait's restart". Its self-check is decision 11's `listenerDeaf` item.

**V26-4224.** Item 3 (auto-resume) moves to V26-4233, decided as built (decision 18). Acceptance criteria 1 and 2
stand, with "a wake" through the wait's attention (decision 7) and a watcher that died counted as stopped.

**V26-4204.** Add the comment's two criteria: a retried terminal publication says why each attempt failed
(`hosted-watch.log`), and two retries of one archive never run two watchers.

**V26-4189.** Add Acceptance Criteria: a listener started by a pid 1 that isn't an init keeps listening; one re-parented
to an init ends at its first check; the guide names the rule.

**V26-4030.** Remove "Show when the hosted view last successfully updated" (delivered: the live line's receipt times
and the 120 s stale state). Its other rows stand, with decision 24's representation.

**V26-3601.** Title: "List check.selected's checks and handoff.checked's notes in the Markdown view and the built-in
page". Acceptance criteria: decision 28.

**V26-3859.** Scope: the drop (decision 30). Acceptance criterion: no page text or doc names the forge-checks fact, and
a snapshot carrying `checks` renders nothing about them.

**V26-3637.** Rewrite c1 to c3 to decision 31: the old `done("Delivered.")` branch and `FINISH_X` are gone.

**V26-3711.** Add the doctor step from V26-3580 and Acceptance Criteria: following `docs/own-deliveries.md` exports the
token to an agent's shell, and `doctor` names where it is kept when the variable is unset.

**V26-4169, V26-4231, V26-4008, V26-3861, V26-4033, V26-4206, V26-4110.** No change.

## Shared resources

- **`needs_you` in `run_delivery.py`.** Lane 1 adds `items += attention_needs(c, doc)` after the listener items
  (V26-4243) and `return mark_overdue(items, ...)` as the last step (V26-4236). Lane 2 adds one line, `items +=
  hosted_needs(c)`, immediately before lane 1's `mark_overdue` line (V26-4224, which lands after V26-4236), with a
  region grant for that line. No other function is edited by two lanes.
- **The rest of `run_delivery.py`.** Lane 1: `lead_wait`, `Listener`, `parent_gone`, `last_restart`'s caller, a new
  `init_name` and `pid_one_starts`, `deaf_listener`, `attention_needs`, `attention_limits`, `mark_overdue`,
  `wake_words`, `is_wake`, `NEED_SCOPES` (its `listenerDeaf` and `laneQuiet` entries), `program_hosted`,
  `program_wait_command`, `program_wake_command`, `attention_tokens`, `notify_digest`, the parser entries for
  `program-wait` and `program-wake`, a new `Doctor.attention` with its one line in `Doctor.rows`. Lane 2: `hosted_info`, `hosted_line`,
  `hosted_retry`, `finalize_hosted`, `program_links` (its pending sweep), `hosted_needs`, `NEED_SCOPES` (its
  `hostedStopped` entry), `claim`, `Doctor.hosted`, the parser entries for `hosted-retry` and `claim`. Lane 3:
  `copy_latest`, `record_focused`, a new `suite_at`, `needs_summary`. `NEED_SCOPES` takes one entry from each of lanes 1
  and 2 at its own key; the second accepted keeps both.
- **`delivery_state.py`.** Lane 1 alone (`wait_for_lead`, `_add_wait_arguments`, `wait_arguments`, `quiet_lanes`).
- **`hosted.py`, `public_projection.py`.** Lane 2 alone. V26-4262's `folder_facts` calls `hosted.process_matches` as it
  stands and edits nothing in `hosted.py`.
- **`program_state.py`, `program.js`, the two program schemas, `render.program_lines`.** Lane 1 alone (V26-4262). Lane 3
  edits `render.py`'s `needs_summary` and `read_forge_block` and `line_map_data`'s forge argument only.
- **`wait-words.json`.** Lane 1 adds `listenerDeaf`, `laneQuiet` and the overdue phrase; lane 2 adds `hostedStopped`;
  each at its own keys in each template group. A conflict keeps both sides, and the second accepted re-runs
  `tests/test_waits.py` and `tests/test_needs_kinds_docs.py`, which hold the kind tables both lanes extend.
- **`config.md`.** Lane 1: "The supervisor" (the `attention` block) and the program hub's paragraph (`program-wait`,
  `program.notify`). Lane 2: "Optional hosted progress". Lane 3: "The delivery posture". **`skills/run-delivery/SKILL.md`.**
  Lane 1: the `lead-wait`, `lead-wake`, `program-wait` and `program-wake` rows; lane 2: the `hosted-retry` and `claim`
  rows. **`skills/delivery-views/SKILL.md`.** Lane 1: the hub section; lane 3: the Now section's forge-checks paragraph.
  The second lane accepted on a shared doc re-runs `tests/test_declared_mechanics_corpus.py` and
  `tests/test_orchestration_state.py`.
- **`tests/test_run_delivery_supervisor.py`.** Lane 1: a pass row for attention beside the existing Needs you pass
  rows; lane 2: the hosted Needs you row beside it, in a different method; lane 3: the latest-copy and close-out rows in
  the classes that hold them. No method or fixture helper is edited by two lanes.
- **`tests/test_run_delivery_hosted.py`.** Lane 2 alone: V26-4233's hub sweep row goes in `ProgramLinkTests`, beside
  the hub link republish rows. **`tests/test_run_delivery.py`.** Lane 1: the attention row in
  `RunDeliveryDoctorTests`; lane 2: the hosted rows there and the `claim` row; different methods.
- **`tests/delivery_views_page/`.** Lane 1: the hub page test; lane 3: the Now, integration, run-summary and built-in
  page tests. Different files, except `now-fixtures.mjs`, which only lane 3 edits.
- **`tests/test_delivery_views_hosted.py`, `tests/test_delivery_views_hosted_projection.py`.** Lane 2 adds rows (V26-4030,
  V26-4204, V26-4233); lane 3 removes the `checks` fixture values (V26-3859). Lane 3's edits are to the fixture
  constants (`CHECKS` and the `checks=` argument) alone.
- **Epic 5 (wave 3, beside this one).** It edits `gate`, `check`, `lead_suite`, `suite_run`, `scripts/run-tests.py`,
  the reader map and the selection proposal. This epic edits none of those functions; V26-4231 reads the suite log's
  `commit`, `result` and `log` fields as written today. Both epics add to `tests/test_run_delivery.py` and
  `tests/test_run_delivery_supervisor.py` in different classes; whichever integrates second takes the other's merge at
  `lead-integrate merged` and re-runs both epics' named modules at the merged head.
- **Epic 2's functions.** `wait_for_lead`'s event filter (decision 8) reads epic 2's `requeued` field; `wake_words`
  keeps epic 2's "behind ..." lines and epic 4's assignment line and adds attention lines after them.
- **Epic 6's functions.** `Supervisor.one_pass`'s `derive`, `parked_by` and `park_step` are not edited; attention is
  computed inside `needs_you`, which `derive` calls.
- **Epic 7 (wave 4).** It builds on `program_state.py` and `program.js` as V26-4262 leaves them.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`. A conflict in the lock alone is resolved by taking either side and running the writer.
- **`.agents/run-delivery.json`, `.agents/delivery-posture.json`.** Not changed (approval handoff 4).
- **The machine.** Lane and lens runs claim slots through `gate` and `check`. Hosted rows use the fixture viewers their
  modules already start, on port 0; no test reads the real hosted origin or the real Keychain. The load runs for
  V26-4110 and V26-4169 are taken while another delivery's suite already occupies the machine, never by starting a
  second full suite only for them.
- **Sensors that compare to the base.** `tests/test_needs_kinds_docs.py`, `tests/test_journal_kinds.py`,
  `tests/test_declared_mechanics_corpus.py` and `tests/test_own_deliveries.py` read docs and registries as merged; each
  is run again at the base after another lane's story that edits them merges.

## Record shape and release

This epic changes record shapes, so its wave goes out as a candidate first (decision 1).

- **"Needs you" (`delivery-needs-you/1`):** items gain optional `overdue` (`{level, seconds, limit}`); new kinds
  `listenerDeaf`, `laneQuiet`, `hostedStopped`.
- **The wait's result:** `woke` gains `attention`; the result gains `attention`; `restart` and the parser gain
  `--seen-attention`. A wake in the wake log may carry `code: listener_ended`.
- **The lead's lease (`lead-wait.json`):** `parent` gains optional `starter`.
- **`hosted-delivery-status/1`:** optional `since`. `hosted_info` reports `stopped` with code `owner_gone`, which
  joins the safe codes.
- **Files beside a record:** `hosted-watch.log`.
- **The full-health log:** a result entry may carry `source: "lead-suite"`, `commit` and `log`.
- **The hub (`program.json`, `program-hub/1` cut):** a line's marks gain the kind `page`; `program-wakes.jsonl` and
  `program-wakes.read` in the hub's folder; the notifier's input `program-digest/1`.
- **Configuration keys:** `attention.leadSeconds`, `attention.operatorSeconds`, `attention.laneQuietSeconds`,
  `attention.deafSeconds` and `program.notify` in `.agents/run-delivery.json`.
- **Commands:** `program-wait`, `program-wake`, `hosted-retry --pending`; `claim` runs with no delivery.
- **Journal kinds:** none added; `handoff.checked`'s and `check.selected`'s `instruction` text changes.

Every addition is optional or a new enum value, so a record, configuration or cut written before it stays valid: a
minor version. A hub cut carrying a `page` mark is refused by a viewer deployed before it
(`integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md`), so the candidate's hosted
service bundle is deployed before the candidate is applied here, and the release's notes say so for adopters.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4206:** `test_collab_colead_runtime.py`, `test_lead_wait.py`.
- **V26-4189:** `test_lead_wait.py`, `test_orchestration_state.py` (the guide is edited).
- **V26-4243:** `test_lead_wait.py`, `test_waits.py`, `test_needs_kinds_docs.py`, `test_run_delivery_supervisor.py`,
  `test_orchestration_state.py`, `test_declared_mechanics_corpus.py`.
- **V26-4236:** `test_lead_wait.py`, `test_waits.py`, `test_needs_kinds_docs.py`, `test_run_delivery_supervisor.py`,
  `test_run_delivery.py` (doctor), `test_orchestration_state.py`, `test_declared_mechanics_corpus.py`.
- **V26-4262:** `test_program_state.py`, `test_program_view.py`, `test_program_hub_docs.py`, `test_delivery_views_page.py`,
  `test_delivery_views_hosted_projection.py` (the hub cut's schema).
- **V26-4030:** `test_delivery_views_hosted_projection.py`, `test_delivery_views_hosted.py`.
- **V26-4204:** `test_run_delivery_hosted.py`, `test_delivery_views_hosted.py`, `test_run_delivery.py`.
- **V26-4233:** `test_run_delivery_hosted.py`, `test_delivery_views_hosted.py`.
- **V26-3711:** `test_own_deliveries.py`, `test_run_delivery.py`.
- **V26-4110:** in `hosted/delivery-viewer`, `npx playwright test test/browser/hosted-viewer.spec.ts --project mobile`
  (Node 24, per `.nvmrc`), as decision 33's evidence says.
- **V26-4224:** `test_run_delivery_hosted.py`, `test_run_delivery_supervisor.py`, `test_waits.py`,
  `test_needs_kinds_docs.py`, `test_lead_wait.py`, `test_run_delivery.py`.
- **V26-4169:** `test_run_delivery_supervisor.py`, with the named test's ten runs under load.
- **V26-4231:** `test_run_delivery_supervisor.py`, `test_delivery_posture_vectors.py`.
- **V26-4008:** `test_narrator.py`, `test_delivery_views_page.py`, `test_orchestration_render.py`.
- **V26-3601:** `test_orchestration_render.py`, `test_journal_kinds.py`, `test_delivery_views_page.py`.
- **V26-3861:** `test_delivery_views_page.py`, `test_delivery_views_render.py`, `test_run_delivery_supervisor.py`.
- **V26-3859:** `test_delivery_views_render.py`, `test_delivery_views_hosted.py`,
  `test_delivery_views_hosted_projection.py`, `test_delivery_views_page.py`.
- **V26-3637:** `test_delivery_views_page.py`.
- **V26-4033:** `test_delivery_views_page.py`; in `hosted/delivery-viewer`, `npx playwright test
  test/browser/run-summary-layout.spec.ts`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`; a story that edits the guide or a skill page adds
  `test_orchestration_state.py` and `test_declared_mechanics_corpus.py`; each story greps `tests/` for every symbol it
  changes and adds the modules that name it.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11; `scripts/cut-release.py` exiting 0 after clearing bytecode under
  `skills/`; the hosted viewer's `npm test` and `npm run test:browser`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- `mark_overdue`, `quiet_lanes`, `deaf_listener`, `init_name`, `attention_tokens`, `page_mark`, `bounded`, `suite_at`
  and the narrator's counts are pure and tested in-process, on fixed clocks.
- Listener and wait cases use `FakeWait`, `Inner` and the record fixtures `tests/test_lead_wait.py` already has; no
  real wait process is started for a new case except where a class already does.
- Supervisor rows are one `lead-run --once` each on fixtures their classes already build, and join existing classes;
  none is marked `run_serially` and none takes a fixed port.
- Hosted rows reuse the fixture viewer and publisher their modules start; the lease lapse and the 429s are the
  fixture's answers, never a real wait.
- `program-wait` cases run one or two polls with a small `--poll` over the `Repository` fixture.
- Page cases run in the one Node run the page lane already makes. The two Playwright specs are outside the Python
  suite.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
2. The tracker edits above, V26-4262's filing among them, are made before `lead-setup`, and the delivery base is asked at
   setup.
3. The wave's candidate, carrying this epic and epic 5, is cut, its hosted service bundle deployed, applied here, and
   promoted on the same commit (program decision 4).
4. After the release is applied, setting `attention` limits, `program.notify`, or rewording
   `.agents/delivery-posture.json`'s reason in this repository is a follow-up, filed at close if the lead judges it
   worth doing.

## Risks

- **Overdue can be noise.** A lead deliberately leaving a stop while it investigates sees it marked overdue and the
  operator sees it after an hour. The mark changes nothing it holds, the limits are configurable and 0 turns each off,
  and the operator learning of an hour-old stop is what V26-4236 asks.
- **A wait that starts behind wakes with old events.** Decision 9 replays what the lead may have handled since its last
  wait. A wake is information, and missing a stop is the failure this epic removes.
- **The pid 1 rule is a list of names.** A container whose init isn't named reads as a starter, so a listener
  re-parented to it keeps running after its starter went away; it still ends when its record closes, and its wake log
  and lease show it. The guide names the list.
- **Auto-resume relies on the seat check.** A delivery passed on while the old seat's watcher still runs could resume
  the lease once before `park` stops it; the hand-over stops that watcher before carrying the identity, and the adopt
  check refuses any other owner.
- **A deployed viewer that predates the `page` mark refuses hub cuts.** The candidate's bundle is deployed first
  (approval handoff 3); a hub that still fails shows in `doctor` through `hub_troubles`.
- **Cutting text changes what a reader sees.** Only strings over the schema's limit are cut, each says how long it was,
  and the record and local view keep it whole.
- **The forge-checks fact goes.** A reader who wanted a request's CI state reads it on the forge's own page; the merge
  queue's checks, which hold merges here, are still on the Now page.
- **Lane 1 is long and design-heavy.** Five stories share the wait and the attention list. Lane 3 is short; the lead
  may move V26-4262 to lane 3 once V26-4236 has merged, since `program_state.py` and the program commands are then edited
  by no other open story, with lane 3's files gaining V26-4262's.
- **This epic's own delivery runs on the installed generation.** Until the wave's release is applied, the lead's own
  `lead-wait` has today's rules; the lead starts each wait from `lead-wake`'s printed command, as V26-4243 found works.
