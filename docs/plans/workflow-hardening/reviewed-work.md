---
title: Keep reviewed work and ownership without hand-work - Plan
type: feat
date: 2026-12-17
topic: reviewed-work
reviewSlug: workflow-hardening-reviewed-work
execution: code
status: approved
approved: 2026-12-17
---

# Keep reviewed work and ownership without hand-work - Plan

## Goal

A lane's aligned review, and the ownership it was judged by, survive the moves a running delivery makes, and the lead
coordinates lanes by command rather than by hand:

- a lane whose claims a landing carried, or the lead regranted, to a newer base commit still reduces its aligned round,
  merges the base and hands off with the review carried, and a regranted claim whose own lines changed is still
  refused;
- after an authorized base merge, only the story's own changes and its conflict resolutions count as its changes;
- a story whose only extra hunks after a base merge are the provenance lock's recomputed digests carries its review;
- the lead changes a running story's dependencies with `lead-plan change`, and a lane waits for its region grants with
  `claims-check --wait`;
- the lead queues an assignment to fire when its blocker merges, the views say so, and Needs you lists a story that is
  ready to start or whose blocker closed unmerged;
- a story reviewed on a peer seat can have its base merge authorized on the lead's seat, because a partition carries
  the review artifacts its entries name;
- the review journal refuses a duplicate lens return, and the review projection counts a closure once;
- a hand-off names only checks the lane ran.

This is epic 4 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4250.
Its stories are V26-4192, V26-4241, V26-4185, V26-3928, V26-4227, V26-4193, V26-4194, V26-3596, V26-3599 and
V26-4157. Pins V26-4183, V26-3467 and V26-3468 ride with V26-4185; V26-3597 and V26-3598 with V26-3596; V26-3658 and
V26-3560 with V26-4194. V26-4159 closes as a duplicate of V26-4157, and thirteen pins close as obsolete (see Tracker
changes before setup).

## How it works today

Read from main at `aa879842` (the program plan and the wave 1 epic plans on `faf58bc3`, linear-v4.12.0 applied).
Epic 2 (queue verdicts) lands first, in wave 1; nothing it changes is read below except where named. Functions are
named by file; line numbers are left out because they move.

**Ownership at review and hand-off (V26-4192, V26-4241).**

- `review_reduce` and `review_prepare` in `skills/run-delivery/scripts/run_delivery.py` call `check_candidate_ownership`
  with `git merge-base c.base_ref <candidate>`. Neither fetches, so `c.base_ref` (`<remote>/<base>`) is whatever the
  checkout last fetched. `handoff` fetches first and uses the same merge base. `claims_check` fetches, then does the
  same.
- `check_candidate_ownership` calls `candidate_ownership`, which, with `laneRegions`, asks
  `region_ownership.problems` (in `skills/orchestrate-work/scripts/region_ownership.py`) for each changed path. It
  calls `check_change` and `change_report`, which map each claim to the merge base with `mapped`.
- `mapped(repo, claim, base)` maps forward only. A claim whose `baseHead` is ahead of `base` (a descendant of it) holds
  as recorded only when its file is unchanged between them (`unchanged_since`); otherwise it raises
  `ChangedSinceError`: "the file changed since `<base>` in ... Regrant it at `<base>`". `ForkTests` in
  `tests/test_region_claims.py` pins those words.
- A landing (`settle_landings`, `region_ownership.settle`) keeps another lane's claim where it maps to the merge
  commit, at its original `baseHead`, and marks it for regrant where it doesn't. It carries only the landing lane's own
  claims, absorbing the landed hunks inside them (`carried`, `absorb`), re-anchors each at the merge commit, and
  journals `ownership.carried` with `was` (the old anchor), `from` (the old span), `to` and `base.head` (the merge
  commit). `LandingTests.test_a_landing_releases_its_story_s_claim_carries_its_lane_s_and_flags_the_rest` pins this. So
  when a lane's earlier story lands inside the lane's claim, the claim moves ahead of the fork of the lane's in-flight
  story, and its lines there hold the landed change, so they differ from the fork's.
- A claim lands ahead of a lane's fork with identical lines only through `lead-own --carry` (`change_carry` and
  `carry_span`), `lead-own --carve` or a regrant at the base head.
- Any of these leaves a lane's claim ahead of its reviewed head's merge base. When the claimed file changed anywhere
  between them, the lane's `review-reduce` refuses `writer_not_owned`, so it has no aligned round, and `base-merge`
  (which needs one) refuses too. That is V26-4192's first two bullets.
- V26-4192's third bullet, the hand-off after a base merge, is delivered: `check_base_merge_delta` falls back, for a
  claim granted after the pre-merge base, to mapping it at the merged-in base alone (`d524684e`). Its refusals are
  pinned in `test_a_merge_authorized_after_it_was_made_and_lines_granted_at_its_base_hand_off`.
- After an authorized base merge, the merge base that `review_reduce` reads is the merged-in base only when
  `c.base_ref` has been fetched past it. A lane that merged the base commit the lead printed, without its own fetch
  since, reads an older merge base, and the diff from it holds every file the merge brought in. That is the one path
  in the code that gives V26-4241's symptom (files of another epic, which reached the base after the lane last
  fetched, refused as the story's).

**The carry across a base merge (V26-4185, V26-4183, V26-3467, V26-3468).**

- `verify_base_merge` walks the first-parent history after the reviewed head; for each authorized merge it calls
  `check_base_merge_delta(c, state, lane, prior, merge, old_base, new_base)`, which requires `old_base..prior` and
  `new_base..merge` to have the same paths, modes, statuses and `--unified=0` hunks (`delta_entries`, `delta_hunks`).
- This repository's binding declares `provenance.lock.json` as a regenerable path and as a listing
  (`regenerable.listings`, argv `scripts/update-provenance.py --list-outputs`). Each listed output is one file with its
  own `sha256` line. When the base changes, on other lines, an output file the story also changed, that output's
  digest line differs in value (`-A0 +A1` before the merge, `-A_base +A_both` after), so the hunks differ and the carry
  is refused. A base that changes only other output files leaves the story's digest hunk the same, and carries today.
- `listing_reader` and `Runner.listed_outputs` (the queue's) read a listing's outputs at any commit.
- `base_merge_tokens` parses trailers with `git -c trailer.separators=: interpret-trailers` since `507d8fb3`.
  `test_authorized_base_merge_carries_the_review_at_hand_off` sets `trailer.separators` to `=` in the lane checkout
  and hands off with the carry; it accepts in the lead checkout, where the option is unset (V26-3468's second half).
- `accept_named` journals `handoff.checked` with the note "review captured at `<from>` and carried to `<head>`"; the
  carry fixture asserts the hand-off's `carry` facts but not that note (V26-3467).
- `lead_authorize_base_merge --merge` with two `--base` refuses "--merge names one merge"; pinned. `granted_lines`
  takes only claims whose `baseHead` is on `c.base_ref`; nothing pins the refusal of one anchored off it (V26-4183's
  second half).

**Named checks at hand-off (V26-3928).** `handoff` takes `--checks`, the checks the lane ran, and its body shows
each as recorded or "named only" (`checks_recorded`). A named-only check is not refused. At acceptance,
`applies_lines` says "no record in the hand-off, so it runs", and the queue runs it.

**Plan dependencies and claim waits (V26-4193).**

- `lead_plan`'s `change` takes `--after` only with `--kind added` for a new story (`takes` table). An existing story's
  `after`, in the delivery file and in the record's `planned` entry, has no command.
- `plan_view`, which drift detection compares, holds criteria, covers and lenses, not `after`, so a hand edit of
  `after` records no change at all.
- `claims_check` answers once and exits 1 while anything needs a claim.

**Assignment (V26-4227).**

- `lead_assign` checks the plan and readiness, grants `--grant` paths (`grant_named`), patches the lanes, planned and
  queue rows (`patch_from`), rebuilds the plan, prints warnings, journals one `lane.assigned` per story and prints the
  assignment message. It has no deferred form.
- The supervisor's `Supervisor.one_pass` runs named steps (`reconcile`, `regions`, ... `needs`, `render`); a step's
  seat rule is `SHARED_STEPS` (`step_runs`).
- `waits` in `skills/orchestrate-work/scripts/delivery_state.py` gives a planned story waiting on an unlanded `after`
  key the cause `order`. `needs_you` in `run_delivery.py` builds the lead's Needs you items, each with a `kind`.
- `wait_for_lead` wakes on `WAIT_KINDS`; `lane.assigned` is not one. Lanes have no wait of their own: the lead relays
  each assignment message.
- There is no queue stage or kind for a candidate withdrawn without merging. A story leaves a delivery unmerged by
  `lead-plan change --kind removed` (refused once it is queued) or by its tracker item closing.

**A peer seat's review (V26-4194, V26-3658, V26-3560).**

- `skills/orchestrate-work/scripts/collab.py`: `commit_partition` commits `partition.json` and `journal.jsonl` only;
  `read_partition` reads those two blobs; `ingest` appends each peer entry with `_append_journal_locked`.
- `capture-review` (delivery_state) writes `review-artifacts/<digest>.json` beside the record and journals
  `review.recorded` naming the digest. A peer's `review.recorded` reaches the lead's record; its file does not.
- `append_journal` for `base.merge.authorized` calls `aligned_capture`, which reads the artifact through
  `_read_review_file`. On the lead's seat that file is missing, so `lead-authorize-base-merge` fails with
  `review_artifact_invalid: review artifact is not a regular file`. `base_merge_evidence` (read by `lead-accept`)
  reads it the same way.
- `accept_named` reads the lane's gates, in-app and review evidence from the lane's checkout, and refuses ("no
  checkout at ...") when it isn't on this machine. A lane's hand-offs are accepted by the seat holding the lane's
  scope (`require_scope(c, "lane:<lane>")`).
- `accepted_brief` reads round 1's `requested` from the handed meta, never through `latest_lenses`, since `79bd96e2`;
  no test withdraws an on-request lens after round 1 and accepts (V26-3658). `accept_named`'s carry branch guards a
  queue row with no `candidate.handed` entry (`carry = ... if hand else {}`); no row reaches it (V26-3560).

**The review journal (V26-3596 to V26-3599).**

- `journal_returns` journals each matching lens result once as `review.lens.returned`; the supervisor's pass
  (`journal_lens_returns`) and `review_reduce` both call it, reading what is journaled before writing. Two callers at
  once can both write. `append_journal` checks a lane's kinds (`LANE_REVIEW_KINDS`) but not duplicates.
- `test_the_runner_never_writes_a_review_round` in `tests/test_orchestration_state.py` refuses only `review.round`
  from the runner; `review.started` and `review.lens.returned` are in `LANE_REVIEW_KINDS` and unpinned (V26-3597).
- `review_prepare` raises "journal review.started failed" on any refusal except `writer_generation_mismatch`, before
  it writes the meta; no test reaches it (V26-3598).
- `Supervisor.honour_signal` runs at each pass step (pinned in `tests/test_run_delivery_peers.py`,
  `test_a_signal_whose_raise_was_lost_stops_the_pass_at_its_next_step`) and in the between-pass wait loop inside
  `Supervisor.run`, which no test reaches (V26-3599).

**The review projection (V26-4157, V26-4159).** `round_detail` in `skills/delivery-views/scripts/review_projection.py`
appends a settled note for every `resolvedFindings` entry, and sets the finding's state again, even when the same lens
already closed it in an earlier round and nothing raised it since. `fit_plan_review` and the page then count that
closure twice. Both items name this one function (one from the plan-review projection, one from the line map's).

Notes in `docs/solutions/` that bear on this work: `best-practices/granting-line-spans-in-shared-files-2026-11-19.md`
(spans and the registry-pinned tests a new kind touches) and
`integration-issues/carry-a-new-journal-id-field-by-origin-2026-12-09.md` (a new journal-id link is carried by origin;
V26-4227's `lane.assigned` answers use the existing `answers` link, which already is).

## Scope

**V26-4192: reduce and carry a review across a landing's carry or a regrant.** The ownership check at review maps a
lane's claim back from a newer base commit to the reviewed head's merge base when the claimed lines read the same at
both, and judges a claim a landing carried at its anchor before the carry for a head forked before the landing; a
claim whose own lines changed otherwise is still refused.

**V26-4241: count only the story's own changes after an authorized base merge.** The ownership base after an authorized
merge is the merged-in base, read from the record and the head's history, never from a stale remote-tracking ref; a
resolution in an unowned file is refused, naming the file and the merge.

**V26-4185: a provenance lock whose only extra hunks are recomputed digests carries.** With pins V26-4183 (the
off-base claim in `granted_lines`), V26-3467 (the acceptance note's two heads) and V26-3468 (acceptance with
`trailer.separators` set).

**V26-3928: a hand-off names only checks the lane ran.**

**V26-4227: queue an assignment to fire when its blocker merges, and list stories ready to start.**

**V26-4193: change a running story's dependencies, and wait for region grants.**

**V26-4194: carry review artifacts with a partition, so a base merge is authorized on any seat.** With pins V26-3658
and V26-3560 in `lead-accept`.

**V26-3596: refuse a duplicate lens return.** With pins V26-3597 and V26-3598.

**V26-3599: honour a lost signal between passes.**

**V26-4157: count a closure once in the review projection.**

## Decisions recorded here

From the program plan:

1. **Candidate first** (program decision 4). This epic adds journal kinds and fields, so its wave goes out as a
   candidate before its final.
2. **The base is asked at setup** (program decision 1).
3. **Overtaken pins close with their reason** (program decision 3).

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

4. **A claim maps back only where its lines read the same.** `mapped` gains a keyword `back`, default False. With
   `back=True`, a claim whose `baseHead` descends from the target base, on a file changed between them, is mapped from
   its anchor's blob to the target's by the same rules a forward map uses: `hunks` with both algorithms agreeing, a
   round trip, `refuse_ambiguous_shifts`, and the claimed lines identical at both. Where any check fails, the
   `ChangedSinceError` it raises today stands, words unchanged. `change_report`, `check_change`, `problems` and
   `foreign_spans` pass `back=True`; `carry_span`, `settle`, `owned_by`, `owner_words` and the queue's own reads keep
   the default. The queue is unaffected either way: its base is the newest commit, so no claim is ahead of it.
   `ForkTests`' rows call `mapped` with the default and stay as they are.
   A claim moved by a landing's carry is judged, for a head whose merge base precedes the carry's `base.head`, at its
   `was` anchor with its `from` span, read from the `ownership.carried` entry whose `path`, `to` and `base.head` match
   the claim's path, span and `baseHead` (repeated for a claim carried more than once). That pre-carry claim is then
   judged by the rules above. A new helper in `run_delivery.py`, `before_carries(c, state, regions, base)`, makes that
   substitution for `check_candidate_ownership`; the record keeps the carried claim as it is.
5. **V26-4192's third bullet is delivered.** `check_base_merge_delta`'s fallback for a claim granted after the
   pre-merge base (`d524684e`) carries the hand-off; this story proves it end to end with a landing and with a
   regrant, and changes `check_base_merge_delta` only if that proof fails.
6. **The ownership base after an authorized merge.** One function, `story_base(c, key, head)`, gives the base a
   story's change is judged from: the merge base of `c.base_ref` and `head`, unless `head`'s history holds a
   two-parent merge whose second parent a `base.merge.authorized` entry for `key` names. Then it is the newest such
   merged-in base that the merge base is an ancestor of. `review_prepare`, `review_reduce` (both of its reads) and
   `handoff` call it in place of their `merge-base`; `claims_check` takes it in V26-4193 (decision 13). No command
   gains a fetch. `lead-accept` keeps its own merge base, read after its fetch.
7. **A resolution outside the lane names its merge.** When `check_candidate_ownership` refuses a path that is in
   `merge_resolutions(M)` for an authorized merge `M` in the head's history, the refusal says "changed by the base
   merge `<M>`'s resolution" beside the path, and its `whole_file_requests` stay as today.
8. **The lock's digests.** In `check_base_merge_delta`, a path that the base binding names in
   `regenerable.listings` reads the same when (a) its listed outputs are the same set at `old_base` and `prior`, and
   the same set at `new_base` and `head` (the story adds and removes no output), and (b) its hunks match once every
   run of 64 lowercase hex digits is replaced by one placeholder. Outputs are read with `listing_reader` and
   `listed_outputs`, only for a listing path whose raw hunks differ, so an unchanged lock costs nothing. A story that
   adds or removes an output is compared on raw hunks, as today. Every other path is compared as today. The rule is
   written for listings, not for `provenance.lock.json` by name; in this repository that is the lock alone.
9. **A hand-off's named checks.** `handoff --checks` refuses an id with no record in the lane's records at all ("named
   only"), naming it and the command that records it; an id recorded at an older head is shown as today, and the
   queue decides whether it applies. The `always-run` note is unchanged.
10. **A queued assignment.**
    - `lead-assign KEYS --lane LANE --title T --after BLOCKER [--note N] [--grant PATH ...] [--force]` queues the
      assignment when BLOCKER is a story of the delivery with no merged queue row; it journals one `assignment.queued`
      per key (`{lane, title, after, note?, grants?}`) and assigns nothing. When BLOCKER has merged, it assigns at once,
      as today, and says so. `--after` with `--own-co-changed` is refused: that option commits the delivery file, which
      the supervisor never does. `--force` is read at queueing; readiness is not checked again when it fires.
    - `lead-assign KEY --withdraw` journals `assignment.withdrawn` for a pending one. A plain `lead-assign KEY` while
      one is pending assigns now, and its `lane.assigned` answers the queued entry, which ends it.
    - A new supervisor step, `assignments`, after `reconcile`, delivery-scoped in `SHARED_STEPS`, fires each pending
      assignment whose blocker has a `candidate.merged` entry. It resolves the blocker's merge commit with
      `merge_commit(c.root, c.base_ref, head)` from that entry's `head`, as `settle_landings` does, and while that
      returns None it waits and fires nothing. A merge the queue landed beside a commit from outside it carries
      `data.beside` on its `candidate.merged`; its landed commit is the first-parent commit on `c.base_ref` whose first
      parent is `beside[-1]` and whose tree equals `git merge-tree --write-tree beside[-1] head`, the test
      `landed_beside` used to accept it. `merge_commit` takes that as an optional `onto` argument, and both
      `settle_landings`, in its landing lookup and its later-merge probe, and this step pass
      `entry["data"].get("beside", [None])[-1]`, so a beside landing neither stalls a queued assignment nor stops the
      landing carry. Otherwise it runs the assignment through the same function
      `lead_assign` now calls, `assign_stories`, and journals `lane.assigned` answering the `assignment.queued`, with
      `data.base`, the merge commit. It writes the assignment message to the lead's files as
      `assignments/<KEY>.md`.
    - `lane.assigned` answering an `assignment.queued` is a wake kind for the lead: its words name the story, the lane,
      the blocker's merge commit and the message file to send. Lane sessions are not started (out of scope).
    - A stopped or re-queued blocker leaves the assignment pending. A blocker closed unmerged is one that leaves the
      delivery's stories, or whose tracker item the snapshot reads closed (a completed or canceled state type) while
      no merged queue row names it. Then Needs you lists one item, kind `assignmentStranded`, "KEY was to start on
      LANE when BLOCKER merged, and BLOCKER closed without merging", cleared by `lead-assign KEY` or `--withdraw`.
11. **What the views say.** `waits` gives a planned story with a pending assignment the cause `queued`, words "starts
    on LANE when BLOCKER merges", in place of `order` for that key. Needs you lists one item, kind `readyToStart`, not
    holding, "KEY is ready to start on LANE", for a planned story with no `lane.assigned` and no pending assignment,
    whose every `after` key has a merged row, and whose plan lane's row is idle or absent; it clears on assignment.
12. **A dependency change.** `lead-plan change --kind changed --subjects KEY --after [KEYS ...]`, with no
    `--criterion` and no `--text`, sets KEY's `after` in the delivery file and the record's `planned` entry, refuses a
    key that isn't a story of the delivery or a read sibling's, a cycle, and a story already merged, and records a
    `changed` change with `before` and `after` in words ("after FX-1", "not blocked"). It commits the delivery file as
    other plan changes do. The plan markdown's lane sentence is not rewritten; the plan chapter shows the change.
    `--kind changed` with `--criterion` keeps its meaning, and `--after` together with `--criterion` is refused.
13. **`claims-check --wait SECONDS`.** It polls every 2 seconds, fetching and reading the record each time, prints what
    is needed once and again only when it changes, and exits 0 as soon as nothing needs a claim, or 1 with the
    remaining requests when the time runs out, as one `claims-check` exits. It reads its base through `story_base`.
14. **A partition carries the review artifacts its entries name.**
    - `commit_partition` adds, beside `partition.json` and `journal.jsonl`, a `review-artifacts/` tree holding
      `<digest>.json` for each of the seat's own `review.recorded` entries whose file this record holds. The tip
      digest covers the names, so an unchanged set commits nothing.
    - `ingest`, before it appends a peer's `review.recorded`, writes the peer's blob to the local
      `review-artifacts/<digest>.json` when no file is there, through one new state-tool function that refuses a
      symlink and never overwrites. It does not check the digest: the readers already do, so a tampered artifact is
      refused as "damaged" exactly as a local one is. A missing blob doesn't hold the entry.
    - `_read_review_file`'s callers that read a captured artifact (`aligned_capture`, `base_merge_evidence` and the
      evidence readers) name a missing file as "review artifact `<digest>`, recorded by seat `<seat>`, hasn't reached
      this record; it arrives with that seat's next partition push", using the capture entry's origin. The code stays
      `review_artifact_invalid`.
    - A collab constant, `CARRIED_FILES`, lists what a partition carries beside its two files, and the guide's collab
      section lists it.
15. **Acceptance of a peer-reviewed story stays with the lane's seat.** A lane's gates and in-app evidence live in its
    checkout, on its machine, and the existing rule gives its acceptance to the seat holding its scope. This epic
    makes the review evidence readable on every seat; it doesn't move acceptance. V26-4194's acceptance criterion is
    rewritten to say so (Tracker changes before setup).
16. **A duplicate lens return.** `append_journal`, under its state lock, refuses a `review.lens.returned` whose
    subject, `round` and `lens` match one journaled after the subject's latest `review.started`, with the code
    `lens_return_duplicate`, writing nothing. `journal_returns` reads that code as already journaled and goes on; any
    other refusal stops it as today. `ingest` keeps appending through `_append_journal_locked`: a peer's entries were
    deduplicated on their own seat.
17. **The between-pass wait.** `Supervisor.run`'s inner wait loop becomes a method, `wait_between_passes(seconds)`,
    unchanged in behaviour, so a test drives it in-process beside the existing pass-step test.
18. **A closure counts once.** In `round_detail`, a `resolvedFindings` entry for `(lens, id)` whose state is already
    `resolved` from an earlier closure by the same lens, with no raise of it since, adds no settled note and changes no
    state, in both the plan and the native projection. A finding raised again and closed again counts again.
    V26-4159 is the same defect, found from the line map's side; it closes as a duplicate.
19. **Three lanes.** Lane 1 owns ownership and the carry (`region_ownership.py`, `story_base`, `check_base_merge_delta`,
    the hand-off's checks). Lane 2 owns coordination (`lead_assign`, `lead_plan`, `claims_check`, the supervisor's
    `assignments` step, `waits`, `needs_you`). Lane 3 owns the review record (`collab.py`, `append_journal`,
    `journal_returns`, `Supervisor.run`'s wait, `review_projection.py`). No function is edited by two lanes;
    `claims_check` waits for lane 1's `story_base` (V26-4193 is after V26-4241).

## Out of scope

- Moving a lane's acceptance to a seat that doesn't hold its scope, or carrying gate and in-app evidence between
  machines (decision 15).
- Starting lane sessions, or a lane-side wait (V26-4227 item 5; decision 10).
- Regenerable paths that are not listings (V26-4185 scope).
- Rewriting the plan markdown on a dependency change (decision 12).
- The queue's review gate and its carry across a clean sync, and the queue's listing judgement (epic 2, V26-4229 and
  V26-3608, delivered before this epic).
- Pushing stops and stalls to the lead, and every other view fact producer (epic 3). This epic adds two Needs you
  kinds and one wait cause through the functions that exist.
- Which checks a hand-off should run (epic 5, V26-4167): this epic only refuses a named check the lane never ran.

## Finish line

1. A lane's earlier story lands with a change inside the lane's claim, and the landing carries that claim to the merge
   commit; the lane's in-flight story, forked and reviewed before the landing, reduces that aligned round, runs
   `base-merge`, and hands off with the review carried. That row fails at `aa879842`. The same with the lead regranting
   the lane's claim at the base head after a base change outside it. A claim regranted ahead of the fork whose own
   lines changed since is refused at reduce with today's regrant words, and a carry whose claimed lines the merge
   changed is still refused, naming them.
2. A story whose lane merged an authorized base commit without fetching past it reduces with no grant for files only
   the merge brought; a resolution hunk in a file the lane doesn't own is refused, naming the file and the merge.
3. A lane that edits skill file A and its lock entry, merges a base that changed other lines of file A, and
   regenerates the lock, hands off with its review carried; that row is refused at `aa879842`. A story whose lock
   change adds or removes an output is refused, and so is a 64-hex value changed in a file that is not a listing. The
   carry fixture accepts with `trailer.separators` set to `=` in the lead checkout and asserts both heads in
   `handoff.checked`; a claim anchored off the delivery base is refused in `granted_lines`.
4. `handoff --checks` naming a check with no record is refused, naming it.
5. A story assigned `--after` a queued blocker is assigned by the supervisor on the blocker's merge, once, with the
   merge commit as `base`; the lead's wait wakes on it with the message file. The views show the pending assignment as
   waiting on the blocker. Another story's merge and a stopped and re-queued blocker leave it pending; a blocker removed
   from the plan, or canceled in the tracker with no merged row, gives one Needs you item. An unassigned story whose
   blockers all merged, on an idle lane, gives one `readyToStart` item, which clears on assignment; one whose blocker
   has not merged gives none.
6. `lead-plan change --kind changed --subjects KEY --after` records the before and after, and the record and live view
   show the new dependencies; `claims-check --wait` returns 0 once the lead's grant covers the last request, and 1 with
   the remaining requests when the time runs out.
7. Seat 2 captures a review; seat 1, after fetch and ingest, holds the artifact byte for byte and journals
   `base.merge.authorized` for that story. A `review.recorded` whose artifact never arrived is refused naming its seat
   and digest; a tampered one is refused as damaged. The two-machine delivery test's records hold each other's
   artifacts once converged.
8. A second `review.lens.returned` for one subject, round and lens after the latest start is refused and journals
   nothing; `review-reduce` after the supervisor journaled the return succeeds. The runner is refused all three lane
   review kinds. `review-prepare` writes no meta when its `review.started` journal is refused for another reason.
9. A recorded signal is honoured in the between-pass wait.
10. `round_detail` counts a closure repeated by the same lens once, in both projections.
11. Every new kind, field, code and wait cause is in the registry, the schemas, the guide and the words tables, and
    every journal-kinds and Needs you pin passes.
12. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4192, V26-4241, V26-4185, V26-3928 | `skills/orchestrate-work/scripts/region_ownership.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`, `tests/test_region_claims.py`, `tests/test_run_delivery.py`, `tests/test_lead_assign_owns.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4227, V26-4193 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `skills/delivery-views/assets/line-map.js`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_waits.py`, `tests/test_lead_wait.py`, `tests/test_lead_plan_changes.py`, `tests/test_region_claims.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/delivery_views_page/`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 3 | V26-4194, V26-3596, V26-3599, V26-4157 | `skills/orchestrate-work/scripts/collab.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/delivery-views/scripts/review_projection.py`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `tests/test_collab_partitions.py`, `tests/test_collab_two_machines.py`, `tests/test_orchestration_state.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_peers.py`, `tests/test_delivery_views_review_projection.py`, `catalog.json`, `profiles/`, `provenance.lock.json` |

Every path exists at `aa879842`. No new module, script or test module is added, so no catalogue entry, registry list
or lock output is added by hand. Shared files are split by function under Shared resources.

## Stories

### V26-4192. Reduce and carry a lane's review when a landing or a regrant moves its claims to a newer base

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/region_ownership.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_region_claims.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 4 and 5.

- `mapped(repo, claim, base, *, back=False)`: with `back`, the descendant-anchor case on a changed file maps by blob
  diff, under the forward map's checks; a failure raises the `ChangedSinceError` it raises today.
- `change_report` passes `back=True` for the lane's own claims and through `foreign_spans` for the others; `check_change`
  and `problems` pass it on. Nothing else changes its call.
- `before_carries(c, state, regions, base)` beside `check_candidate_ownership`, which calls it: each claim not on
  `base`'s history that an `ownership.carried` entry moved, with the entry's `base.head` not an ancestor of `base`, is
  judged as its `was` anchor and `from` span.
- The guide's region-claims paragraph says a claim carried or regranted ahead of a lane's fork holds there while its
  own lines read the same, and that a claim a landing carried is judged before the carry for a head forked before it.

**Test scenarios.**

- In `ForkTests` (in-process, on its `Repo`): `mapped(..., back=True)` of a claim ahead of the fork on a file changed
  outside the claim maps to the shifted span; an insertion above the claim shifts it; the existing rows with the
  default stay green unchanged.
- In `ForkTests`: `mapped(..., back=True)` of a claim whose claimed lines changed, and of a claim beside repeated
  lines that make the shift ambiguous (built like the forward rows that reach `refuse_ambiguous_shifts`), each raise
  `ChangedSinceError`; both rows assert the exact text the existing row asserts: `assertIn` "Regrant it at <fork>" and
  `assertNotIn` "against the current base".
- In `LandingTests`, on its fixture: lane-1's earlier story lands with a change inside lane-1's claim, and the landing
  carries the claim to the merge commit; lane-1's in-flight story, forked and reviewed before the landing, reduces its
  aligned round (no `writer_not_owned`), runs `base-merge`, and its hand-off carries the review. This row fails at
  `aa879842`, where the carried claim is ahead of the fork on a changed file. On the same fixture: (a) the in-flight
  story also edits one line outside the claim's `from` span but inside its carried `to` span at the fork's
  coordinates, and `review-reduce` refuses `writer_not_owned` naming that line; (b) a story of the lane forked after the
  landing edits a line the landing added inside the carried claim, and it reduces with no `writer_not_owned`.
- In `tests/test_run_delivery.py`, one test beside `test_authorized_base_merge_carries_the_review_at_hand_off`, on
  `assigned_fixture`: the lead regrants the lane's claim at the base head after an upstream line above it; the lane
  reduces, `base-merge`s and hands off with `carry` from the reviewed head. In the same method, a base change inside
  the claimed lines followed by a regrant leaves the lane's reduce refused, naming the claim and "Regrant it at".

### V26-4241. Count only a story's own changes and its resolutions after an authorized base merge

Lane 1, tier 1, after V26-4192. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 6 and 7. `story_base(c, key, head)` beside `check_candidate_ownership`, reading the record's
`base.merge.authorized` entries for `key` and the head's first-parent history; `review_prepare`, `review_reduce` and
`handoff` call it. `check_candidate_ownership` takes the head's authorized merges' resolutions (`merge_resolutions`) to
word a refused path. The run-delivery skill page's `review-reduce` row says what the change is judged from.

**Test scenarios.** In `tests/test_run_delivery.py`, on the fixture
`test_a_merge_authorized_after_it_was_made_and_lines_granted_at_its_base_hand_off` builds, as a new test method:

- The base gains a file no lane owns after the lane's fork; the lead authorizes the base head; the lane merges that
  commit from a checkout whose `origin/<base>` is reset to the fork (no fetch since); `review-reduce` of a round at the
  merge passes with no grant.
- A merge whose resolution edits a file the lane doesn't own: `review-reduce` refuses `writer_not_owned`, naming the
  file and "the base merge `<M>`'s resolution".
- With no authorized merge in the history, the base is the merge base, as today: an existing reduce row is unchanged.
- The lane merges a base commit the lead did not authorize: `review-reduce` refuses `writer_not_owned` on a file only
  that merge brought.
- The lead authorizes the same commit for another story of the delivery: the lane's reduce is refused the same way.

### V26-4185. Carry a reviewed story across a base merge when its lock differs only in recomputed digests

Lane 1, tier 1, after V26-4241. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/`
and `provenance.lock.json`.

**Design.** Decision 8, in `check_base_merge_delta`: for a differing path in the base binding's
`regenerable.listings`, read its outputs at the four commits through `listing_reader`; when the story adds and removes
none, compare the hunks with 64-hex runs masked. A pure helper, `digests_masked(hunk)`, does the masking. The guide's
base-merge paragraph says a listing's recomputed digests don't break a carry.

**Pins this story carries.**

- V26-4183: in `test_a_merge_authorized_after_it_was_made_and_lines_granted_at_its_base_hand_off`, a region claim
  whose `baseHead` is a commit off the delivery base (granted with `lead-own --region --base <that commit>` if it takes
  one, else patched into `laneRegions` by the state tool as the lead), covering the lines changed after the merge: the
  hand-off is refused with "outside any region the lead granted". The fixture keeps the claim's file unchanged from
  `old_base` to the off-base commit, so `check_base_merge_delta` doesn't refuse first with "does not map across the
  base merge".
- V26-3467: in `test_authorized_base_merge_carries_the_review_at_hand_off`, after `lead-accept`, the `handoff.checked`
  note reads "review captured at `<reviewed>` and carried to `<head>`".
- V26-3468: the same test sets `trailer.separators` to `=` in the lead checkout before `lead-accept`, which accepts.

**Test scenarios.** In `tests/test_run_delivery.py`, on `assigned_fixture`, with a fixture listing whose argv lists
outputs from a small lock file and whose regenerator writes each output's sha256, as the binding's own listing does:

- The lane edits file A and refreshes the lock; the base changes other lines of file A, which the lane doesn't touch;
  the lane merges the authorized base and regenerates. The regenerated lock's A digest differs only in value, and the
  hand-off carries the review. This row is refused at `aa879842`, which is the test-first red.
- A control: the base changes only file B; the hand-off carries, as it already does at `aa879842`.
- The lane's lock change adds an output: the carry is refused, naming the lock.
- The lane's lock change also edits a non-digest field after the merge: refused.
- A file that is not a listing (a test fixture holding one 64-hex value) has its value changed in the merge's
  resolution: the hand-off refuses the carry, naming that file, while the lock's masked digests in the same merge are
  accepted.
- An unchanged lock reads no listing (the fixture's listing argv records its calls).

### V26-3928. Refuse a hand-off that names a check it never ran

Lane 1, tier 1, after V26-4185. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 9, in `handoff`, after `check_ids`: each `--checks` id with no record in the lane's records is
refused in one message naming every such id and the command that records a check. The skill page's `handoff` row says
`--checks` names checks the lane ran.

**Test scenarios.** Beside the test that shows "named only" today (the one asserting `"other named only\n"`): that row
becomes a refusal for two unrecorded ids, naming both and the command that records a check; a check recorded at an
older head hands off and is shown with its head, as today.

### V26-4227. Queue a story's assignment to start when its blocker merges

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `skills/delivery-views/assets/line-map.js`,
`tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_waits.py`, `tests/test_lead_wait.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/delivery_views_page/`, `catalog.json`, `profiles/` and `provenance.lock.json`, and a region grant from lane 1
on `merge_commit` in `skills/orchestrate-work/scripts/region_ownership.py` and on `LandingTests` in
`tests/test_region_claims.py`.

**Design.** Decisions 10 and 11.

- `lead_assign` splits into argument handling and `assign_stories(c, keys, lane, title, note, grants, force, *,
  answers=None, base=None) -> str`, which does what `lead_assign` does after its checks and returns the message.
  `lead_assign` gains `--after` and `--withdraw` and prints the message as today.
- `pending_assignments(doc)` in `delivery_state.py`, pure: each `assignment.queued` not answered by a `lane.assigned`
  or ended by an `assignment.withdrawn` for its subject. `waits` and the supervisor step read it.
- The `assignments` step in `Supervisor.one_pass`'s tuple, after `reconcile`; `SHARED_STEPS` names it `delivery`.
  `stranded_assignments(c, doc)` gives the closed-unmerged ones, read from the delivery's stories and the tracker
  snapshot `story_readiness` already reads.
- `needs_you` gains the `readyToStart` and `assignmentStranded` items. `wait_for_lead`'s wake rule takes a
  `lane.assigned` that answers an `assignment.queued`; `wake_words` words it.
- The line map's waiting words learn the `queued` cause, if it words causes itself (the lane checks
  `line-map.js`; where it shows `waits`' own words, nothing changes there).

**Extension pins this story owns.** New kinds `assignment.queued` and `assignment.withdrawn` (lead-written,
`messaging: null`, a row each in the guide's kinds table, vectors for each bracket); `lane.assigned` gains `base?` and
may answer `assignment.queued`; `tests/test_journal_shape.py` gains `lead_assign`'s and the step's writes. The wait
cause `queued`, the Needs you kinds `readyToStart` and `assignmentStranded`, and the wake, in every table and pin that
lists causes, Needs you kinds or wake kinds (search the tests for the existing `order` cause and `healthRunning` kind to
find them).

**Test scenarios.** In `tests/test_run_delivery_supervisor.py`, on the class whose fixture already merges a candidate
through the supervisor's pass; `waits` rows in `tests/test_waits.py`; the wake row in `tests/test_lead_wait.py`.

- A pending assignment, then the blocker's `candidate.merged`: one pass assigns it, one `lane.assigned` answering the
  queued entry with `base` the merge commit, the message file written; a second pass assigns nothing more.
- A story other than the blocker merges while the assignment is pending: the pass assigns nothing, and the assignment
  stays pending.
- The blocker's `candidate.merged` journalled before `c.base_ref` holds its merge commit: the pass assigns nothing and
  the assignment stays pending; once the base holds it, the next pass assigns it with `base` the merge commit.
- The blocker merges beside two base commits from outside the queue (`candidate.merged` with two `beside` entries,
  so `beside[0]` and `beside[-1]` differ): one pass assigns it with `base` the landed commit. This row fails at the
  current base, where `merge_commit` returns None for good. On the same fixture, the beside `candidate.merged`
  journalled while `c.base_ref` holds the outside commits but not the landing: the pass assigns nothing; once the base
  holds the landing, the next pass assigns it with `base` the landed commit, not `beside[-1]`.
- In `LandingTests`: a story that lands beside two base commits settles, and its lane's claim carries to the landed
  commit. This row fails at the current base, where `settle_landings` never advances past that merge.
- The blocker stopped, then re-queued: still pending. The blocker removed from the plan: one `assignmentStranded` item;
  `--withdraw` clears it.
- The tracker snapshot `story_readiness` reads shows the blocker canceled (a completed or canceled state type) with no
  merged row: one `assignmentStranded` item, which a plain `lead-assign KEY` clears. Its mirror: a completed blocker
  with a merged row gives no item.
- `lead-assign --after` a blocker already merged assigns at once; `--after` with `--own-co-changed` is refused;
  `--after` a key that isn't a story is refused.
- A plain `lead-assign` while one is pending assigns, and the step then does nothing for it.
- `waits`: a planned story with a pending assignment waits `queued` with its words, not `order`.
- No pending assignment, blockers merged, lane idle: one `readyToStart`; it clears on assignment; a busy lane gives
  none.
- An unassigned story on an idle lane whose `after` blocker has no merged row: no `readyToStart` item.
- The lead's wait wakes on the fired `lane.assigned`, naming the message file.
- Page: a story waiting `queued` shows "starts on LANE when BLOCKER merges".

### V26-4193. Let the lead change a running story's dependencies, and let a lane wait for its region grants

Lane 2, tier 1, after V26-4227 and V26-4241. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/config.md`, `tests/test_lead_plan_changes.py`,
`tests/test_region_claims.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 12 and 13. `lead_plan`'s `takes` table lets `--after` ride `--kind changed`; a branch beside the
lenses branch handles it and patches the planned entry through `patch_from`. `claims_check` takes its base from
`story_base` and gains `--wait`, with the clock and sleep as module seams the test can drive. The skill page's
`lead-plan` and `claims-check` rows say both.

**Test scenarios.**

- In `tests/test_lead_plan_changes.py`, on its fixture: a story's `after` moves from one story to none; the change is
  recorded with before "after FX-2" and after "not blocked", the delivery file and the record's planned entry show it,
  and the plan chapter lists the change. A story's `after` moves from none to a key it did not have ("not blocked" to
  "after FX-3"); the delivery file, the planned entry and the recorded words show it. A cycle, an unknown key,
  `--after` with `--criterion`, and `--after` on a story with a merged queue row are refused.
- In `ClaimsCheckTests`: `claims-check --wait 60` in a background process while the test grants the missing span once
  the process has printed its request; it exits 0 within the wait. `claims-check --wait 1` with nothing granted exits 1
  naming the request.

### V26-4194. Carry a peer seat's review artifacts with its partition, so any seat can authorize its base merge

Lane 3, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/collab.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `tests/test_collab_partitions.py`, `tests/test_collab_two_machines.py`,
`tests/test_run_delivery.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 14 and 15.

- `collab.CARRIED_FILES`; `commit_partition` builds the `review-artifacts` subtree with `git mktree`; `read_partition`
  returns the blob names it carries; `ingest` reads each needed blob with `_blobs` and writes it through a new
  `delivery_state.store_carried_review_artifact(directory, digest, raw)` before appending the entry.
- `aligned_capture` and the other readers of a captured artifact name a missing one by seat and digest.
- The guide's collab section lists what a partition carries; the orchestrate-work skill page's `capture-review`
  paragraph says a peer's artifact arrives with its partition.

**Pins this story carries.**

- V26-3658: in `tests/test_run_delivery.py`, on the fixture of `test_a_chosen_lens_no_longer_declared_is_refused_by_name`:
  a story whose round 1 ran an on-request lens from the brief, aligned and handed off; the lens is then withdrawn from
  the configuration; `lead-accept` accepts and prints the lens's origin from round 1's meta. The row fails if
  `accepted_brief` reads through `latest_lenses`.
- V26-3560: in `tests/test_run_delivery.py`, a queue row patched in by the lead with no `candidate.handed` entry and
  evidence at another head: `lead-accept` refuses "the latest captured review evidence is not for the handed head" and
  raises no error.

**Test scenarios.** In `ExchangeTests` (`tests/test_collab_partitions.py`), on its shared fixture:

- Seat 2 captures a review for a subject on its lane, pushes; seat 1 fetches and ingests: seat 1's
  `review-artifacts/<digest>.json` equals seat 2's bytes, and seat 1 journals `base.merge.authorized` for the subject
  as the lead (which runs `aligned_capture`).
- A partition commit made without the blob: seat 1 ingests the entry; the authorization is refused naming seat 2 and
  the digest, not "not a regular file".
- A blob whose bytes don't match its digest: the authorization is refused as damaged.
- A second ingest writes nothing; a seat with nothing captured commits no `review-artifacts` tree.
- In `tests/test_collab_two_machines.py`, after "a's queue merged b's candidate" converges: a's record holds FX-3's
  captured artifact, byte for byte as b's. No step or process is added.

### V26-3596. Refuse a second return of the same lens for one round

Lane 3, tier 1, after V26-4194. Test-first. Files: `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_orchestration_state.py`, `tests/test_run_delivery.py`, `catalog.json`, `profiles/` and
`provenance.lock.json`.

**Design.** Decision 16, in `append_journal` and `journal_returns`. The guide's refusal codes name
`lens_return_duplicate`.

**Pins this story carries.**

- V26-3597: `test_the_runner_never_writes_a_review_round` also refuses `review.started` and `review.lens.returned`
  from the runner, `kind_not_owned`, journaling nothing.
- V26-3598: in `tests/test_run_delivery.py`, beside the review-prepare rows: a story whose record row names another
  lane, so the state tool refuses `review.started` with `writer_not_owned`; `review-prepare` stops with "journal
  review.started failed", and neither `round-1.meta.json` nor a `prepares` log entry is written.

**Test scenarios.** In `tests/test_orchestration_state.py`: a start, a return of lens A, a second return of lens A for
the same round: refused, journal bytes unchanged; a return of lens B: journaled; after a new `review.started` for the
same round (a restart), lens A again: journaled; after a new `review.started` of the next round, lens A again:
journaled; a return of lens A in round 1 for a second subject: journaled. In `tests/test_run_delivery.py`, on an
existing review fixture: the supervisor's pass journals the return, then `review-reduce` succeeds and journals no
second one.

### V26-3599. Honour a recorded signal in the supervisor's wait between passes

Lane 3, tier 1, after V26-3596. Characterization-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_run_delivery_peers.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 17. First pin the pass-step behaviour as it stands (the existing test); then move the wait loop to
`wait_between_passes` with no change in behaviour.

**Test scenarios.** In the class holding `test_a_signal_whose_raise_was_lost_stops_the_pass_at_its_next_step`, on its
`supervisor` helper: a signal whose raise was lost before the wait ends the wait with `128 + SIGTERM` and the status
names the signal; with no signal recorded, a short wait returns at its deadline with `stop_asked` false.

### V26-4157. Count a closure once when the same lens closes a finding again

Lane 3, tier 1, after V26-3599. Test-first. Files: `skills/delivery-views/scripts/review_projection.py`,
`tests/test_delivery_views_review_projection.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 18, in `round_detail`, keyed by `(lens, id)` with the round of its last raise.

**Test scenarios.** In `tests/test_delivery_views_review_projection.py`, in-process: round 1 raises F, round 2 closes
it, round 3 lists the closure again: round 3 has no settled note for F, in the native and the plan projection
(`commits` given), and `fit_plan_review`'s closure count is 1. F raised again in round 3 and closed in round 4: round
4's note stands. Another lens closing F's id: settled as today, F's own state unchanged.

### V26-4326. Check that both sides' changes survive a hand-resolved merge conflict

Lane 1, tier 1, not blocked; added after approval, on the operator's 2026-12-19 ruling. Test-first. Files:
`skills/run-delivery/scripts/run_delivery.py` (a region grant on `lead-integrate merged` and `base-merge`'s finish),
`skills/run-delivery/SKILL.md` (a region grant on their rows), and a new test module, `tests/test_merge_check.py`.

**Design.** For each conflicted path, the check reads the merge base, `HEAD` and `MERGE_HEAD` from `git merge-base HEAD
MERGE_HEAD`, never git's index stages, which `git add` empties. Every inserted or replaced hunk of each side, against
the merge base, must appear verbatim in the resolved file; a hunk the other side's addition sits inside is set aside
once that addition is taken out. For a Python file it also parses the result and names every test defined more than
once. `lead-integrate merged --conflict PATH` and the lane's `base-merge` finish run it before recording the merge and
refuse while anything is missing, unless the lead names the hunk with `--keep PATH:LINE --why TEXT`, which is journalled
with the merge. `merge-check` runs it alone, during a conflicted merge, and writes nothing.

**Test scenarios.** In `tests/test_merge_check.py`, on a fixture repository where one side moves a block of tests into
a new class and the other adds a subtest inside the block: taking either side whole is refused, naming the lost hunk;
the correct resolution passes, before and after `git add`; keeping both sides is refused, naming each test defined twice
or the parse error; a named `--keep` is journalled and the merge recorded; a hunk that fails only because the other
side's insertion sits inside it passes once that insertion is set aside.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-3469.** `docs/own-deliveries.md`'s final-integration `git restore` and `git diff --exit-code` commands name
  `.agents/skills/`, since `d66c7883`.
- **V26-3470.** Pinned by `test_integration_setup_runs_the_full_suite_and_closes_from_its_own_record`
  (`tests/test_run_delivery_supervisor.py`): it stops a real setup at the staged binding's move, resumes, and asserts
  the first integration commit holds only the binding and the delivery file, and no staging file.
- **V26-3471.** The same test asserts the staged binding sits under the worktree's Git directory and outside the
  checkout, which fails for a `TemporaryDirectory` in `c.binding_path.parent`.
- **V26-3472.** Pinned by `test_transition_validates_journal_and_expected_digest_before_writing`
  (`tests/test_orchestration_state.py`): a wrong `--expected` is refused `writer_generation_stale` with every record
  file's bytes unchanged, which fails without the guard.
- **V26-3473.** Pinned by `test_lead_transition_waits_for_complete_handoff_state_and_journal`: on POSIX a normal
  journal append completes while an admitted operation holds the writer lock, which fails under an exclusive lock.
- **V26-3474.** Pinned by `test_retry_after_publication_transitions_the_writer_and_reconciles_once`
  (`tests/test_run_delivery.py`): its malformed intents (no `preparedHead`, committing fields missing or mistyped,
  wrong types) each refuse naming the intent's path, with the record, journal and changes bytes unchanged.
- **V26-3558.** Its J-labelled branches belonged to the page rework of V26-3531 (`claude/live-view-ui`), which later
  deliveries rewrote; the finding's locations are in no ticket, and its delivery record is not on this machine.
- **V26-3559.** The bridge is gone: `review_round` returns the entry's `data` alone, and no reader takes `.get("summary")`
  from a review round any more.
- **V26-3925.** Pinned by `test_handoff_names_the_grant_or_move_that_clears_an_out_of_lane_file_before_review`
  (`tests/test_lead_assign_owns.py`), which asserts no `--grant lib/span12.txt` for the region-explained entry.
- **V26-3926.** The same test asserts the `--move` names only `lib/g12/*`, and that `lib/unrelated12.txt`, which the
  other lane also holds, is not named.
- **V26-3927.** The fixture has a `shelf` now (`tests/test_lane_changes.py`), and the integration base it broke was
  repaired then. Its lasting gap, a change not caught by a test that builds its arguments, is epic 5's V26-4161.
- **V26-4158.** Fixed and pinned: `SharedOutputs.__contains__` matches the base binding's `regenerable.shared` patterns
  for a path the base doesn't hold (`2fdf4bd4`), and
  `test_a_grant_another_lane_holds_is_refused_and_a_failed_second_path_assigns_nothing` refuses `gen16/new.json`.
- **V26-4182.** Pinned by `test_a_merge_authorized_after_it_was_made_and_lines_granted_at_its_base_hand_off`: a
  merge-only hand-off with a later-base claim on a changed file refuses "does not map across the base merge", and so
  does an older claim at the fork.

**Close as a duplicate:** V26-4159, of V26-4157 (the same defect in `round_detail`).

**V26-4192.** Note under Scope that the third bullet (the hand-off after a base merge) was delivered by `d524684e`;
acceptance criteria as written.

**V26-4241.** Add under Problem: the merge base comes from `c.base_ref`, which `review-reduce` doesn't fetch, so a lane
that merged the authorized commit without fetching past it reads an older base. Acceptance criteria as written, plus:
"The base is read from the record's authorization and the head's history, not from a remote-tracking ref."

**V26-4185.** Correct the Problem's model: each lock output is one file with its own `sha256` line, and the carry is
refused when the base changes, on other lines, an output file the story also changed, so that output's digest line
differs in value; a base that changes only other output files carries today. Acceptance criteria as written; add "the
rule applies to any regenerable listing whose outputs the story neither adds nor removes".

**V26-3928.** Rewrite: Summary "A hand-off refuses `--checks` naming a check the lane never recorded". Acceptance: a
named check with no record is refused, naming it and the command that records it; a check recorded at an older head is
shown as today. Execution posture test-first; sensors `tests.test_run_delivery`.

**V26-4227.** Replace scope item 1's last sentence with: "The lead's `lead-wait` wakes on the assignment, naming the
message file to send the lane." Add: `lead-assign KEY --withdraw` ends a pending assignment; "closed without merging"
means the blocker leaves the delivery's stories or its tracker item reads closed while no merged row names it.
Acceptance criteria as written, with criterion 1's "the lane is woken" read as "the lead is woken with the lane's
message".

**V26-4193.** Acceptance criteria as written; scope names `--kind changed --after` with no `--criterion`.

**V26-4194.** Replace acceptance criterion 2 with: "On the seat that holds the lane's scope, `lead-accept` verifies the
carried review with no file copied by hand; on any seat, the story's captured review reads as it does on the seat that
captured it." Test scenario 1 reads "seat 1 authorizes the base merge; the seat holding the lane accepts". Add pins
V26-3658 and V26-3560 as riding.

**V26-3596.** Add V26-3597 and V26-3598 as riding pins.

**V26-3467, V26-3468, V26-4183, V26-3597, V26-3598, V26-3658, V26-3560.** No change; each rides the story named above.

## Shared resources

- **`run_delivery.py`.** Lane 1: `story_base` (new), `before_carries` (new), `check_candidate_ownership`,
  `review_prepare` and `review_reduce` (their merge-base lines only), `handoff` (its merge-base line and the `--checks`
  refusal after `check_ids`), `check_base_merge_delta`, a new `digests_masked`. Lane 2: `lead_assign`, `assign_stories`
  (new), `lead_plan`, `claims_check`, `Supervisor.one_pass`'s steps tuple, `SHARED_STEPS`, a new `assignments_step` and
  `stranded_assignments`, `needs_you`, `wake_words`, and the parser entries for `lead-assign`, `lead-plan change` and
  `claims-check`. Lane 3: `journal_returns`, `Supervisor.run` and a new `wait_between_passes`. `claims_check` is lane
  2's, after V26-4241 merges, so lane 1 never edits it. `review_prepare` is edited by lane 1 only; lane 3's V26-3598 is
  a test.
- **`delivery_state.py`.** Lane 2: `waits`, a new `pending_assignments`, `wait_for_lead`'s wake rule and `WAIT_KINDS`.
  Lane 3: `append_journal`, `aligned_capture`, `base_merge_evidence`'s read, `_read_review_file`'s callers' words, a new
  `store_carried_review_artifact`.
- **`region_ownership.py`, `review_projection.py`, `collab.py`.** One lane each: 1, 3 and 3.
- **`journal-kinds.json`, `schemas.json`, `vectors.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`.**
  Lane 2 alone (`assignment.queued`, `assignment.withdrawn`, `lane.assigned`'s `base` and answers).
- **`orchestration-guide.md`.** Lane 1: the region-claims and base-merge paragraphs. Lane 2: the kinds table, the waits
  and Needs you tables. Lane 3: the collab section and the refusal codes. Each is its own section.
- **`skills/run-delivery/SKILL.md`.** Lane 1: the `review-reduce` and `handoff` rows. Lane 2: `lead-assign`,
  `lead-plan` and `claims-check`. Different rows.
- **`tests/test_run_delivery.py`.** Lane 1: new methods beside the two base-merge carry tests and the "named only"
  test, and edits to the two carry tests (V26-4183, V26-3467, V26-3468). Lane 2: rows beside the `lead-assign` tests.
  Lane 3: rows beside `test_a_chosen_lens_no_longer_declared_is_refused_by_name`, the review-prepare and lead-accept
  tests. No method is edited by two lanes.
- **`tests/test_region_claims.py`.** Lane 1: `ForkTests` and `LandingTests`. Lane 2: `ClaimsCheckTests`.
- **Epic 2 (wave 1, merged before this epic starts).** It changes the queue's `review_gate`, `merge`, `merge_in` and
  batching in `merge_queue.py`, which this epic doesn't edit, and adds a row beside
  `test_a_head_that_conflicts_with_the_base_is_refused_at_hand_off_and_told_to_merge_it`. Its V26-4229 carries the
  accepted review across a clean sync at the queue's gate; this epic's carry is the lane's, through
  `check_base_merge_delta`, and the two meet only in that a carried hand-off is what the queue's gate later checks.
  Epic 2's `wake_words` change (V26-4075) is merged before lane 2 adds the assignment wake.
- **Epic 6 (wave 2, beside this epic).** V26-4217 gives a story assigned at `lead-init` its tracker start move, and
  V26-4190 records every branch a command makes; either may touch `lead_assign`'s neighbours or the tracker publisher.
  This epic's `assign_stories` keeps every write `lead_assign` makes today, in the same order. Whichever epic
  integrates second takes the other's merge at `lead-integrate merged` and re-runs both epics' named modules at the
  merged head.
- **Epic 3 (wave 3).** It changes the supervisor's attention and `missing_listener`. This epic adds one step, two Needs
  you kinds and one wake through the functions as they are; epic 3 builds on them.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`. A conflict in the lock alone is resolved by taking either side and running the writer.
- **`.agents/orchestration.json`.** Not changed.
- **The machine.** Lane and lens runs claim slots through `gate` and `check`. `claims-check --wait`'s test runs one
  background process with a bounded wait and stops it by its pid. No test takes a fixed port.
- **Sensors that compare to the base.** `tests/test_journal_kinds.py` and `tests/test_declared_mechanics_corpus.py`
  read the registry and the corpus as merged; each runs again after another lane's story merges.

## Record shape and release

This epic changes record shapes, so its wave goes out as a candidate first (decision 1).

- **New journal kinds:** `assignment.queued` (`lane`, `title`, `after`, `note?`, `grants?`), `assignment.withdrawn`.
- **Journal fields:** `lane.assigned` gains `base?` and may answer an `assignment.queued`.
- **Record and views:** the wait cause `queued`; the Needs you kinds `readyToStart` and `assignmentStranded`; the
  lead's wake on a fired assignment.
- **Shared record:** a partition commit may carry a `review-artifacts/` tree. `partition.json` and `journal.jsonl` are
  unchanged, so an older generation reads a newer partition and ignores the tree, and a newer one reads an older
  partition as carrying none.
- **State tool:** the refusal code `lens_return_duplicate`.
- **Commands:** `lead-assign --after` and `--withdraw`, `lead-plan change --kind changed --after`, `claims-check
  --wait`; `handoff --checks` refuses a check with no record.
- **Lead files:** `assignments/<KEY>.md`.

Every addition is optional or new, so a record written before it stays valid: a minor version. A record written after it
is refused by an older generation, as any new kind is. A hosted page words the new kinds once its viewer is redeployed
from the release's bundle.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4192:** `test_region_claims.py`, `test_run_delivery.py`, `test_region_grants.py`, `test_merge_queue.py` (the
  queue reads `problems`).
- **V26-4241:** `test_run_delivery.py`, `test_region_claims.py`, `test_lead_assign_owns.py`.
- **V26-4185:** `test_run_delivery.py`, `test_shared_outputs.py`.
- **V26-3928:** `test_run_delivery.py`.
- **V26-4227:** `test_run_delivery.py`, `test_run_delivery_supervisor.py`, `test_waits.py`, `test_lead_wait.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`, `test_narrator.py`, `test_collab_partitions.py` (a new `answers`
  link is carried by origin), `test_delivery_views_page.py`, `test_lead_assign_owns.py`,
  `test_collab_colead_runtime.py` (it builds `lead_assign`'s arguments by hand).
- **V26-4193:** `test_lead_plan_changes.py`, `test_region_claims.py`, `test_delivery_views_plan.py`.
- **V26-4194:** `test_collab_partitions.py`, `test_collab_two_machines.py`, `test_run_delivery_peers.py`,
  `test_run_delivery.py`, `test_orchestration_state.py`, `test_registry.py`.
- **V26-3596:** `test_orchestration_state.py`, `test_run_delivery.py`, `test_waits_review.py`.
- **V26-3599:** `test_run_delivery_peers.py`, `test_run_delivery_supervisor.py`.
- **V26-4157:** `test_delivery_views_review_projection.py`, `test_delivery_views_plan.py`,
  `test_delivery_views_page.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`; a story that edits the guide or a skill page adds
  `test_orchestration_state.py` and `test_declared_mechanics_corpus.py`. Before naming its focused set, each lane greps
  `tests/` for every symbol it changes.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode
  under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- `mapped(back=True)`, `digests_masked`, `pending_assignments`, `round_detail` and `append_journal`'s refusal are
  tested in-process.
- Command rows join classes and fixtures that exist (`ForkTests`, `LandingTests`, `ClaimsCheckTests`,
  `assigned_fixture`, `ExchangeTests`, the supervisor class that merges through a pass); no class is added and none is
  marked `run_serially`. The two-machine test gains one assertion and no step.
- The new `tests/test_run_delivery.py` methods (V26-4192's regrant, V26-4241, V26-4185) each build one
  `assigned_fixture`; where a scenario fits an existing method's fixture after its last assertion, it goes there
  instead.
- `claims-check --wait` polls every 2 seconds, and its test grants as soon as the request prints.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
2. The tracker edits above are made before `lead-setup`, and the delivery base is asked at setup.
3. The wave's candidate, carrying this epic and epic 6, is cut, applied here, and promoted on the same commit
   (program decision 4).

## Risks

- **Mapping back widens what reduce accepts.** A claim carried ahead of the fork now holds there wherever its own
  lines read the same. The lines the lane may change are exactly the claim's, mapped; the queue still checks the synced
  tree against the current base with the same claims. A claim whose own lines changed is refused, as today. A claim a
  landing carried is judged before the carry only for a head forked before that landing, from the journal's own
  `ownership.carried` entry, so the lines it allows are the ones the lead's claim held at the fork.
- **`story_base` trusts the record's authorizations.** A merge of a base commit the lead never authorized is judged
  from the merge base, as today, and `verify_base_merge` still refuses it at hand-off.
- **Masked digests could hide a digest edit by hand.** The queue regenerates the lock at sync and `verify_shared` runs
  the regenerators, so a hand-edited digest is caught there; the carry only skips a second review of digests.
- **The supervisor now assigns.** It assigns only what the lead queued, through the lead's own function, on the seat
  holding `delivery`; a failure in the step is logged in the pass and leaves the assignment pending.
- **Carrying artifacts grows partition commits.** Artifacts are content-addressed blobs, so git stores each once; a
  seat carries only its own captures.
- **V26-4241's cause is read from the code, not reproduced from the adopter's record.** If the lane meets the symptom
  with a fetched base, its story stops and asks the lead before widening `story_base`.
- **Lane 1 is the longest.** Four stories in turn; V26-3928 is small and may move to lane 3 once V26-4241 has merged,
  since `handoff` is then edited by no other open story.
