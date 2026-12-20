---
title: Absorb forge and tracker limits, and never drop a refused write - Plan
type: feat
date: 2026-12-17
topic: forge-tracker
reviewSlug: workflow-hardening-forge-tracker
execution: code
status: approved
approved: 2026-12-17
---

# Absorb forge and tracker limits, and never drop a refused write - Plan

## Goal

Every delivery on one machine shares the forge's limits instead of spending them as if alone, and nothing the tracker or
the forge refuses is lost without the lead being told:

- every forge call run-delivery makes on a machine goes through one rate budget per forge account, which backs every
  process off on one rate-limit answer and lets a merge go ahead of a snapshot;
- deliveries on one repository share one forge listing within a short time, and a delivery that waits only on people
  reads the forge and the tracker at a slow cadence until something happens in it;
- a merge the forge accepted but hasn't finished is confirmed before it is reported, and a timed-out `ready` or
  `retarget` is tried again;
- a follow-up the tracker refuses to create is held, named in "Needs you" with the field the tracker asked for, and
  filed once the configuration supplies it; doctor finds the missing field before the first refusal;
- a story `lead-init` assigns gets its tracker start move, and a running delivery that missed it gets it once;
- a required PR reviewer may post under any of several accounts;
- a Linear epic holding a duplicate child still sets up;
- `lead-sync --to-integration` records the branches it makes, so `lead-retire` removes them.

This is epic 6 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4252.
Its stories are V26-4228, V26-4259, V26-4260, V26-4261 (three stories split from V26-4228, filed before setup: see Tracker changes
before setup), V26-4242, V26-4235, V26-4217, V26-3702 and V26-4190, with the pins V26-4188, V26-4187, V26-4135 and
V26-3704 riding with the code they pin. V26-4186 and V26-4134 are already overtaken and close as obsolete.

## How it works today

Read from main at `aa879842` (the program plan and wave 1's plans on `35edbcf3`). Wave 1 (epics 1 and 2) lands before
this epic is set up; where it changes what this epic reads, that is said in place, and the lanes re-read those
functions at the wave-2 base before they start. Functions are named by file; line numbers are left out because they
move.

**The forge adapters (V26-4228, V26-4261).**

- `skills/run-delivery/adapters/forge_github.py` runs every call through `gh` (`gh()` with `--repo`, `gh_api()` for
  `gh api`). A failure goes through `gh_failed`, which exits 75 (`TRANSIENT`) when gh's stderr matches `TRANSIENT_SAID`
  (an HTTP 5xx or 429, a timeout, a connection error) and 1 otherwise. Nothing reads a rate-limit header, waits on one,
  or tells another process about it.
- `skills/run-delivery/adapters/forge_bitbucket.py` calls the REST API through `call()` with `urllib`, exiting 75 on a
  5xx, a 429, a timeout or a connection error. `Retry-After` is not read.
- Both adapters' `merge` print `{"url", "state": "merged"}` as soon as the forge's merge call returns without error.
  Bitbucket's `POST /pullrequests/{id}/merge` answers 202 with a `Location` naming a merge task when the merge runs in
  the background; `urlopen` reads 202 as success, so the adapter reports a merge that hasn't happened. GitHub's
  `gh pr merge` is read the same way. Neither reads the pull request afterwards. A second `merge` of a pull request
  that has since merged refuses: `--source` finds no open pull request, and `--url` gets the forge's refusal.
- `retarget` reads the pull request first and is idempotent; `ready` is idempotent on the forge's side.
- The adapters are called by `run_delivery.py`'s `forge()` (through `call_adapter`, which raises `Transient` on exit 75
  and `Stop` on any other failure), by a binding's merge-queue steps that name an adapter, and by
  `pr-review-current`, the `reviewGate` the queue runs. This repository's own binding calls `gh` directly for `ready`
  and `merge`, not an adapter.

**Review waits (V26-4228, V26-4261).**

- `retried` in `run_delivery.py` retries a `Transient` inside a wait, from 5 seconds doubling to 60
  (`BACKOFF_FIRST`, `BACKOFF_MOST`), until the wait's deadline. `pr_review` (`pr-review --wait`) and `review_gate`
  (`pr-review-current --wait`) call `forge("find", ...)` once before the loop, not through `retried`, so a 429 on the
  `find` refuses the wait at once. `RetryTests.test_the_review_gate_retries_get_and_reviews_but_not_find` in
  `tests/test_run_delivery_pr_review.py` pins that, and `test_without_a_wait_and_at_hand_off_a_transient_failure_refuses_at_once`
  pins that a read without `--wait` refuses at once.
- Epic 2 (wave 1) makes `pr-review-current` exit 4 when its wait ends before the review arrives and 75 when its last
  forge call failed transiently, and its new `forge_step` in `merge_queue.py` retries a queue forge step that exits 75
  within the binding's `forgeRetrySeconds`, then puts the candidate back as `forge_unavailable`. A `merge` that exits
  75 is first checked against the base: when the base holds the synced tree, the candidate is merged. A commit landing
  beside the merge is `beside`, not a break. The shared rate budget is left to this epic (its decision 24).

**Forge snapshots (V26-4228, V26-4259, V26-4260).**

- The binding's `state.forgeSnapshot` runs `skills/delivery-views/scripts/snapshot.py --kind github|bitbucket`. Its
  `Client.request` retries a 429 or 5xx at most `MAX_RETRIES` (2) times, sleeping `Retry-After` (`_retry_after`)
  within the run's deadline, then fails. It sees GitHub's `x-ratelimit-*` headers on every answer and reads none.
- `github_snapshot` lists `repos/{owner}/{repo}/pulls?state=all&sort=created&direction=desc&per_page=100`, page by page,
  until a pull request older than the record's since time; the URL is the same for every delivery on the repository.
  `bitbucket_snapshot` lists `pullrequests?q=created_on >= <since>`, so its URL carries each delivery's own since time.
- `merge_queue.serve` reads the declared snapshots between turns every `state.refreshSeconds` (`refresh_interval` in
  `delivery_state.py`, default `REFRESH_SECONDS` 180, ceiling 86400, 0 turns it off) through `_refresh`, which calls
  `delivery_state.refresh_sources`. It reads whether or not anything is queued or anyone is working. This repository
  sets `refreshSeconds` 180, with a GitHub forge snapshot and a Linear tracker snapshot.
- Nothing is shared between deliveries: each delivery's serve runs its own snapshot, and three deliveries on one
  repository make three listings per interval.

**Machine-wide state (V26-4228).** `skills/orchestrate-work/scripts/machine.py` keeps one machine directory for every
repository on the machine (`machine_directory`: `AGENT_SKILLS_MACHINE_DIR`, else `XDG_STATE_HOME`, else
`~/.local/state/agent-skills/machine`), with its own lock and claim files. `tests/__init__.py` points
`AGENT_SKILLS_MACHINE_DIR` at a temporary folder for every test process. Epic 1 (wave 1) also removes the forge and
tracker credential variables (`GITHUB_TOKEN`, `GH_TOKEN`, `LINEAR_API_KEY`, and the rest `.agents/delivery-views.json`
lists) from every test process, so a test that needs a token sets a fixture value.

**Doctor (V26-4228, V26-4242).** `Doctor.rows` in `run_delivery.py` lists each row with its method; `Doctor.forge`
probes `forge("find", ...)`, and `Doctor.tracker_token` and `Doctor.tracker_scope` check the tracker snapshot. No row
reads the forge's budget or the tracker's create metadata.

**A refused tracker create (V26-4242).**

- `Publisher.followup` in `skills/run-delivery/scripts/tracker_publisher.py` files a follow-up through the adapter's
  `create`, after `labelled` finds none carrying its marker. `tracker_jira.py`'s `create` sends `project`, `summary`,
  `issuetype`, `labels`, `description` and `parent`, and nothing else. A project that requires another field (the
  delivery that filed this saw `POST issue: HTTP 400: Components: Components is required.`) refuses it; the adapter
  exits 3 with `{"error", "httpStatus": 400}`, the message holding Jira's `errors` values but not their field ids.
- `Publisher.classify` reads a 4xx other than 401, 409, 423 and 429 (and a 403 the site doesn't refuse as a whole) as
  `Permanent`. `Publisher.run` writes `failed` with `final: True`, so `covered` counts the entry as done: its comment is
  never posted, its follow-up never filed, and `tracker-retry`, which posts only what the ledger doesn't cover, never
  tries it again.
- `tracker_publisher.needs_you` lists the `failed` line as "Tracker update for journal entry N was refused: ...", which
  `tracker_item` makes a `trackerLedger` item that holds nothing, and `write_friction_stub` copies into "Shown, never
  holding". No item names a field or says what would file it.
- `settings` reads `tracker.followupType` but no field values for a create. The `tracker-adapter/1` contract
  (`skills/run-delivery/references/config.md`) has no operation that reads what a create requires.

**The start move at `lead-init` (V26-4235).**

- `lead_init` seeds each lane's row through `seeded_lanes`: a lane with a planned story is `assigned` with focus
  `assigned <KEY>`. It journals `record.started` and one `story.approved` per story, and no `lane.assigned`. Only
  `lead_assign` journals `lane.assigned`.
- The tracker publisher makes the start move and posts "Started" on `lane.assigned` (`Publisher.moves`), once
  `start_decision` finds a lane start recorded (`lane-starts` flow log, `record_lane_start`) at or after the assignment.
  So a story seeded at `lead-init` is never moved to started: its ticket shows the refine moves and then whatever the
  lane's review move makes. `lane_start` records the start against `last_assignment`, which is None for such a story.
- No command replays a missed move, and moving a ticket by hand is forbidden to the lead.

**Several PR reviewer identities (V26-4217).**

- `pr_review_config` in `run_delivery.py` refuses a reviewer whose `account` or `author` is not a non-empty string.
  `reviewer_matches` compares one `account` (else one `author`) with each comment. `missing_members` asks for `account`
  on each comment when a reviewer has one. `pr_review_gates.approval_gate` matches approvals against one account.
  `Doctor.review_pr` warns when two unsigned reviewers share an `account` or `author`.
- A reviewer bot that posts under either of two accounts is either one required identity, silent whenever the other
  posted, or every identity optional, which passes the gate with no review at all. The merge queue's gate is
  `pr-review-current`, which reads only the configuration.

**A duplicate child (V26-3702).** `snapshot.py`'s `LINEAR_STATES` maps `triage`, `backlog`, `unstarted`, `started`,
`completed` and `canceled`. A child (or the parent, in `_linear_parent`) whose state type is `duplicate` is refused
("has a state type the snapshot does not know"), so the whole snapshot fails and `lead-setup` drafts no story's
criteria. The Linear adapter's `states` already offers no move from a state type it doesn't rank, so a duplicate
ticket is never moved.

**The integration branch `lead-sync` makes (V26-4190).** `switch_base` (`lead-sync --to-integration`) creates the local
branch in its `creating` phase and pushes it in `publishing`, and writes no resource-ledger line for either. Every other
command that makes a branch or checkout records it (`made_here` in `lane_start`, the lane's `push`, `ship`,
`lead-made`; `record_resource` in `lead-setup --integration`). `skills/run-delivery/SKILL.md`'s `lead-retire` row lists
the recording commands without `lead-sync`. `BaseSwitchTests` and `ResourceLedgerTests` are in `tests/test_run_delivery.py`.

**The pins.**

- **V26-4188.** `started_before_ledger` returns False for a story with any ledger line before it compares times.
  `test_lead_made_records_a_hand_made_branch_and_checkout_for_lead_retire_and_refuses_what_isnt_the_deliverys`
  (`RunDeliveryLeadWorktreeTests`) covers a story assigned before the ledger with no line (FX-3, cleaned by pattern) and
  an unassigned story with no line (FX-2, kept). No row covers a story assigned before the ledger's first line that has
  a line of its own. Open.
- **V26-4187.** `clean_story` appends "kept the lane's review and in-app evidence" to `done` only in the branch that
  removes a listed checkout, so an unlisted checkout journals no `cleanup.done`. No test runs `lead-cleanup` twice over an
  unlisted checkout holding review evidence. Open.
- **V26-4186.** `SupervisorTrackerTests.test_the_close_doesnt_wait_for_the_publisher_to_post_delivery_closed` in
  `tests/test_run_delivery_supervisor.py` asserts `found journal entry {closing['id']}'s comment on FX-1 already: not
  posted again` from `tracker-retry`, since `e4df7027`. Overtaken.
- **V26-4135.** The supervisor's stop prints "drew the views and copied the record one last time" only when `closed and
  not failed`. `test_a_stopping_supervisor_runs_each_final_step_and_copies_latest_whatever_fails_or_races` runs failing
  final steps through `lead-run --once`, which never closes, so the closing case is not pinned. Open.
- **V26-4134.** `.agents/orchestration.json` has no `flakes` key: `e02d5066` removed the V26-4129 declaration when it
  restored main's binding. Overtaken.
- **V26-3704.** `lead_add_lane` calls `require_lead_checkout`, then refuses with "initialize the delivery record before
  adding a lane" when there is no `state.json`. `tests/test_lead_add_lane.py` has no row for either. Open.

Notes in `docs/solutions/` that bear on this work:
`architecture-patterns/mirrors-never-hold-a-close-2026-12-10.md` (the tracker is a mirror: a held create holds no close,
decision 13), `best-practices/fake-trackers-list-moves-as-the-tracker-does-2026-11-03.md` (FakeJira's create metadata
follows Jira's answers), `design-patterns/emit-a-new-snapshot-field-only-when-asked-2026-12-09.md` (V26-3702 maps a value
into the existing set and adds no field) and `best-practices/qualifier-sensors-read-the-real-machine-ledger-2026-11-25.md`
(the forge budget lives beside the machine ledger, and tests point it at their own folder).

## Scope

**V26-4228: one forge rate budget per account per machine.** A new module, `forge_budget.py`, keeps a file-locked
budget per forge account in the machine directory. Both forge adapters and `snapshot.py`'s forge kinds ask it before
each call and tell it what the forge said. One rate-limit answer backs off every process using the account; calls are
admitted by class, merge first. Doctor and `forge_budget.py status` show the account's recent calls, its limit and any
backoff. `pr-review --wait` reaches the forge through the adapters, so it shares the budget.

**V26-4259: one forge listing per repository.** `snapshot.py`'s forge kinds keep their page answers in a short-lived cache
beside the budget, per account and address, so deliveries on one repository share a listing within its time to live.

**V26-4260: a delivery waiting only on people reads slowly.** The supervisor marks a delivery parked when nothing can move
without a person; serve then reads the forge and tracker snapshots every `parkedRefreshSeconds` until a local event.

**V26-4261: writes are confirmed and retried safely.** Both adapters' `merge` confirm the merge by reading the pull request,
following a forge's accepted-but-pending merge to its end, and answer merged for a pull request already merged at the
head. `ready` and `retarget` from run-delivery are retried on a transient failure, and a wait's `find` is retried
within the wait.

**V26-4242: a refused create is held, named and filed later.** A create the tracker refuses is held, not failed; "Needs
you" names the field and what files it. The configuration supplies values for required fields per issue type, and
doctor reads the tracker's create metadata to name any it lacks.

**V26-4235: the start move for a story assigned at `lead-init`.** `lead-init` journals `lane.assigned` for each story
it seeds on a lane; the supervisor journals one, marked backfilled, for a running story that has none.

**V26-4217: a required reviewer under several identities.** `account` and `author` take a list.

**V26-3702: a duplicate child doesn't stop setup.** Linear's `duplicate` state type reads as canceled.

**V26-4190: the base switch records its branches** in the resource ledger.

**Pins:** V26-4188, V26-4187, V26-4135 and V26-3704, each a row in a test that already builds its fixture.

## Decisions recorded here

The operator's rulings, from the program plan:

1. **Candidate first** (program decision 4). This epic changes record shapes (Record shape and release), so its wave
   goes out as a candidate.
2. **The base is asked at setup** (program decision 1).
3. **Pins are re-read at the base** (program decision 3). V26-4186 and V26-4134 close as obsolete; the other four ride
   with their code.

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

4. **V26-4228 is four stories.** Its five wants share no function between the budget, the cache, parking and the merge
   confirmation, and each is a design of its own (program risk "Design-heavy stories"). V26-4228 keeps wants 1 and 4
   (the budget, and review waits through it). V26-4259 takes want 3 (one snapshot per repository), V26-4260 want 2 (parking),
   V26-4261 want 5 (writes). Each was filed under the epic before setup.
5. **Where the budget lives and what it is keyed by.** `skills/orchestrate-work/scripts/forge_budget.py`, beside
   `machine.py`, which every profile carrying run-delivery or delivery-views also carries. Its files live in the
   machine directory (`machine.machine_directory`, read from the process environment), under `forge/`, one file per
   account: `forge/<key>.json` and its lock. The key is the forge's web host (`github.com`, `bitbucket.org`, or the
   host a snapshot's `--host` names) and the SHA-256 of the credential the call uses, cut to 24 hex characters: the
   token `gh` itself uses, following gh's own precedence (`GH_TOKEN`, else `GITHUB_TOKEN`), the variable
   `FLOW_FORGE_TOKEN_ENV` names for Bitbucket, the `--token-env` variable for `snapshot.py`. A `gh` call with neither
   variable set uses gh's own sign-in and is keyed `<host>:gh-login`. A snapshot whose `--token-env` names another
   variable holding a token for the same account is keyed by that token's digest, so when it differs from the token
   `gh` uses, one account has two budgets and two backoffs. This repository exports `GITHUB_TOKEN` from `gh auth token`
   (`docs/own-deliveries.md`) and its snapshot reads that variable, so here the keys coincide. No token, nor any part of
   one beyond that digest, is written. Files are created mode 0600 in a folder of mode 0700.
6. **What the budget knows.** Its document, `forge-budget/1`, holds `host`, `account` (the digest's first 8
   characters, for display), `limit`, `windowSeconds`, `remaining` and `resetAt` as the forge last published them,
   `set` (an operator's own `{calls, windowSeconds}`, from `forge_budget.py budget`), `backoffUntil` and `backoffReason`,
   `calls` (each admitted call's class, its admission time and, once `report` records the forge's answer, its report
   time, for the last hour) and `waiting` (each waiting caller's ticket: pid, class, since, seen).
   - A call counts in a window from its admission to its report alike: it is in the window while unreported, and it
     leaves the window `windowSeconds` after its report, not after its admission. So a call admitted once another has
     left the window reaches the forge after that call's answer came back, and the forge, counting by arrival, never
     sees more in a window than the budget admitted. A call never reported (its caller died) leaves the window
     `windowSeconds` after its admission plus the caller's wait bound.
   - A call is admitted only when no backoff stands, and the class's reserve is left: of what the forge last said
     remains before its reset, less the calls admitted since that answer; and of an operator's set budget, less the
     calls in its window. Where neither is known, every call is admitted and only a backoff waits.
   - A 429, or a 403 the forge marks as a rate limit (GitHub's `x-ratelimit-remaining: 0`, or, through `gh`, stderr
     saying "API rate limit exceeded" or "secondary rate limit"), sets `backoffUntil` to its `Retry-After` or
     `x-ratelimit-reset`, else to 60 seconds after the answer, doubling for each further rate-limit answer inside a
     backoff to at most 900. Every process keyed to the account waits for it, not only the caller. An ordinary 403
     (for example "Resource not accessible") is a refusal, not a rate limit, and sets no backoff.
   - An adapter that can report only "rate-limited, retry after T" (the GitHub adapter, through `gh`'s stderr) reports
     that; one that sees headers (`snapshot.py`, the Bitbucket adapter) reports what they say. The GitHub adapter reads
     gh's stderr as a rate-limit answer whenever it matches `HTTP 429` or the phrases "API rate limit exceeded" or
     "secondary rate limit", in a REST answer (`HTTP 403: API rate limit exceeded`) or a GraphQL one (`GraphQL: API
     rate limit exceeded`): it reports a backoff with no `Retry-After` and exits 75.
7. **Classes, reserves and order.** Three classes, highest first: `merge` (the adapters' `merge`, `ready`, `retarget`,
   `candidate`, `open` and `get`), `review` (`reviews` and `find`) and `snapshot` (`snapshot.py`). The reserve is a
   share of the known limit: `merge` 0, `review` 10%, `snapshot` 25%; so under pressure a snapshot waits first, a
   review wait next, and a merge only on an empty budget or a backoff. Waiting callers are admitted highest class
   first, then by arrival. An adapter takes its class from its subcommand unless `FLOW_FORGE_PRIORITY` names one;
   `pr-review-current` (the queue's gate) sets it to `merge` for its own calls. A ticket not seen for 10 seconds (its
   waiter died) is dropped by the next reader.
8. **How long a caller waits, and what it says.** An adapter waits for admission at most `FLOW_FORGE_WAIT_SECONDS`
   (default 60), then exits 75 naming the account's host and display digest and when the budget opens. `snapshot.py`
   waits within its run's deadline, then fails with the same words. So a held call is epic 2's no-verdict: the queue's
   `forge_step` retries it within `forgeRetrySeconds`, a review wait's `retried` until its deadline, and a refused
   snapshot leaves the forge source stale, as a failed snapshot does today.
9. **What is shown.** Doctor gains a `forge-budget` row: the account's calls in the last hour and by class, the limit
   and when it resets as the forge last said, an operator's set budget, and any active backoff, which makes the row
   `warn`. `forge_budget.py status` prints the same for every account on the machine; `forge_budget.py budget --host H
   --token-env NAME --calls N --window-seconds S` sets an operator's budget and `--clear` removes it. The live view
   shows a held snapshot through the forge source's stale reason, which already reaches the record's `meta.sources`;
   no new "Needs you" kind is added for the budget.
10. **One listing per repository (V26-4259).** `snapshot.py`'s `Client.get`, for the `github` and `bitbucket` kinds only,
    keeps each successful answer (status 200, its body and the `link` header) in `forge/cache/<digest of key and
    address>.json`, mode 0600, for `--cache-seconds` (default 60, at most 600, 0 turns it off). A read within that age
    is served from the file without a call; an older file is replaced by the call and removed by any reader that finds
    it more than ten times its age. GitHub's listing address is the same for every delivery, so it shares. Bitbucket's
    query carries the since time, so `bitbucket_snapshot` floors it to the start of its UTC day for the query and still
    filters by the exact time, as it does today; deliveries begun on the same day share. A delivery that needs a fresher
    read passes `--cache-seconds 0`, and its call goes through the budget.
11. **Parked (V26-4260).** The supervisor's pass decides inside its `needs` step: `derive` computes `needs_you`, then
    `parked_by(doc, needs)`, writes or removes `parked.json` through `park_step`, and appends the `parked` item from that
    same decision before `write_needs`. So the pass that parks a delivery shows it parked, and the pass that unparks it
    shows it unparked, before `render` draws the views. A delivery is parked when every one of these holds:
    - no queue row is `queued`, `checking`, `syncing` or `merging`, and no hand-off waits for the lead's acceptance;
    - no lane row is `assigned` or `working`;
    - at least one "Needs you" item holds the close, and every holding item's `who` is `operator`.

    Parked, the pass writes `parked.json` beside the record (`{schemaVersion: "parked/1", since, through: the last
    journal id, why: the holding items' texts}`); not parked, it removes it. `serve` reads it before each refresh
    (`delivery_state.parked_interval`): while it stands and the journal holds no entry after `through` other than
    `snapshot.stale` and `snapshot.retaken`, the refresh interval is the binding's new `state.parkedRefreshSeconds`
    (default 1800, from 0, which turns parking off, to 86400); any other new entry unparks at once, and serve refreshes
    on that loop. "Needs you" gains a `parked` item, holding nothing, appended by `derive` (above), saying the forge and
    tracker are read every N seconds until something happens. Epic 7's named waits are operator items, so they park a delivery too.
12. **Writes (V26-4261).**
    - Both adapters' `merge` read the pull request after the forge's answer and print merged only once it reads merged.
      Bitbucket's 202 is followed through the merge task its `Location` names, and both re-read the pull request every
      5 seconds for at most `FLOW_FORGE_MERGE_WAIT_SECONDS` (default 120). Still open at the bound: exit 75, saying the
      forge accepted the merge and hasn't finished it. Declined or closed: exit 1.
    - A `merge` whose pull request is already merged with its head at `--head` prints merged without merging again,
      for `--url` and for `--source` (which then looks among the branch's merged pull requests). So epic 2's retry of a
      `merge` that exited 75 finds the merge done rather than refusing it. `merge --url` with no `--head` prints merged
      only when the pull request reads merged, and does not check its head.
    - `run_delivery.py` retries a transient `ready` (lead-accept) or `retarget` (`lead-sync --to-integration`) with
      `retried`'s backoff for at most 120 seconds. The `find` before a `pr-review --wait` or `pr-review-current --wait`
      is retried until the wait's deadline. Nothing else changes: a read without `--wait` still refuses at once, and
      `open` and `merge` are never retried by run-delivery.
    - The queue's side is epic 2's (`forge_step`, the merged-tree check, `beside`): this epic edits no function of
      `merge_queue.py` for it.
13. **A refused create is held (V26-4242).**
    - Any create the tracker refuses with a 4xx the publisher counts as permanent is held, never `failed`. It is the one
      write whose loss loses work: a comment or a move lost is only a mirror's, and those stay as they are.
    - A held create writes a ledger line with the new outcome `held`, not final, carrying `error`, `fields` (the field
      ids and names the tracker named, when it named any) and `settings` (a digest of every tracker setting the create
      sends: `tracker.project`, the epic it files under, the follow-up type and its `createFields`). The whole entry waits: its comment, which names the follow-up's key, is not posted before it.
    - The live publisher skips an entry whose latest line is `held` while the digest is unchanged, and files it on the
      first run after it changes. `tracker-retry --archive` always tries a held create again. A later entry is never
      stopped by a held one.
    - The held entry is not covered, so `waiting` lists it, `tracker_left` names its follow-up among `unfiled` at the
      close, and the close lists it without waiting for it, as the mirror rule says.
    - "Needs you" gains a `trackerHeld` item, holding nothing: "the follow-up <story>-<finding> (journal entry N) wasn't
      filed: <tracker> requires <field>; set `tracker.createFields.<type>.<field id>` in `.agents/run-delivery.json`,
      and the next pass files it", and after the close, "run `tracker-retry --archive PATH`". A held create whose
      refusal named no field (a 404 project, say) reads "the follow-up <story>-<finding> (journal entry N) wasn't
      filed: <tracker> refused it: <error>; correct what the tracker refused (a setting in `.agents/run-delivery.json`
      is retried on the next pass)", and after the close, "run `tracker-retry --archive PATH`". `tracker-retry
      --archive`'s run always tries a held create again.
14. **Supplying a required field (V26-4242).** `tracker.createFields` maps an issue type to an object of field ids and
    values, given to the adapter's `create` as `--fields-file F` (a JSON object) and set in the create as given: Jira's
    `fields`, Linear's `IssueCreateInput`. `settings` refuses a key the adapter sets itself (`project`, `summary`,
    `issuetype`, `labels`, `description`, `parent` for Jira; `teamId`, `title`, `labelIds`, `description`, `parentId`
    for Linear) and a value that isn't JSON-shaped, naming the type and key.
15. **The tracker contract gains `fields` (V26-4242).** `fields --project P --type T` prints `{"required": [{"id",
    "name"}]}`: the fields a create of that type requires that have no default and that the adapter doesn't set itself.
    Jira reads `issue/createmeta/{project}/issuetypes` and then that type's fields. Linear has no required create fields
    and prints an empty list. A failed `create` may print `fields` beside `error` and `httpStatus`, the field ids the
    tracker named (Jira's `errors` keys). The contract stays `tracker-adapter/1`: both are optional, and an adapter that
    doesn't answer `fields` leaves doctor's row skipped.
16. **Doctor's create-fields row (V26-4242).** A `tracker-fields` row asks `fields` for the follow-up type in the
    tracker's project and is `wrong` while any required field lacks a `createFields` value, naming each field and the
    key to set. It is skipped `--offline`, with no publisher, and when the adapter doesn't answer `fields`. It is a
    doctor row, not a `lead-init` refusal: a delivery may file no follow-up at all.
17. **The start move (V26-4235).**
    - `lead_init` journals `lane.assigned` for each story `seeded_lanes` seeds on a lane, with its lane and title, after
      the `story.approved` entries, so the refine moves are made before the start move.
    - The supervisor's pass gains a step `starts`, before `publish`: for each story with a recorded lane start or a
      stage past `planned`, not merged or settled, with no `lane.assigned` in the journal, it journals one
      `lane.assigned` with `backfilled: true`. Once journaled, the story has one, so no pass writes a second.
    - `Publisher.start_decision` reads a backfilled entry's start as any lane start recorded for the story, at any time,
      and ignores hand-offs before the entry, since they came before it was written. A story whose review move was
      already made still skips, as today, so a ticket is never moved back.
    - The ticket's optional replay command is not built: the pass replays the move, and the record stays its source.
18. **Several identities (V26-4217).** A reviewer's `account` and `author` each take a string or a non-empty list of
    distinct non-empty strings. A comment matches when its account is any listed account (else its author any listed
    author); `signature` still applies. An approval gate is met by an approval from any listed account. Doctor's
    shared-identity warning compares every listed value. The record keeps the matched comment's own `account`. The
    ticket's optional "queue honours `--accept-blocked`" is not built: the list removes the cause, and the queue's gate
    stays the configuration's.
19. **Duplicate is canceled (V26-3702).** `LINEAR_STATES` maps `duplicate` to `canceled`, for children and the parent.
    A state type the snapshot doesn't know is still refused. The Linear adapter is not changed: it already offers no
    move from a duplicate ticket.
20. **V26-4190 as its ticket scopes it,** with `made_here` guarded by `listed_resource` in `switch_base`'s `creating`
    and `publishing` phases. No other branch-making command lacks a line at `aa879842`.
21. **Three lanes, split by function.** Lane 1 owns the budget, the cache and the writes (`forge_budget.py`, both forge
    adapters, `snapshot.py`'s client, `forge`, `retried`'s callers in `pr_review` and `review_gate`). Lane 2 owns the
    tracker and the supervisor's pass (`tracker_publisher.py`, both tracker adapters, `lead_init`, `Supervisor.one_pass`
    and its `derive`, `serve`'s refresh). Lane 3 owns the reviewer identities, the base switch, the Linear state map and its
    pins. `Doctor.rows` is edited by lanes 1 and 2, one row each, by region grant; no other function is edited by two
    lanes.
22. **This repository's own binding is not changed here.** Setting `parkedRefreshSeconds` or `createFields`, and
    pointing the binding's `ready` and `merge` at the shipped GitHub adapter so the queue's own merges go through the
    budget, wait for the release to be applied (approval handoff 4).

## Out of scope

- The queue's handling of an exit 75 from a forge step, a commit beside a merge and a base that keeps moving (epic 2:
  `forge_step`, `forgeRetrySeconds`, `beside`).
- A tracker rate budget: Linear and Jira calls keep their own retries. The budget is the forge's.
- More than one forge identity per deployment: configuration outside agent-skills, and the budget keys on the
  identity either way.
- A held comment or move: a comment or move refused permanently is `failed` and shown, as today (decision 13).
- A replay command for tracker moves (decision 17), and the queue honouring a lead's `--accept-blocked` (decision 18).
- Pushing a parked delivery's state to the lead (epic 3), and named waits on stories and epics (epic 7).
- The test runner, the suite budget's numbers and every load-flake item (epic 1).

## Finish line

1. Two processes keyed to one account against a fixture forge that allows N calls in a window, with N set as the
   account's budget: their combined calls stay within N in every window; a 429 to one backs both off until its
   `Retry-After`; with a merge-class and a snapshot-class caller both waiting, the merge is admitted first.
2. `pr-review --wait` against a fixture forge whose `find` and `reviews` each answer 429 once and then 200 completes,
   with no retry outside the tool.
3. `doctor` reports the account's calls in the last hour, its limit and an active backoff; `forge_budget.py status`
   prints the same.
4. Three snapshots of one GitHub repository within `--cache-seconds` make one listing call; a fourth with
   `--cache-seconds 0` makes its own.
5. A delivery whose queue is empty and whose only holding item is the operator's parks within one supervisor pass,
   and serve then makes at most one forge snapshot per `parkedRefreshSeconds`; a journal entry unparks it and the next
   loop refreshes.
6. A Bitbucket merge answered 202 is reported merged only once the forge reads it merged; one still open at the bound
   exits 75; a merge retried after its pull request merged at the head prints merged. A transient `ready` at lead-accept
   is retried and passes.
7. A Jira project requiring Components: doctor's `tracker-fields` row is `wrong` naming Components; a follow-up's create
   is held with Components named in "Needs you"; with `createFields.Task.components` set, the next publisher run files
   it carrying the component, and `tracker-retry --archive` files one held at the close.
8. A delivery whose `lead-init` assigns a story to a lane journals `lane.assigned` for it, and once the lane starts it,
   `tracker-published.jsonl` holds its start move. A record from before the fix, with lane activity and no
   `lane.assigned`, gets one backfilled entry and one start move on the next pass, and no second on later passes.
9. A required reviewer listing two accounts is current from a review under either, silent under neither, in
   `pr-review`, the hand-off, `lead-accept` and `pr-review-current`.
10. A Linear snapshot whose epic holds a duplicate child succeeds, with the child canceled; an unknown state type is
    still refused.
11. After `lead-sync --to-integration`, the ledger lists the local and remote integration branch, once each across a
    resumed switch, and `lead-retire` removes them at close.
12. The pins hold: V26-4188, V26-4187, V26-4135 and V26-3704 each have their row, and each row fails on the mutant its
    story names.
13. Every new kind, field, outcome and key is in the registry, the schemas, `config.md` and the guide, and every
    journal-kinds and declared-mechanics pin passes.
14. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4228, V26-4259, V26-4261 | `skills/orchestrate-work/scripts/forge_budget.py`, `skills/run-delivery/adapters/forge_github.py`, `skills/run-delivery/adapters/forge_bitbucket.py`, `skills/delivery-views/scripts/snapshot.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/SKILL.md`, `skills/delivery-views/SKILL.md`, `tests/test_forge_budget.py`, `tests/test_forge_adapters.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery.py`, `tests/test_orchestration_adopter.py`, `tests/test_registry.py`, `tests/test_release_integration.py`, `tests/test_own_deliveries.py`, `.agents/orchestration.json`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4242, V26-4235, V26-4135, V26-4260 | `skills/run-delivery/scripts/tracker_publisher.py`, `skills/run-delivery/adapters/tracker_jira.py`, `skills/run-delivery/adapters/tracker_linear.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/wait-words.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/config.md`, `skills/run-delivery/SKILL.md`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_needs_kinds_docs.py`, `tests/test_waits.py`, `tests/test_orchestration_state.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 3 | V26-3702, V26-4217, V26-4190, V26-4188, V26-4187, V26-3704 | `skills/delivery-views/scripts/snapshot.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/scripts/pr_review_gates.py`, `skills/run-delivery/references/config.md`, `skills/run-delivery/SKILL.md`, `tests/test_delivery_views_snapshots.py`, `tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery_pr_review_gates.py`, `tests/test_run_delivery.py`, `tests/test_lead_add_lane.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |

`skills/orchestrate-work/scripts/forge_budget.py` and `tests/test_forge_budget.py` are new; every other path exists at
`aa879842`. Files two lanes own are shared by span, not whole (Shared resources): `run_delivery.py` (all three),
`snapshot.py` (lanes 1 and 3), `config.md` and `skills/run-delivery/SKILL.md` (all three, in different sections and
rows), `tests/test_run_delivery.py` (all three, in different classes and methods), `tests/test_run_delivery_pr_review.py`
and `tests/test_delivery_views_snapshots.py` (lanes 1 and 3, different classes). The lead grants each lane its spans at
assignment with `lead-own --region`, reading the lines at the base first.

## Stories

### V26-4228. Share one forge rate budget per account across every delivery on a machine

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/forge_budget.py`,
`skills/run-delivery/adapters/forge_github.py`, `skills/run-delivery/adapters/forge_bitbucket.py`,
`skills/delivery-views/scripts/snapshot.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `skills/run-delivery/references/adopting.md`,
`skills/run-delivery/SKILL.md`, `skills/delivery-views/SKILL.md`, `tests/test_forge_budget.py`,
`tests/test_forge_adapters.py`, `tests/test_delivery_views_snapshots.py`, `tests/test_run_delivery_pr_review.py`,
`tests/test_run_delivery.py`, `tests/test_orchestration_adopter.py`, `tests/test_registry.py`,
`tests/test_release_integration.py`, `tests/test_own_deliveries.py`, `.agents/orchestration.json`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decisions 5 to 9.

- `forge_budget.py` holds a pure `admit(document, ticket, now)` deciding admission and order, and a `Budget` class that
  reads and writes one account's document under its lock with a clock and a sleep it is given (`time.time`,
  `time.sleep` by default), so every rule is tested with a fake clock. `acquire(class, deadline)` enters a waiting
  ticket, polls at most every second, and returns admitted or held with the time the budget opens; `report(status,
  headers, said)` records what the forge said and the call's report time, from which the call counts in the window
  (decision 6). A `key(host, credential)` helper makes decision 5's key. Its CLI is
  `status`, `budget` and `budget --clear`. It reads `machine.machine_directory()` without importing `machine.py`'s
  ledger, so a budget that can't be used (an unwritable folder) is reported and the call goes ahead, as the machine
  ledger never stops a run.
- `forge_github.py` wraps `gh()` and `gh_api()`: acquire before, report after, with the class from the subcommand
  (decision 7) or `FLOW_FORGE_PRIORITY`. A refusal after the wait bound exits 75 (decision 8). `gh_failed` reads gh's
  stderr as a rate-limit answer when it matches `HTTP 429`, "API rate limit exceeded" or "secondary rate limit"
  (decision 6), REST or GraphQL: it reports a backoff with no `Retry-After` and exits 75. Any other 403 stays a
  refusal, exit 1.
- `forge_bitbucket.py` wraps `call()` the same way, reporting `Retry-After` and any `x-ratelimit-*` header it gets.
- `snapshot.py`'s `Client.request` acquires as `snapshot` before each request of a forge kind and reports each answer's
  status and headers; its own 429 retry gives way to the budget's backoff, within the run's deadline. The tracker kinds
  take no budget.
- `review_gate` (`pr-review-current`) sets `FLOW_FORGE_PRIORITY=merge` in the environment `forge()` passes.
- `Doctor.forge_budget` reads the account the configured forge uses and prints decision 9's row; `Doctor.rows` gains
  `("forge-budget", "forge rate budget", ("config",), self.forge_budget)` after `forge-write`.
- `config.md`'s forge contract section says that both shipped adapters take the budget, what an adapter of one's own
  may report to it through `forge_budget.py`, `FLOW_FORGE_PRIORITY`, `FLOW_FORGE_WAIT_SECONDS`, and where the files
  live. `adopting.md` names `forge_budget.py budget` for an account the forge doesn't publish a limit for.

**Extension pins this story owns.**

- A new orchestrate-work script: `tests/test_orchestration_adopter.py`'s tool sources list
  (`test_the_tools_assume_no_adopter_default`), `tests/test_registry.py`'s list of skill files, and a new output in
  `provenance.lock.json`, added by hand before the writer runs; `tests/test_release_integration.py` is read for
  `planReach` and changes only if a release view it pins lists orchestrate-work scripts.
- A new test module: its catalogue entry in `.agents/orchestration.json`, in order, and `CATALOGUE_MODULES` in
  `tests/test_own_deliveries.py`.
- A new doctor row: `RunDeliveryDoctorTests`' rows that list every row id, if any pins the set.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In-process in `tests/test_forge_budget.py` with a fake clock, unless said.

- Admission: with a set budget of 5 in 10 seconds, the sixth call waits until the first leaves the window, which is
  10 seconds after the first call's report, not after its admission; a call admitted and not yet reported still counts. With a fake clock, a set budget of 1 in 10 seconds and a wait
  bound W, a call admitted and never reported holds a second call at 10 + W - 1 and admits it at 10 + W.
- Reserves: with the forge saying 100 remaining of 1000, a snapshot waits, a review wait goes until 10% is left, and a
  merge goes until none is.
- Order: a snapshot ticket waiting since 0 and a merge ticket waiting since 5, both waiting on a backoff that ends at 10:
  at 10 the merge is admitted first. At 10, while the merge ticket is still waiting, `admit` on the snapshot ticket
  returns held; once the merge ticket has left `waiting`, it returns admitted.
- Backoff: a 429 with `Retry-After: 30` is reported through one `Budget`, and a second `Budget` opened on the same
  machine directory and key with the same fake clock is held until 30 and admitted at 30; a 429 with none holds 60,
  and a second inside it 120; another account is never held.
- A dead waiter's ticket: a higher-class ticket last seen 9 seconds ago still holds a snapshot ticket; one last seen 11
  seconds ago no longer does.
- Keys: two credentials on one host are two accounts; the document holds no token and no part of it but the digest's
  first 8 characters; files are mode 0600.
- An unwritable budget folder: the call goes ahead and the failure is said once.
- Two processes (the class marked `run_quietly`): two child processes keyed to one account each make 8 calls against a
  local fixture HTTP forge that refuses with 429 past 5 calls in any 2-second window, with the account's budget set to 5
  in 2 seconds: no 429 is answered, and the fixture counts at most 5 calls in every window.
- Adapters, in `tests/test_forge_adapters.py` with their fake `gh` and mocked `urllib`: a 429 from gh, or from
  Bitbucket with `Retry-After`, sets the account's backoff; fake `gh` failing with `HTTP 403: API rate limit exceeded`,
  with `GraphQL: API rate limit exceeded`, or with the secondary-limit wording ("You have exceeded a secondary rate
  limit") each sets the account's backoff and exits 75; an ordinary `HTTP 403` ("Resource not accessible by
  integration") sets no backoff and exits 1; a held call past `FLOW_FORGE_WAIT_SECONDS` exits 75 naming when the
  budget opens; `FLOW_FORGE_PRIORITY` overrides the subcommand's class.
- Snapshot, in `tests/test_delivery_views_snapshots.py` on its transport fake: GitHub's `x-ratelimit-*` headers are
  recorded; a backoff that outlasts the deadline fails the snapshot naming the budget; a Linear snapshot takes no
  budget.
- Waits, in `RetryTests`: `pr-review --wait` with `reviews` answering 429 once then 200 completes; the class
  `pr-review-current` passes is `merge`.
- Doctor, in `RunDeliveryDoctorTests` on its fixture: the row names calls, limit and an active backoff as `warn`, and is
  `ok` naming calls and limit with no backoff standing.
- CLI, in-process: `forge_budget.py status` over two accounts prints each one's calls in the last hour by class, its
  limit and reset, a set budget and an active backoff; `budget --host H --token-env NAME --calls N --window-seconds S`
  then `budget --clear` leaves the document with no `set`, and the next admission no longer waits on it.

### V26-4259. Share one forge listing between the deliveries on a repository

Lane 1, tier 1, after V26-4228. Test-first. Files: `skills/delivery-views/scripts/snapshot.py`,
`skills/orchestrate-work/scripts/forge_budget.py`, `skills/delivery-views/SKILL.md`,
`skills/run-delivery/references/config.md`, `tests/test_delivery_views_snapshots.py`, `tests/test_forge_budget.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 10. `forge_budget.py` gains the cache's read, write and prune, keyed as the budget is, with the
address's digest; `Client.get` asks it before the budget for the forge kinds, and a served answer costs no call and no
budget. `bitbucket_snapshot` floors its query's since time to the UTC day and keeps its exact filter. `--cache-seconds`
is a new `snapshot.py` option, accepted for every kind and used by the forge kinds alone; the delivery-views guide says
what it shares and that its files hold pull-request text, mode 0600.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In `GithubTests`, `BitbucketTests` and `SharedRuleTests`, on the transport fake that counts calls.

- Three GitHub snapshots of one repository for three record since times within 60 seconds: the listing's first page is
  fetched once, and each snapshot holds its own record's items.
- A fourth with `--cache-seconds 0`: fetched again, and the cache holds the new answer.
- An answer older than its age: fetched again. A file more than ten times its age: removed by the reader.
- Two credentials: two caches, neither served to the other.
- A 429 or a 5xx answer is never cached.
- Bitbucket: two deliveries begun the same UTC day share a page; one begun the day before doesn't; each snapshot's
  items are exactly today's for its own since time.
- `--cache-seconds 601`, or below 0, is refused as a usage error.

### V26-4261. Confirm a merge the forge accepted, and retry a write that is safe to repeat

Lane 1, tier 1, after V26-4259. Test-first. Files: `skills/run-delivery/adapters/forge_github.py`,
`skills/run-delivery/adapters/forge_bitbucket.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/references/config.md`, `skills/run-delivery/SKILL.md`, `tests/test_forge_adapters.py`,
`tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 12.

- GitHub: `merge` reads `gh pr view --json state,headRefOid,mergeCommit` before merging (already merged at the head:
  merged) and after (`OPEN`: poll; `MERGED`: merged; `CLOSED`: exit 1). With `--source`, a branch with no open pull
  request is looked for among its merged ones at `--head` before it is refused.
- Bitbucket: `call()` gives `merge` the answer's status and headers; a 202 is followed through its task's address until
  it reads success or failure, then the pull request is read, as on GitHub.
- `run_delivery.py`: `forge()` takes an optional retry bound; `accept_named`'s `ready` (lead-accept) and `open_story_steps`'
  `retarget` pass 120 seconds; `pr_review` and `review_gate` pass their wait's deadline to their `find` when `--wait`
  is given. `Doctor.forge` passes none.
- `config.md` says that `merge` prints merged only once the pull request reads merged, what exit 75 from `merge` means,
  and which calls run-delivery retries. `SKILL.md`'s `lead-accept` and `lead-sync` rows say the retry.

**Extension pins this story owns.** `RetryTests.test_the_review_gate_retries_get_and_reviews_but_not_find` becomes a
row that `find` is retried within a wait; `test_without_a_wait_and_at_hand_off_a_transient_failure_refuses_at_once`
stays green unchanged.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.**

- Bitbucket, mocked: merge answered 202 with a task address that reads pending twice then success, and the pull
  request then `MERGED`: merged, after the task reads. Still pending at the bound: exit 75 saying accepted, not merged.
  The task reading failed: exit 1 with its reason.
- Bitbucket: a pull request already `MERGED` at `--head`: merged, and no merge call made. At another head: refused as
  today.
- GitHub, fake gh: `gh pr merge` succeeds and `pr view` reads `OPEN` once then `MERGED`: merged, with two `pr view`
  calls after the merge. `pr view` reads `OPEN` for the whole bound (a small `FLOW_FORGE_MERGE_WAIT_SECONDS` or a fake
  clock): exit 75 saying the forge accepted the merge and hasn't finished it. Reads `CLOSED`: exit 1.
- GitHub: `--url` for a pull request already `MERGED` at `--head`: merged, with no `gh pr merge` call; merged at
  another head: refused. `--source` with no open pull request and one merged at `--head`: merged, no merge call;
  merged at another head: refused.
- `ready` exiting 75 twice then 0 at `lead-accept`: accepted, no refusal; exiting 75 for the whole bound: the hand-off
  stays pending, as today. `retarget` likewise at `lead-sync --to-integration`, in one new method lane 1 adds to
  `BaseSwitchTests` on its fixture under a region grant (Shared resources).
- `pr-review --wait` and `pr-review-current --wait` with `find` exiting 75 once: the wait goes on. Without `--wait`:
  refuses at once, as today.

### V26-4242. Hold a follow-up the tracker refuses to create, name the field it asked for, and check for it at setup

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/tracker_publisher.py`,
`skills/run-delivery/adapters/tracker_jira.py`, `skills/run-delivery/adapters/tracker_linear.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery.py`,
`tests/test_needs_kinds_docs.py`, `tests/test_waits.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 13 to 16.

- `tracker_publisher.py`: `OUTCOMES` gains `held`. A new `Held` failure is raised by `Publisher.followup` when the
  adapter's `create` fails with a status `classify` would call permanent; `Publisher.run` writes the `held` line and
  goes on to the next entry. `Publisher.run` skips an entry whose latest line is `held` with the current settings
  digest, unless the run is `retry`'s. `settings` reads and checks `createFields`; `needs_you` emits the held item,
  which `run_delivery.py`'s `tracker_item` makes kind `trackerHeld`.
- `tracker_jira.py`: `create` takes `--fields-file`; a 400's `errors` keys become `fields` in the failure; a new
  `fields` operation reads the create metadata. `tracker_linear.py`: `create` takes `--fields-file`, `fields` prints an
  empty list.
- `run_delivery.py`: `Doctor.tracker_fields` and its line in `Doctor.rows` after `tracker-token`; `tracker_item` maps
  the held item; `tracker_words` says a held follow-up's field.
- `wait-words.json` gives `trackerHeld` its headline, why and clears; `schemas.json`, if it lists ledger outcomes or
  Needs-you kinds, gains them. `config.md` documents `createFields`, the `fields` operation, the failure's `fields`, and
  the held outcome; `SKILL.md`'s `tracker-retry` row says it files a held create.

**Extension pins this story owns.** A Needs-you kind: `tests/test_needs_kinds_docs.py` reads it from the producers and
the docs; `tests/test_waits.py`'s check that every kind has words. FakeJira gains create metadata and a configured
required field, following the note on faking a tracker as it answers: its
`issue/createmeta/{project}/issuetypes/{id}` answers as Jira does, with `project`, `issuetype` and `summary` required
and no default, `reporter` required with a default (`hasDefaultValue: true`), and `components` required with no
default.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** On FakeJira and FakeLinear in `tests/test_run_delivery_tracker.py`, in the classes that build them
(`JiraPublisherTests` through `Scenarios`, `LinearAdapterContractTests`, `TrackerSettingsTests`), and in
`RunDeliveryDoctorTests`.

- A project requiring Components, a marked follow-up: the create is refused, the ledger holds `held` naming
  `components`, "Needs you" holds a `trackerHeld` item naming Components and the key, the entry's comment is not posted,
  and a later entry is posted.
- A second publisher run with the same settings: no adapter call for the held entry, no second line.
- `createFields.Task.components` set: the next run files it with the component, posts the entry's comment naming the
  key, and the item is gone.
- Closed while held: `closed.json`'s `tracker` lists it as unfiled; `tracker-retry --archive` files it once the
  configuration supplies the field, and a second run files nothing.
- A comment refused with 400: `failed` as today (the deny side of decision 13).
- `createFields` naming `summary` or `issuetype` for Jira, or `teamId` for Linear: refused by `settings`, naming it.
- Jira `fields --project P --type Task` on that metadata prints exactly Components: not Summary, Issue Type or Project
  (the adapter sets them), and not Reporter (it has a default).
- Doctor: `tracker-fields` is `wrong` naming exactly Components while unset, `ok` once `createFields.Task.components`
  is set, skipped `--offline`, and skipped with an `argv` adapter that doesn't answer `fields`.
- A held create whose refusal named no field: the `trackerHeld` item says the tracker refused it with its error and
  names no `createFields` key. FakeJira is then set to accept the create: with the settings unchanged, one more live
  publisher run makes no adapter call for the entry; after `tracker.project` is corrected (the digest changes), the
  next live run files it once and posts the entry's comment, and a further run files nothing. Run after the close
  instead, `tracker-retry --archive PATH` files a held create whose digest is unchanged, once, and a second
  `tracker-retry --archive` files nothing.
- Linear: `fields` prints none, and a create with `--fields-file` sets its keys in `IssueCreateInput`.

### V26-4235. Make the start move for a story lead-init assigns, and for a running one that missed it

Lane 2, tier 1, after V26-4242. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/tracker_publisher.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`,
`tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`,
`tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_orchestration_state.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 17. `lead_init` journals after its `story.approved` loop. A new `backfill_assignments(c, doc)`
returns what it journaled, and `Supervisor.one_pass` runs it as step `starts`, before `publish`, held on a seat that
doesn't hold delivery as `publish` is. `start_decision` reads `backfilled`. The registry gives `lane.assigned` an
optional `backfilled` flag and its words a bracket ("[, recorded late]"); the guide's kinds table follows.

**Extension pins this story owns.** `lane.assigned`'s row in `tests/test_journal_kinds.py`'s `TABLE` gains
`backfilled?`, with vectors both ways; `tests/test_journal_shape.py`'s inventory gains `lead_init`'s and
`backfill_assignments`' writes of `lane.assigned`. Any test that pins the exact kinds `lead-init` journals gains the
seeded entries: the lane greps `tests/` for assertions on `record.started` and `story.approved` sequences.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In `PlanApprovalJournalTests` (its lead-init fixture) and one row in the supervisor class that
builds a tracker fixture.

- `lead-init` with `transitions.refine` and `start` set: the journal holds the `story.approved` entries, then one
  `lane.assigned` per seeded story; after `lane-start`, the ledger holds the refine moves, then the start move and the
  "Started" comment.
- A lane with no planned story: no entry.
- A record made before the fix (its seeded story started and in review, with no `lane.assigned`): one pass journals one
  backfilled entry and the publisher makes the start move once; three more passes add nothing.
- A backfilled story whose review move the ledger already holds: skipped as "already in review", never moved back.
- A merged or settled story with no `lane.assigned`: nothing backfilled.

### V26-4135. Pin that a closing supervisor whose final step fails doesn't say it drew the views one last time

Lane 2, tier 1, after V26-4235. Characterization-first. Files: `tests/test_run_delivery_supervisor.py`.

**Design.** One row in `SupervisorTrackerTests`, on its fixture and its `closable` helper: the delivery is made closable,
a `lead-run --once` whose final render fails (the class's `STOPPING` shim, `fail == "render"`) closes it, and its
output holds "the final render failed" and not "drew the views and copied the record one last time". The row fails when
the `not failed` condition is removed.

### V26-4260. Read the forge and tracker slowly while a delivery waits only on people

Lane 2, tier 1, after V26-4135. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/config.md`,
`skills/run-delivery/SKILL.md`, `tests/test_merge_queue.py`, `tests/test_run_delivery_supervisor.py`,
`tests/test_orchestration_state.py`, `tests/test_needs_kinds_docs.py`, `tests/test_waits.py`, `catalog.json`,
`profiles/` and `provenance.lock.json`.

**Design.** Decision 11.

- `run_delivery.py`: a pure `parked_by(doc, needs)` and a `park_step(c, doc, needs)` that writes or removes
  `parked.json`. `Supervisor.one_pass`'s `needs` step (`derive`) computes `needs_you`, then `parked_by`, runs
  `park_step`, and appends the `parked` item from that same decision before `write_needs` (decision 11). No separate
  `park` step is added, and `needs_you` doesn't read the file.
- `delivery_state.py`: `parked_interval(directory, member)` returns the parked interval or None, reading the file and
  the journal's entries after `through`; `parkedRefreshSeconds` is validated beside `refreshSeconds`
  (`refresh_interval`'s check, and the binding schema in `schemas.json`).
- `merge_queue.py`: `serve` asks `parked_interval` before each refresh, uses it for `due` while parked, and refreshes on
  the loop that finds it gone. `_refresh` is unchanged.
- The guide's serve paragraph and `config.md`'s supervisor section say what parks a delivery and what unparks it.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** `parked_by` in-process; serve in `ServeRefreshTests` with its fake clock and the `refreshing`
adopter, counting `refresh_sources` calls; one supervisor row on an existing fixture.

- `parked_by`: an empty queue, idle lanes and one operator question holding: parked. A lead-held item beside it: not
  parked. A queued candidate, or an assigned lane: not parked. Nothing holding at all: not parked.
- Serve with `parked.json` standing and `parkedRefreshSeconds` 1800 over a fake hour: two refreshes. A journal entry
  appended at minute 10: the next loop refreshes, and the interval is `refreshSeconds` again. A `snapshot.stale` entry:
  still parked.
- `parkedRefreshSeconds` 0: never parked; a value over 86400 or not whole: refused as `binding_invalid`.
- One pass of a delivery whose only holding item is an operator question writes `parked.json` and a `parked` item, and
  after it `delivery_state.parked_interval(directory, member)` returns the binding's `parkedRefreshSeconds`; answering
  it and one more pass removes both, and `parked_interval` then returns None.

### V26-3702. Read a duplicate Linear child as canceled, so setup goes on

Lane 3, tier 1, not blocked. Test-first. Files: `skills/delivery-views/scripts/snapshot.py`,
`tests/test_delivery_views_snapshots.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 19: one entry in `LINEAR_STATES`.

**Test scenarios.** In `LinearTests`, on the class's Linear transport fake.

- An epic with a `duplicate` child: the snapshot succeeds and the child's state is `canceled`.
- A `duplicate` parent: its state is `canceled`.
- A child of an unknown type: still refused, naming the type.

### V26-4217. Let a required PR reviewer post under any one of several accounts

Lane 3, tier 1, after V26-3702. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/pr_review_gates.py`, `skills/run-delivery/references/config.md`,
`tests/test_run_delivery_pr_review.py`, `tests/test_run_delivery_pr_review_gates.py`, `tests/test_run_delivery.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 18. `pr_review_config` checks the list's shape and keeps it; one helper, `identities(reviewer,
member)`, gives the listed values to `reviewer_matches`, `missing_members`, `pr_review_gates.approval_gate` (through
`gate`) and `Doctor.review_pr`. `config.md`'s "Several PR reviewers" says a list, with an example. `review_gate` and
`pr_review_current` are not edited: they read through `classify_reviews`.

**Acceptance criteria.** Under Tracker changes before setup.

**Test scenarios.** In `MatchingTests`, `ConfigurationTests`, `ReviewGateTests`, `AcceptanceTests` and
`ApprovalGateTests`, on their fixtures.

- A required reviewer with `account: [a, b]`: a review by `a` is current; one by `b` is current; none from either after
  the settle is silent; one by `c` doesn't count.
- The hand-off and `lead-accept` with the review by `b`; `pr-review-current` passes with the review by `a`, refuses
  silent with neither.
- An approval gate met by an approval from `b`; unmet by `c`.
- `author: ["Bot A", "Bot B"]` likewise.
- Refused: an empty list, a list holding an empty string or a duplicate, a list of a non-string.
- Doctor warns when two unsigned reviewers' lists share a value.
- A single string reads exactly as before.

### V26-4190. Record the integration branch lead-sync --to-integration makes in the delivery's resource ledger

Lane 3, tier 1, after V26-4217. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 20, as the ticket's Scope says: `made_here(c, "branch", branch, "lead-sync", role="integration")`
after the branch is created and `made_here(c, "remote-branch", ...)` once the push is confirmed, each guarded by
`listed_resource`; the `lead-retire` row names `lead-sync --to-integration`.

**Test scenarios.** The ticket's two, in `BaseSwitchTests` on its fixture: the switch, then close and `lead-retire`
removing both branches (remote under `cleanup.deleteRemoteBranches`); a switch interrupted at `publishing` and resumed
leaving one line for each branch.

### V26-4188. Pin that a story with any ledger line is judged by the ledger, not by its patterns

Lane 3, tier 1, after V26-4190. Characterization-first. Files: `tests/test_run_delivery.py`.

**Design.** In
`RunDeliveryLeadWorktreeTests.test_lead_made_records_a_hand_made_branch_and_checkout_for_lead_retire_and_refuses_what_isnt_the_deliverys`,
on its fixture: a story assigned before the ledger's first line (as FX-3 is) that then gains a ledger line of its own
(`lead-made` records a branch for it) has its unlisted pattern branch kept and named, not deleted. The row fails when
`started_before_ledger`'s first return is removed.

### V26-4187. Pin that an unlisted checkout's kept evidence journals no cleanup.done

Lane 3, tier 1, after V26-4188. Characterization-first. Files: `tests/test_run_delivery.py`.

**Design.** In the same test, after FX-2's unlisted branch is kept: an unlisted checkout of FX-2 holding a review folder,
`lead-cleanup FX-2` run twice: the evidence is copied, the checkout stays, and the journal holds no `cleanup.done` for
FX-2 after either run. The row fails when the "kept the lane's review" line moves out of the listed-checkout branch.

### V26-3704. Pin lead-add-lane's lead-checkout and record-exists refusals

Lane 3, tier 1, after V26-4187. Characterization-first. Files: `tests/test_lead_add_lane.py`.

**Design.** In `test_a_lane_the_delivery_holds_or_one_not_named_lane_n_is_refused_and_nothing_is_written`: `lead()`
gains an `init` flag, the test first runs `lead-add-lane` before `lead-init` (refused, "initialize the delivery record
before adding a lane", nothing written), then initializes and goes on as today, and adds a run from a worktree on a
story branch (refused, "run this in the lead checkout", nothing written). No new fixture is built.

### V26-4354. Pin the held wording for a follow-up the tracker refuses

Lane 3, tier 1, after V26-3704. Added mid-delivery: V26-4242 changed held_words and left the supervisor pin on "was refused", so the module fails at the base (decision 365).

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-4186.** `test_the_close_doesnt_wait_for_the_publisher_to_post_delivery_closed` asserts `tracker-retry`'s "found
  journal entry ... comment on FX-1 already: not posted again" since `e4df7027`.
- **V26-4134.** `.agents/orchestration.json` has had no `flakes` entry since `e02d5066`, which restored main's binding
  and removed the V26-4129 declaration.

**File V26-4259, V26-4260 and V26-4261** under V26-4252, each with this plan's Scope as its Summary and Scope, its Test Scenarios,
Execution Posture `test-first`, Expected Sensors from Sensors, Compounding Opportunity "None expected" (V26-4260: "a note on
reading slowly while only people can act"), and these Acceptance Criteria
(filed as V26-4259 to V26-4261 before `lead-setup`).

V26-4259:
1. Forge snapshots of one repository on one machine within `--cache-seconds` share each listing page: one call serves
   them all, and each snapshot still holds only its own record's items.
2. `--cache-seconds 0` reads the forge, through the budget; the cache never serves another account's answer, and never
   a failed one.
3. Bitbucket snapshots begun on the same UTC day share their listing.

V26-4260:
1. A delivery whose queue holds nothing to take, with no lane assigned or working, and whose only holding "Needs you"
   items are the operator's, is parked within one supervisor pass, and "Needs you" says so.
2. While parked, serve reads the forge and tracker every `state.parkedRefreshSeconds` (default 1800; 0 turns parking
   off).
3. Any journal entry but a snapshot note unparks it at once, and the next loop reads the sources.

V26-4261:
1. The shipped adapters' `merge` print merged only once the pull request reads merged, following a merge the forge
   accepted to its end, and exit 75 when it is still pending at their bound.
2. A `merge` of a pull request already merged at `--head` prints merged without merging again.
3. A transient `ready` at `lead-accept` and `retarget` at `lead-sync --to-integration` are retried for up to 120
   seconds; a wait's `find` is retried within the wait. A read without `--wait` still refuses at once.

**V26-4228.** Narrow to wants 1 and 4 (decision 4); move wants 2, 3 and 5 to V26-4260, V26-4259 and V26-4261. Acceptance criteria:

1. Every forge call the shipped adapters and the forge snapshot make goes through one budget per forge account per
   machine; two processes against a fixture forge allowing N calls a window stay within N.
2. A rate-limit answer to one process backs off every process using that account until the forge's retry time.
3. A merge-class call waiting beside a snapshot is admitted first, and a snapshot waits while the budget is low.
4. `pr-review --wait` against a forge answering 429 then 200 completes with no retry outside the tool.
5. Doctor reports the account's calls in the last hour, its limit and any active backoff.

**V26-4242.** Acceptance criteria as its ticket's, with: "A refused create shows in Needs you naming the field, files
on the next publisher run once the configuration supplies it, and `tracker-retry --archive` files one held at the
close." Add "A comment or move refused permanently is shown as before" to Scope.

**V26-4235.** Remove Wanted 3 (decision 17). Acceptance criteria as its ticket's, with the second reading "after the fix,
one supervisor pass journals one backfilled `lane.assigned` and the publisher makes the start move once".

**V26-4217.** Remove the optional merge-queue item (decision 18). Its Done-when stands.

**V26-3702.** Add Acceptance Criteria: "1. A Linear snapshot whose epic holds a child in a `duplicate` state reads it as
canceled, and `lead-setup` drafts every other story's criteria. 2. A state type the snapshot doesn't know is still
refused." Add Execution Posture `test-first` and Expected Sensors `tests.test_delivery_views_snapshots`.

**V26-4190.** No change.

**V26-4188, V26-4187, V26-4135, V26-3704.** Add each pin's row (Stories) as its Acceptance Criterion, Execution Posture
`characterization-first`, and its sensor module.

## Shared resources

- **`run_delivery.py`.** Lane 1: `forge`, `call_adapter` (only if the retry bound needs it), `pr_review` and
  `review_gate` (their `find`), `accept_named`'s `ready` call, `open_story_steps`' `retarget` call, `Doctor.forge`,
  `Doctor.forge_budget`, one line in `Doctor.rows`. Lane 2: `lead_init`, new `backfill_assignments`, `park_step` and
  `parked_by`, `Supervisor.one_pass` (its `steps` tuple, and its `derive` for the `parked` item), `tracker_item`,
  `tracker_words`, `Doctor.tracker_fields`, one line in `Doctor.rows`. Lane 3: `pr_review_config`, `reviewer_matches`,
  `missing_members`, a new `identities`, `Doctor.review_pr`, `switch_base`. `Doctor.rows` is the only function two lanes
  edit, one inserted line each at different rows; the second lane accepted re-runs `RunDeliveryDoctorTests`.
- **Epic 2's functions.** `review_gate` and `pr_review_current` were edited by epic 2 (exits 4 and 75). Lane 1 edits
  only `review_gate`'s `find` and the environment it passes; lane 3 edits neither. `merge_queue.py`'s `forge_step`,
  `merge`, `resolve` and `review_gate` are epic 2's and this epic doesn't touch them; lane 2 edits only `serve`'s
  refresh timing, which epic 2's lane 3 also edited (turn joining): lane 2 re-reads `serve` at the wave-2 base.
- **`snapshot.py`.** Lane 1: `Client`, `Client.request`, `Client.get`, `bitbucket_snapshot`'s query, the parser's new
  option and `run`'s wiring. Lane 3: `LINEAR_STATES` alone.
- **`tracker_publisher.py`, the tracker adapters, `merge_queue.py`, `delivery_state.py`.** Lane 2 alone. In
  `delivery_state.py` lane 2 adds `parked_interval` and the key check beside `refresh_interval`.
- **`config.md`.** Lane 1: "The forge contract". Lane 2: "Tracker updates", "The tracker adapter contract" and "The
  supervisor". Lane 3: "Several PR reviewers". **`skills/run-delivery/SKILL.md`.** Lane 1: the `lead-accept`,
  `lead-sync` and `doctor` rows' forge sentences; lane 2: the `lead-init`, `lead-run` and `tracker-retry` rows; lane 3:
  the `lead-retire` row. Two lanes touching one row (`lead-sync`: lanes 1 and 3) touch different sentences; the second
  accepted re-runs `tests/test_declared_mechanics_corpus.py`.
- **`tests/test_run_delivery.py`.** Lane 1: `RunDeliveryDoctorTests` (the forge-budget row), the lead-accept retry
  row beside the existing `ready` rows, and one new method in `BaseSwitchTests` (the `retarget` retry at `lead-sync
  --to-integration`), by region grant; lane 2: `RunDeliveryDoctorTests` (the tracker-fields row); lane 3:
  `BaseSwitchTests` (V26-4190's rows) and `RunDeliveryLeadWorktreeTests`. Lanes 1 and 2 add different methods to
  `RunDeliveryDoctorTests`, and lanes 1 and 3 different methods to `BaseSwitchTests`; no method or fixture helper is
  edited by two lanes.
- **`tests/test_run_delivery_pr_review.py`.** Lane 1: `RetryTests`; lane 3: `MatchingTests`, `ConfigurationTests`,
  `ReviewGateTests`, `AcceptanceTests`. **`tests/test_delivery_views_snapshots.py`.** Lane 1: `GithubTests`,
  `BitbucketTests`, `SharedRuleTests`, `FailureTests`; lane 3: `LinearTests`.
- **Epic 1 (wave 1).** It moves cases between classes in `tests/test_run_delivery.py` and
  `tests/test_run_delivery_supervisor.py` (among them `SupervisorPassTests`, `SupervisorTrackerTests` and
  `RunDeliveryDoctorTests`), marks classes and removes credential variables from tests. This epic's rows go in the
  classes those names land in at the wave-2 base, reusing their fixtures; a lane that finds a named class gone adds to
  the class epic 1's split left the fixture in, and says so in its hand-off. Every token this epic's tests use is a
  fixture value.
- **Epic 4 (wave 2, beside this one).** It edits `lead_plan`, `lead_assign` (a queued assignment), `review_reduce`,
  `region_ownership.py`, `append_journal` and the journal-kinds registry. This epic edits none of those functions.
  Epic 4's peer-seat acceptance may edit `lead_accept` or `accept_named`; lane 1 changes only the one `forge("ready", ...)`
  call there, and whichever epic integrates second takes the other's merge there.
  Epic 4's queued assignment journals `lane.assigned` when its blocker merges; `start_decision`'s backfilled rule reads
  only entries marked `backfilled`, so a later ordinary assignment is judged as today. Both epics add to
  `journal-kinds.json`, `vectors.json`, `tests/test_journal_kinds.py` and `tests/test_journal_shape.py`, each at its own
  keys; whichever integrates second takes the other's merge at `lead-integrate merged` and re-runs both epics' journal
  modules.
- **Epics 3 and 7 (later waves).** Epic 3's stall attention reads "Needs you" and the pass log: a parked delivery is
  waiting on the operator by decision 11, not stalled, and epic 3's plan reads the `parked` item. Epic 7's named waits
  are operator items, so they park a delivery.
- **`journal-kinds.json`, `vectors.json`, `wait-words.json`, `schemas.json`.** Lane 2 alone in this epic.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`. V26-4228 adds `forge_budget.py` to the lock by hand first. A conflict in the lock
  alone is resolved by taking either side and running the writer.
- **`.agents/orchestration.json`.** V26-4228 adds one catalogue entry for `tests.test_forge_budget`. No key the
  installed generation doesn't know is set (decision 22).
- **The machine.** Every test's forge budget and cache live in the machine directory `tests/__init__.py` points at a
  temporary folder; no test reads or writes the real one. The two-process budget test and the adapters' fixture forge
  bind port 0. Lane and lens runs claim slots through `gate` and `check`.
- **Sensors that compare to the base.** `tests/test_own_deliveries.py` reads the binding, the journal-kinds tests the
  registry and `tests/test_declared_mechanics_corpus.py` the skill pages; each is run again at the base after another
  lane's story that edits them merges.

## Record shape and release

This epic changes record shapes, so its wave goes out as a candidate first (decision 1).

- **A machine file format:** `forge-budget/1`, one per forge account, and the forge answer cache, both under the machine
  directory's `forge/`.
- **A record-side file:** `parked.json` (`parked/1`) beside the record.
- **Journal fields:** `lane.assigned` gains optional `backfilled`. `lead-init` now journals `lane.assigned` for seeded
  stories, an existing kind.
- **Tracker ledger:** `tracker-published.jsonl` gains the outcome `held`, with `fields` and `settings`. An older
  generation's `read_ledger` drops a line whose outcome it doesn't know, so it reads the entry as unposted and tries it
  again, which is safe.
- **"Needs you" kinds:** `trackerHeld` and `parked`.
- **Binding and configuration keys:** `state.parkedRefreshSeconds`; `tracker.createFields`; a reviewer's `account` and
  `author` as lists.
- **Adapter contracts:** `tracker-adapter/1` gains the optional `fields` operation, `create --fields-file`, and an
  optional `fields` on a failure. The forge contract's `merge` prints merged only once merged, and may exit 75 for a
  merge still pending. Environment for adapters: `FLOW_FORGE_PRIORITY`, `FLOW_FORGE_WAIT_SECONDS`,
  `FLOW_FORGE_MERGE_WAIT_SECONDS`.
- **`snapshot.py` options:** `--cache-seconds`. No snapshot field changes; a duplicate child is a value the schema
  already has.
- **Resource ledger:** `lead-sync` lines, in the existing shape.

Every addition is optional, a new enum value or a new file, so a record, binding or configuration written before it
stays valid: a minor version. A record written after it is refused by an older generation where it carries a new
field, as any is. Setting the new keys in this repository's own configuration waits for the release to be applied.

## Sensors

Discovered from `AGENTS.md`, `.agents/orchestration.json` and `.agents/run-delivery.json` (`planReach`). A module runs
as `.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4228:** `test_forge_budget.py`, `test_forge_adapters.py`, `test_delivery_views_snapshots.py`,
  `test_run_delivery_pr_review.py`, `test_run_delivery.py` (the doctor rows), `test_orchestration_adopter.py`,
  `test_registry.py`, `test_release_integration.py`, `test_own_deliveries.py`.
- **V26-4259:** `test_delivery_views_snapshots.py`, `test_forge_budget.py`.
- **V26-4261:** `test_forge_adapters.py`, `test_run_delivery_pr_review.py`, `test_run_delivery.py` (the lead-accept and
  base-switch rows).
- **V26-4242:** `test_run_delivery_tracker.py`, `test_run_delivery.py` (doctor), `test_needs_kinds_docs.py`,
  `test_waits.py`, `test_linear_qualification.py`.
- **V26-4235:** `test_run_delivery_tracker.py`, `test_run_delivery_supervisor.py`, `test_journal_kinds.py`,
  `test_journal_shape.py`, `test_narrator.py`, `test_orchestration_state.py`.
- **V26-4135:** `test_run_delivery_supervisor.py`.
- **V26-4260:** `test_merge_queue.py`, `test_run_delivery_supervisor.py`, `test_orchestration_state.py`,
  `test_needs_kinds_docs.py`, `test_waits.py`.
- **V26-3702:** `test_delivery_views_snapshots.py`.
- **V26-4217:** `test_run_delivery_pr_review.py`, `test_run_delivery_pr_review_gates.py`, `test_run_delivery.py`
  (doctor).
- **V26-4190, V26-4188, V26-4187:** `test_run_delivery.py`. **V26-3704:** `test_lead_add_lane.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and `.venv/bin/python scripts/update-provenance.py
  --check`; a story that edits a skill page, `config.md` or the guide adds `test_declared_mechanics_corpus.py` and
  `test_orchestration_state.py`. Each lane greps `tests/` for every symbol it changes, to add the modules that read it.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the integration
  candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- `forge_budget.py`'s rules, the cache, `parked_by`, `identities` and the snapshot cases are in-process, on fake clocks
  and transport fakes, and start nothing. The one two-process budget case runs two short children on a 2-second
  window, in a class marked `run_quietly`.
- Adapter cases use the module's fake `gh` and mocked `urllib`. Tracker cases use the FakeJira and FakeLinear servers
  their classes already start. Serve cases join `ServeRefreshTests` on its fake clock.
- Supervisor rows (V26-4235's backfill, V26-4135, V26-4260's pass) are one `lead-run --once` each on fixtures their classes
  already build; no class is added that builds its own, and none is marked `run_serially`.
- `lead-init`, doctor, base-switch and ledger rows join the tests and classes named above, on their fixtures.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
2. The tracker edits above are made before `lead-setup`, V26-4259 to V26-4261 are filed, and
   the delivery base is asked at setup.
3. The wave's candidate, carrying this epic and epic 4, is cut, applied here, and promoted on the same commit (program
   decision 4).
4. After the release is applied, setting `parkedRefreshSeconds` or `createFields` in this repository's configuration,
   and pointing the binding's `ready` and `merge` at the shipped GitHub adapter so the queue's merges share the budget,
   is a follow-up the lead files at close if it judges it worth doing.

## Risks

- **The budget sees what the forge says, not what it counts.** GitHub keeps separate REST and GraphQL budgets, and `gh`
  mostly spends GraphQL; the budget keeps one account's calls together and takes the published REST numbers, which is
  conservative. A call made outside run-delivery (a person's `gh`, this repository's own binding steps until handoff 4)
  isn't counted, but its 429 still backs everyone off once a counted call sees one.
- **A held caller is a no-verdict.** An adapter held past its wait exits 75, which epic 2's queue retries and then puts
  back as `forge_unavailable`. A long backoff therefore slows merges rather than failing them, which is the intent; a
  backoff that never lifts shows on doctor's row and the forge source's stale reason.
- **The cache holds pull-request text on disk.** It sits in the machine directory, mode 0600, per account, for at most
  ten times its age. A deployment that can't keep that sets `--cache-seconds 0`.
- **Bitbucket shares only within a day.** Deliveries begun on different days keep their own listing; the budget still
  bounds them.
- **Parking reads "Needs you" as it stands.** An item the lead must act on but marked `who: operator` would park a
  delivery wrongly; any journal entry unparks it, and the interval's ceiling is the binding's. Epic 3's stall rules and
  epic 7's waits read the same items.
- **A held follow-up holds its entry's comment.** The decision's tracker comment waits for the follow-up's key. The
  record holds the decision regardless, and "Needs you" says what files it.
- **`lead-init` now journals `lane.assigned`.** A reader that took an early `lane.assigned` to mean the lead assigned a
  story after setup (the line map's history, a lane-moved-off check) now sees one at init. The lane greps every reader
  of the kind; the cleanup check reads only assignments after a merge, which init's precede.
- **Lane 2 is the longest.** Four stories in turn share `Supervisor.one_pass`. If V26-4260's review does
  not converge, it splits from V26-4235's pass step by a plan change, after V26-4235 merges.
