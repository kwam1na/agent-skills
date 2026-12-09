---
title: Move a base without losing reviewed work - Plan
type: feat
date: 2026-12-08
topic: base-moves
reviewSlug: delivery-commands-base-moves
execution: code
status: approved
approved: 2026-12-09
---

# Move a base without losing reviewed work - Plan

## Goal

A base moves and the reviewed work on it stays reviewed. `lead-sync` moves a base whose stories were squash-merged,
and a prepared move that published nothing can be abandoned by a command. A lane brings a reviewed story onto a new
base without redoing the merge, and adds lines granted at that base without another review round. A region granted
after a lane forked is usable by that lane when its file hasn't changed since. The lead moves a running delivery from
the default branch onto its own integration base, and setup asks the operator which base a delivery lands on.

This is epic 3 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4113.
Its stories are V26-3839 (carrying its closed duplicates V26-3526 and V26-3529), V26-3951, V26-3949 and V26-3629.

## How it works today

These facts were read from main at `e7ab22a3`. Since the draft was first read, at `16e8f879`, epic 1 (setup start),
epic 5 (check selection), operator messaging and epic 4 (review rounds) have landed; what each changed here is said
where it applies. `lead_sync`, `lead_authorize_base_merge`, `verify_base_merge`, `check_base_merge_delta` and
`skills/orchestrate-work/scripts/region_ownership.py` did not change between the two.

**V26-3839, the base move.**

- `lead_sync` in `skills/run-delivery/scripts/run_delivery.py` prepares the merge under the supervisor lock, the
  base's merge slot and the queue lock. It keeps a pending intent (`delivery-base-move/1`) in the git common directory,
  at the path `base_move_path` gives, and moves it through the phases `merging`, `applying`, `applied`, `committing`,
  `prepared` and `published`. It refuses a delivery with no `integrationTarget` ("lead-sync --merge requires a
  declared integrationTarget different from the delivery base").
- Before it publishes, it requires the old base head, the default head and every merged queue item's `syncedHead`
  (or `head`) to be an ancestor of the prepared head, and stops with "merged commit ... is not reachable from the
  prepared base". A squash lands a story as a new commit, so its head is never an ancestor. This repository's binding
  merges with `gh pr merge --squash`, so every integration base here that has landed a story holds a squash.
- The queue already knows the landed commit. `Runner.merge` in `skills/orchestrate-work/scripts/merge_queue.py`
  fetches the base after the forge merges, checks that its tip is the synced head's tree on top of the base it
  checked against (`merged_unverified` otherwise), marks the item merged with `finish_item`, writes the tip to
  `/meta/baseHead` in a second write and to the result's `mergedHead`, and journals `candidate.merged` with the synced
  head. A batch calls the same `merge` for each member. `finish_item` takes `fields`, set on the item's row in the
  same write that marks it merged (added with check selection's kept checks). The queue item records `head`,
  `syncedHead` and, since check selection landed, `stoppedRun`, the heads and checks of a stopped run kept for a
  re-queue and dropped when the item is checked again; none of them is the landed commit. Its schema in
  `skills/orchestrate-work/references/schemas.json` has `additionalProperties` false.
- A merge the reconcile pass recovers from a forge snapshot (`merged_item(item, syncedHead=...)` in
  `skills/orchestrate-work/scripts/delivery_state.py`) knows the merged head, not the landed commit.
- There is no way out of a pending move. `lead-sync` takes `--merge` (required), `--archive`, `--metadata`,
  `--resume`, `--no-supervisor` and `--wait-seconds`. While the intent file exists, `require_no_base_move` stops the
  supervisor.
- Other readers of "a merged story's head is on the base", as found: `clean_story` already asks the forge through
  `squash_merged`, which checks the change request's state and head but not its destination;
  `region_ownership.merge_commit`, which `settle_landings` uses, and the supervisor's `peer_merge_files` find the
  landing by tree on the base's first-parent line, so both read a squash; the reconcile pass compares identities, not
  ancestry. `lead_sync` is the only one found that refuses a squash.

**V26-3951, a grant made after a lane forked.**

- `review_prepare`, `review_reduce` and `handoff` call `check_candidate_ownership` with the story's merge base with
  the delivery base. It reaches `mapped` in `skills/orchestrate-work/scripts/region_ownership.py`, which maps each of
  the lane's claims from the claim's `baseHead` to that merge base.
- `mapped` and `carry_span` both refuse, before reading the file, when the claim's base is not an ancestor of the
  target: "the claim's base is outside the target base's history". A claim granted at a base newer than the lane's
  fork is always refused, whatever happened to the file.
- `change_regions` records a claim at the commit `--base` names, and a revocation matches a claim by its coordinates
  (`same_claim`: lane, path, `baseHead`, start, end).
- A grant is not the only way a claim comes to sit after a lane's fork. When another story lands, `settle_landings`
  calls `settle`, which carries a lane's claim to the landing commit when the landing's hunks lie inside it
  (`carried`), and `lead-own --carry` (`change_carry`, through `carry_span`) moves a claim to the current base. Either
  leaves the claim at a base the lane's branch does not hold, on a file the landing changed. In the review-rounds
  delivery such a claim made `review-prepare` refuse with `writer_not_owned` and the claim's-base refusal, while
  `base-merge` refused for want of an aligned round, so the lane could neither review nor merge the base without the
  lead (workflow gap 86 there).
- `carve` maps every claim on the path to the carve's base through `mapped`. In the setup-content delivery, after a
  story whose spans were carved from another lane's whole-file claim merged and its spans were released, that lane's
  remaining spans no longer mapped ("repeated lines make the span's mapping ambiguous"): the queue stopped its next
  candidate and `lead-own --carve` refused, until the lead revoked each span at its old base and granted the whole
  file again (workflow gap 70 there; gap 92 in the review-rounds delivery is the same release leaving lines no lane
  claims).

**V26-3949, a base merge after review.**

- `lead_authorize_base_merge` refuses unless the lane's checkout is still at the reviewed head, then journals
  `base.merge.authorized` with `reviewed` and `baseCommits`; the state tool adds a `token`.
- `verify_base_merge`, at hand-off, walks the first-parent history after the reviewed head. Each commit must be a
  two-parent merge of a base commit an authorization covers, and must carry that authorization's token in its
  `Delivery-Base-Merge` trailer. A merge made before its authorization can only be redone or amended, and an amended
  merge already pushed needs a forced push.
- For each merge, `check_base_merge_delta` first maps every region claim of the lane to the story's merge base before
  the merge. A claim granted at the merged-in base is outside that history, so the hand-off fails with the same
  refusal as above. That is the refusal the ticket quotes.
- Any commit after the merge that is not itself an authorized merge is refused ("only two-parent base merges"), so
  lines added after the merge always need a new round.
- `base_merge_evidence` in `delivery_state.py` accepts a hand-off's carry only when its base commits are within the
  journaled authorizations for that reviewed head. It refuses a merge object with any key but `reviewed` and
  `baseCommits` (`carry_invalid`), and returns the carry the hand-off journals: `from`, `to`, `digest`,
  `baseCommits`. The `carry` type in `journal-kinds.json` allows exactly those four.
- `accept_named` (`lead-accept`) checks the carry again: it rebuilds it with `base_merge_evidence` and requires it to
  equal the journaled one, then reruns `verify_base_merge` and compares its base commits.
- The lane's own `base-merge KEY` authorizes a merge of the base head before hand-off. It refuses while the queue
  holds the story and when the story has no aligned round ("no aligned review round to carry across the merge").

**V26-3629, the delivery's own base.**

- A delivery's base is `baseBranch` in its delivery file, else the binding's `base.ref`. An integration delivery also
  names `integrationTarget`, its binding's `base.ref` is rewritten to the integration branch in the lead checkout, and
  `lead_init` writes `meta.integration` only for a delivery with a target.
- Epic 1 landed the start rule. A new integration base is cut at `setup_start`: the checkout setup runs in must be
  clean as `setup_head` judges it, and its HEAD must be the fetched remote target's tip (`remote_target_tip`), on any
  branch or detached. `--merge REF` merges branches or open change requests into it first (`setup_merges`), and
  `--stacked-on BRANCH` cuts it at another epic's candidate instead; the delivery file then records `mergedAtSetup`
  and `stackedOn`.
- `integration_checkout` refuses a key that already has a delivery file at the commit it would cut from ("KEY already
  has a delivery file on WHERE; use a new delivery key", WHERE naming the target or the stacked-on branch, "with its
  merges" when there are some). Nothing changes a running delivery's base.
- `handoff` requires the story's PR to target the delivery base. The forge adapters answer `find`, `open`, `get`,
  `reviews`, `ready` and `merge` (`ADAPTER_COMMANDS`); none moves a PR to another base. A lane's checkout records the
  base it was started on (`record_lane_base`), and `lane-start` refuses another.
- `draft_delivery` refuses a setup with neither `--base` nor `--integration` when the binding has `bases`. Its
  message lists `[c.binding_base, *c.bases]`, so this repository's binding reads "main, main, integrate/*". Nothing
  records who chose the base. `Config.load_delivery` builds the same list the same way in its own refusal. The
  delivery file's `authority` field holds the authority grant; `approvals` are a list of items with an `id`.
- Epic 2, still running on `integrate/setup-content`, changes the same setup path: `integration_checkout` gains a
  `check` that reads the plan before a cut, `draft_delivery` takes the tracker snapshot once and holds a setup
  decision for `lead-init`, and `lead-setup` prints `lead-push` as the step that creates the integration branch.

## Scope

- **V26-3839.** The queue records `landedSha` on each item it merges. `lead-sync` checks that commit for an item
  that has one, and falls back for an item that has none. `lead-sync --abandon` drops a prepared move that published
  nothing. The guides say what the rule accepts and how to abandon. The audit of other readers is recorded.
- **V26-3951.** `mapped` and `carry_span` accept a claim whose base is ahead of the target when the claimed file is
  byte-identical at both, and refuse naming what changed it when it is not.
- **V26-3949.** `lead-authorize-base-merge --merge M` authorizes a merge already made. The hand-off's delta check
  stops mapping a claim to a base older than the claim. Commits after an authorized merge pass hand-off when every
  hunk lies inside a region granted at the merged-in base, and the hand-off records them.
- **V26-3629.** `lead-sync --to-integration BRANCH --reason TEXT` moves a running delivery onto a new integration
  base. `lead-setup` asks which served base the delivery lands on, names each once, and records who answered.

## Decisions recorded here

1. **The operator's ruling (program plan, decision 2).** The queue records `landedSha` per merged item and `lead-sync`
   checks that commit's ancestry. For a record made before that, `lead-sync` accepts a change request the forge shows
   merged into the base. Reviewed identity stays exact, a genuinely missing outcome is refused, and forged ancestry is
   never accepted. The command to abandon a prepared, unpublished move, and the guide edits, come from V26-3526.
   V26-3529's interruption and legacy-record tests, and V26-3839's audit, are in.
2. **Only the queue writes `landedSha`** (proposed, the operator's to rule on at approval). It is a runner-owned
   field, written in the same write that marks the item merged (`finish_item`), after the queue's own
   `merged_unverified` check. `lead-sync` trusts it for that reason and checks nothing else about it but ancestry. A
   patch by the lead or a lane that sets it is refused by field ownership.
3. **What the fallback accepts** (proposed, the operator's to rule on at approval). For a merged item without
   `landedSha`: first today's check, its head is an ancestor (a merge-commit landing). Failing that, the item has a
   recorded change request, the forge's `get` says it is `merged`, its destination is the delivery's base (or the
   branch a recorded move left, decision 9), and the head it merged at equals the item's `syncedHead` exactly
   (`same_commit`), or its `head` only when the item has no `syncedHead` (decision 17). A request merged at the
   pre-sync `head` of an item whose `syncedHead` differs is a mismatch. No forge `get`, no change request, or any
   mismatch refuses, naming the item. `lead-sync` does not guess the landing by tree: the forge's word is what the
   ruling names. A merge the reconcile pass recovered has no `landedSha` and takes this path.
4. **The abandon is `lead-sync --abandon`** (proposed, the operator's to rule on at approval). `--merge` stops being
   required; exactly one of `--merge`, `--abandon` and `--to-integration` is given. No new command name.
5. **V26-3951: accept the claim at the check, don't re-anchor it at the grant** (proposed, the operator's to rule on at
   approval). Anchoring at "the last change" would make the recorded `baseHead` differ from the `--base` the lead
   typed, which a revocation and `same_claim` match by; it would not help a claim a record already holds; and "last
   change" is ambiguous across merges. The check-side rule is one read in `mapped` and `carry_span`, which every
   reader goes through.
6. **An after-the-fact authorization names its merge** (proposed, the operator's to rule on at approval).
   `base.merge.authorized` gains an optional `merge` commit. `verify_base_merge` accepts a merge without the trailer
   only when an authorization names exactly that commit. The token rule is unchanged for a merge authorized first.
7. **Lines granted at the merged-in base need no round, and the hand-off says so** (proposed, the operator's to rule on
   at approval). The lead's grant, made at a base the review never saw, is the judgement that lets them through; no
   second lead command is asked for. The hand-off's `carry` gains an optional `grantedPaths`, and the hand-off prints
   them. The alternative, a `lead-carry-review` with a reason for each such hand-off, was left out because it needs a
   queued head, which hand-off is what makes. This lands lines no lens read: the operator should rule on it knowingly.
8. **V26-3629's command is `lead-sync --to-integration BRANCH --reason TEXT`** (proposed, the operator's to rule on at
   approval). `lead-sync` is already the lead's base move: it parks the supervisor, holds the merge slot and the queue
   lock, keeps a pending intent, resumes, and after this epic abandons. `lead-setup` stays the command that makes a
   delivery.
9. **How the move is recorded** (proposed, the operator's to rule on at approval). A new journal kind, `base.switched`
   (from branch, to branch, head, why). `meta.integration` is written by the move as `lead-init` writes it. The plan
   log gets a `changed` entry with `before` and `after`, as a lens change does, so no plan change kind is added.
10. **PRs follow through a new forge operation** (proposed, the operator's to rule on at approval). `retarget --url URL
    --destination D` joins the forge contract and both shipped adapters. Where a repository's own forge command does
    not answer it, the move names the PR and the base to move it to, and goes on.
11. **Who chose the base is an approval** (proposed, the operator's to rule on at approval). `lead-setup` takes
    `--base-chosen-by WHO` and writes an approval with the id `base` beside the authority grant. With several served
    bases it is required. No delivery-file field is added.
12. **Two lanes.** V26-3839 then V26-3629 share `lead_sync`; V26-3951 then V26-3949 share the region refusal.
13. **A claim a landing carried forward is refused, not mapped back** (the lead's ruling of 2026-12-09, under the
    operator's delegation). V26-3951 keeps decision 5's identical-file rule. A claim `settle` or `lead-own --carry`
    moved onto a file the landing changed is refused, and the refusal leads with the lead's regrant at the lane's
    fork. Mapping claims backward is out of scope.
14. **`base-merge` before an aligned round is not in this epic** (the lead's ruling of 2026-12-09, under the
    operator's delegation). It stays out of scope, recorded as workflow gap 86 in the V26-4114 record, and is filed as
    a follow-up at close-out.
15. **Lane 2's spans are granted per story and given back whole** (the lead's ruling of 2026-12-09, under the
    operator's delegation). In this delivery the lead grants a lane-2 story's spans with `--story`, and after the
    story lands gives the file back whole rather than carving. It is a working rule (Shared resources), not a code
    change.
16. **V26-3949 carries `grantedPaths` through acceptance** (the lead's ruling of 2026-12-09, under the operator's
    delegation). It changes `accept_named` and `base_merge_evidence` to carry `grantedPaths`, inside files it already
    lists. `accept_named` takes `grantedPaths` from its rerun of `verify_base_merge` and requires it to equal the
    carry's, as it does for `baseCommits`; the journaled value is never fed back into the rebuild.
17. **The fallback compares `syncedHead` first** (the lead's ruling of 2026-12-09, under the operator's delegation).
    In decision 3's forge check, the head the change request merged at is compared with the item's `syncedHead` when
    it has one, and with its `head` only when it has none. The queue pushes the synced head, so a request merged at
    the pre-sync `head` of an item whose `syncedHead` differs is refused.
18. **A claim granted after the merged-in base reaches the merge in two steps** (the lead's ruling of 2026-12-09,
    under the operator's delegation). For V26-3949's granted lines, a claim granted at a base B' later than the last
    authorized merge's base parent B maps first to B with `mapped`, where V26-3951's identical-file rule applies
    because B is an ancestor of B', then from B to the merge M, as `check_base_merge_delta` chains two `mapped` calls.
    When the first step refuses, the hand-off refuses, naming the lead's regrant at B.

## Out of scope

- Reusing checks across a moved base (V26-3812), and a round past the bound (V26-3813, delivered by epic 4).
- What start commit a new integration base is cut at: epic 1 (V26-4111) settled it in `setup_start`, and this plan
  uses that rule as it landed.
- What setup drafts and refuses about a headline, an outcome or a ticket's sections: epic 2 (V26-4112).
- A lane authorizing its own base merge after the fact: `base-merge` stays before the merge.
- `base-merge` before an aligned round (decision 14): recorded as workflow gap 86 in the V26-4114 record, to be filed
  as a follow-up at close-out.
- Mapping a claim backward from a base after the lane's fork to the fork (decision 13).
- Moving a delivery between two integration bases, or back to the default branch.
- The hosted snapshot's shape: `landedSha` is not projected to it.
- A backport of `landedSha` into records already written: the fallback covers them.

## Finish line

1. On a fixture whose forge squash-merges, a delivery merges a story and `lead-sync --merge` then completes with no
   wrapper; the merged item holds `landedSha`, equal to the base commit the story landed as.
2. The same move with the landed commit missing from the prepared base is refused, naming the item.
3. A record with a squash-merged item and no `landedSha` completes when the forge shows its change request merged
   into the base at the recorded head, and is refused when it does not.
4. `lead-sync --abandon` on a `prepared` move removes the intent, says what is left in the checkout, no longer blocks
   the supervisor, and prints its resume command. On a `published` move it refuses, naming `--resume`.
5. A grant made at a base that adds only unrelated commits after a lane's fork passes that lane's `review-prepare` and
   `handoff`. One where the file changed is refused, naming the commits that changed it.
6. A lane that already merged the base gets `lead-authorize-base-merge --merge M` and hands off with no forced push.
   Lines it then adds inside a region granted at that base pass hand-off with no new round; a line outside does not.
7. A running delivery on the default branch moves to an integration base with one command. Its key, record, landed
   stories and review evidence are kept, an open story's PR targets the new base, and its aligned review carries.
8. `lead-setup` on a binding that serves several bases names each base once, and the delivery file holds who chose.
9. The full suite passes inside `tests/suite-budget.json`, and the release candidate carrying this epic is applied to
   this repository's own generation.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3839 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/run-delivery/references/config.md`, `docs/own-deliveries.md`, `tests/test_merge_queue.py` |
| 1 | 2 | V26-3951 | `skills/orchestrate-work/scripts/region_ownership.py`, `tests/test_region_claims.py`, `tests/test_region_grants.py` |
| 2 | 2 | V26-3949 | `skills/orchestrate-work/references/journal-kinds.json`, `tests/test_journal_kinds.py` |
| 3 | 1 | V26-3629 | `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/run-delivery/adapters/`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/delivery-views/scripts/views_common.py`, `tests/test_run_delivery.py`, `tests/test_orchestration_state.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/test_forge_adapters.py`, `tests/test_run_delivery_tool_commits.py`, `tests/test_delivery_views_plan.py`, `tests/test_run_event_emission_corpus.py` |

Six files are changed by both lanes while both run, in different functions, classes or sections. No lane owns them
whole until lane 2 is done; the lead grants them by region (see Shared resources). V26-3629 starts after V26-3949 has
merged, when lane 1 is the only lane left and takes them whole.

## Stories

### V26-3839. Let lead-sync move a base whose stories the merge queue squash-merged

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/schemas.json`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/orchestrate-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/run-delivery/references/config.md`, `docs/own-deliveries.md`, `tests/test_merge_queue.py`,
`tests/test_orchestration_state.py` and `tests/test_run_delivery.py`.

Design:

- **Recording.** `Runner.merge` already holds the landed commit, verified as the synced head's tree on the base it
  checked against. It writes it to the item as `landedSha` through `finish_item`'s `fields`, in the write that marks
  the item merged, for a single candidate and for each member of a batch (a batch calls `merge` per member),
  whichever strategy the forge used. `landedSha` is optional in the queue item's schema and joins the runner's fields
  in the state tool's ownership tables (`RUNNER_QUEUE` and the `queue` entry of `FIELD_MAP`), as `stoppedRun` did, so
  an older record still validates and no lead or lane patch sets it.
- **Checking.** `lead_sync` replaces its one list of heads with a rule per merged item. With `landedSha`: that commit
  is an ancestor of the prepared head. Without: decision 3. The old base head and the default head are checked as now.
  Each refusal names the item's key and the commit or change request it could not place.
- **Abandoning.** `lead-sync --abandon` reads the intent under the same three locks. It refuses with no intent, from
  another checkout than the intent's, in phase `published`, and when the remote base is no longer the intent's old
  head (something was published): each of those names `--resume`. Otherwise it removes the intent and prints what
  it leaves: an open merge and staged resolutions, an applied generation that differs from the base's, or a prepared
  commit on the checkout's branch, each with the one git or lifecycle step that undoes it. It changes neither the
  record nor the remote, undoes nothing in the checkout itself, and journals nothing. The supervisor is left parked
  and its resume command is printed, as `--no-supervisor` prints it.
- **Guides.** "Updating an integration base" in `orchestration-guide.md` and in `adopting.md`, and the section in
  `docs/own-deliveries.md`, say what the reachability rule accepts for a squash-merged story and how to abandon a
  prepared move. The guide's "Existing merged SHAs stay reachable through the merge parents", `adopting.md`'s
  "Existing merged SHAs keep their identities and remain reachable" and `docs/own-deliveries.md`'s "recorded merged
  SHAs remain reachable" are true only of merge-commit landings and are reworded. The `lead-sync` row in
  `skills/run-delivery/SKILL.md` gains `--abandon`.
- **Audit.** The story's hand-off lists every reader of a merged item's head against the base, with its verdict. The
  readers found in this plan are already squash-aware; each gets a test only where none pins it. `squash_merged`
  reads no destination, which is right for cleaning a checkout and not enough for `lead-sync`'s fallback, so the
  fallback reads the forge's `get` itself rather than reusing it. A reader the lane finds wrong is fixed here when the
  fix is inside this story's files, and filed otherwise.

Acceptance criteria:

1. A merged queue item records the base commit it landed as, `landedSha`, for a squash and for a merge-commit
   landing, single or batched. Only the queue can write it.
2. `lead-sync --merge` completes on a base whose merged items were squash-merged, and refuses, naming the item, when
   an item's `landedSha` is not reachable from the prepared base.
3. For a merged item with no `landedSha`, `lead-sync --merge` accepts a head that is reachable, as today, or a
   recorded change request the forge shows merged into the base at exactly the recorded head (its `syncedHead`, or
   its `head` when it has none). Anything else is refused, naming the item.
4. A base whose stories landed by merge commits behaves as today.
5. `lead-sync --abandon` removes a pending move that has published nothing, says what it leaves in the checkout, no
   longer blocks the supervisor, and prints its resume command. A move that has published is refused, naming
   `--resume`.
6. An interruption at each phase of a move on a squash-merged base resumes to one `base.moved` entry, and a prepared
   generation over a record without `landedSha` completes through the fallback.
7. The guides' "Updating an integration base" say what the rule accepts for a squash-merged story and how to
   abandon a prepared move.
8. The hand-off lists each other reader of a merged head against the base, with what was found.

Test scenarios:

- **Queue** (`tests/test_merge_queue.py`): a squash landing and a merge-commit landing each leave `landedSha` equal to
  the fetched base tip; in the existing stacked pair through a squash-merging forge, the lower item's `landedSha`
  equals its result's `mergedHead`, the upper item's equals the base tip after the batch, and the two differ; a
  `merged_unverified` stop leaves none.
- **State tool** (`tests/test_orchestration_state.py`): a record without the field validates; a lead patch and a lane
  patch that set it are refused; the schema and the ownership table agree (`SchemaAgreementTests`); a recovered merge
  carries none.
- **Base move** (`BaseMoveTests` in `tests/test_run_delivery.py`, whose seeded merged items today have `head` equal
  to `syncedHead`): a squash-merged item with `landedSha` moves; the landed commit dropped from the prepared base is
  refused, naming the item and its `landedSha`, against a forge whose `get` reports that item's change request
  `merged` into the delivery base at its `syncedHead`, so the refusal can only come from the `landedSha` rule; a
  legacy item built with `syncedHead` different from `head` passes on a forge that reports its change request merged
  into the base at `syncedHead`, and is refused when the forge reports it merged at the pre-sync `head` (decision
  17); a legacy item with `syncedHead` null passes when the forge reports its change request merged into the base at
  its `head`, and is refused when the forge reports it merged at another head (decision 17); a legacy item is refused for a request still open, one merged into another base, one merged at another head,
  an item with no change request, and a forge with no `get`; a merge-commit record behaves as
  `test_lock_only_move_applies_the_default_archive_and_keeps_merged_shas` pins today.
- **Interruption**: a move on a squash-merged base stopped after publication reconciles once, as
  `test_retry_after_publication_transitions_the_writer_and_reconciles_once` does for merge commits; the fallback's
  forge read failing mid-resume changes nothing and the next resume completes.
- **Abandon**: from `merging` with a conflict open, from `applied`, and from `prepared`; each leaves the remote and
  the record byte-identical, leaves the checkout's HEAD, index and `MERGE_HEAD` as they were, prints that phase's
  own undo step, and the supervisor's pending-move check passes after. From `published`, with the remote already at
  the prepared head, with the remote moved to a commit that is neither the old head nor the prepared head, and from
  another checkout than the intent's, it refuses. A second `--abandon` says there is no pending move.

Pins that move: the `lead-sync` parser no longer requires `--merge`, so any test that reads its usage; the guide
sentences above where a corpus pin holds them; the command row in `skills/run-delivery/SKILL.md`, which
`test_every_command_the_guide_names_exists` (`RunDeliveryAdoptionGuideTests`) reads. The guide's "## Updating an
integration base" heading stays: `PeerWordingTests` in `tests/test_run_delivery_peers.py` reads its recipe from it.

### V26-3951. Grant a region at the lane's fork point when the file hasn't changed since

Lane 2, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/region_ownership.py`,
`skills/run-delivery/SKILL.md`, `tests/test_region_claims.py` and `tests/test_region_grants.py`.

Design: in `mapped` and `carry_span`, when the claim's base is not an ancestor of the target but the target is an
ancestor of the claim's base, compare the claimed path's mode and blob at both. Identical: the span is returned as
recorded. Different: refuse, naming the commits between the target and the claim's base that changed the path, and
say the two ways out (the lane merges the base, or the lead regrants at the lane's fork). Histories that diverged keep
today's refusal and words. Nothing recorded changes: a claim keeps the base the lead named. The region paragraph of
`skills/run-delivery/SKILL.md` says a grant made after a lane forked holds for that lane while the file is unchanged.

What the rule does not reach, and the refusal must still say well: a claim `settle` carried to a landing, or
`lead-own --carry` moved, sits after the lane's fork on a file that landing changed, so it is refused (see How it
works today). Before the story has an aligned round, `base-merge` refuses, so "the lane merges the base" is not a way
out the lane can take through the tool then. The refusal therefore leads with the way out that always holds, the
lead's regrant at the target (the lane's fork, which the helper knows), and names merging the base as the way out
once the story has an aligned round. It stays in the helper's words, so this story changes no file outside its
list.

Acceptance criteria:

1. A grant made at a base that adds only unrelated commits after a lane's fork passes that lane's `review-prepare`
   and `handoff`.
2. A grant at a base where the claimed path changed since the lane's fork is still refused, naming the change.
3. A claim whose base and the lane's fork have diverged is refused as today.
4. The recorded claim, and the coordinates a revocation matches it by, are unchanged.

Test scenarios:

- **Helper** (`tests/test_region_claims.py`): `mapped` and `carry_span` each return the recorded span for a claim
  ahead of the target with the file identical; refuse naming the commit for a file changed between them, and for a
  mode change, where the range between them also holds a commit touching only another path, which the refusal does
  not name. Only the `carry_span` case in `CarryTests`
  (`test_a_carry_is_refused_across_unrelated_history_or_a_mode_change`) is a diverged history, and it stays green
  unchanged, refused as today. The `carve` case in `CarveTests`
  (`test_a_carve_is_refused_whole_when_a_claim_on_the_path_does_not_map_or_gives_overlap`) is a claim ahead of its
  target on a changed file (`self.base` adds a header line to `f.txt` over its parent `self.old`), so its expected
  refusal moves to the new words naming that commit, and this story updates that assertion.
- **Commands** (`tests/test_region_grants.py`, in `GrantLinesTests`' fixture): the lead pushes a commit touching
  another file, grants at the new base, and the lane forked before it passes `review-prepare` and `handoff`; with a
  commit that touches the claimed file, both refuse, name it and lead with the regrant at the lane's fork;
  `lead-own --revoke-region` with the same `--base` still finds the claim.
- **Queue**: the queue maps to the base it syncs with, so its verdict is unchanged; one existing `RegionDiffTests`
  case is read to confirm, and not edited.

### V26-3949. Let a lane bring a story onto a new base after review without reworking the merge

Lane 2, tier 2, after V26-3951. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `tests/test_run_delivery.py`,
`tests/test_orchestration_state.py` and `tests/test_journal_kinds.py`.

Design:

- **After the fact.** `lead-authorize-base-merge KEY --reviewed R --base B --merge M` takes one `--base`. It checks
  that M is a commit on the story's branch, that its parents are exactly R (or a head already carried from R) and B,
  in that order, and that B is on the delivery base and outside R's history. It skips the "checkout still at the
  reviewed head" refusal, prints the paths the merge itself changed beyond its parents (its resolutions), and journals
  `base.merge.authorized` with `merge: M`. Without `--merge` the command is unchanged.
- **Verifying.** `verify_base_merge` accepts a merge with no trailer when an authorization for that reviewed head
  names it as `merge`, compared as that exact commit, never by its parents or its base parent alone. An untrailered
  merge whose covering authorizations name another commit as `merge` refuses with "did not authorize", naming the
  merge they name. Every other check stays, the delta check included: the story's own change must read the same
  after the merge as before. `base_merge_evidence` needs no new rule for the authorization, since it is journaled
  before the hand-off, but it needs one for the carry's shape (see Granted lines).
- **Claims at the new base.** `check_base_merge_delta` maps a claim to the pre-merge base only when the claim's base
  is in that base's history, or V26-3951's rule holds. A claim granted between the two bases is checked at the new
  base alone. The mapping from the old base to the new one is the same `mapped` that refused in the setup-content
  delivery once a sibling story's landing in the same file had released its spans ("repeated lines make the span's
  mapping ambiguous"); the story's own delta can read the same while a claim fails to map. The hand-off then refuses
  as now, naming the claim and the lead's regrant at the merged-in base, and a test pins that case.
- **Granted lines.** After the last authorized merge, `verify_base_merge` allows further commits when every hunk from
  that merge to the head lies inside a region claim of the lane whose base is one of the merged-in base commits or
  later on the delivery base. A lane claim at an older base, its fork or any base before the merged-in one included,
  does not count. The existing `change_report` judges it, with the merge M as its base, and `change_report` maps
  every claim to M through `mapped`. A claim at the last merge's base parent B maps to M directly, since B is M's
  parent. A claim granted at a later base B' is not in M's history, nor M in its, so it would hit the
  diverged-history refusal; it reaches M in two steps instead (decision 18): `mapped` to B first, where V26-3951's
  identical-file rule applies because B is an ancestor of B', then from B to M, as `check_base_merge_delta` already
  chains two `mapped` calls. When the first step refuses (the file changed between B and B'), the hand-off refuses,
  naming the lead's regrant at B. A hunk outside, a whole-file change, or a mode change refuses as now ("review the
  new head"). Lines a released sibling span left unclaimed are outside every claim, so they refuse too, naming the
  lead's grant. The hand-off records the paths as `grantedPaths` in its `carry` and prints them with their line
  counts. `base_merge_evidence` today refuses a merge object with any key but `reviewed` and `baseCommits` and returns
  a carry without the field, so it accepts an optional `grantedPaths` and returns it. `accept_named` rebuilds the
  carry from `reviewed` and `baseCommits` alone and takes `grantedPaths` from its rerun of `verify_base_merge`, which
  it requires to equal the carry's, as it does for `baseCommits` today; it never feeds the journaled `grantedPaths`
  back into the rebuild, so a hand-off that journals a list other than the one `verify_base_merge` finds is refused
  ("review carry refused").
- **Guide.** The base-merge paragraph in `skills/run-delivery/SKILL.md` and `adopting.md`'s operating rules gain the
  after-the-fact form and the granted-lines rule.

Acceptance criteria:

1. `lead-authorize-base-merge KEY --reviewed R --base B --merge M` accepts an existing merge M whose parents are R
   and B, and records it. A merge with other parents, or parents in the other order, is refused.
2. A hand-off whose only commit after review is that merge carries the review, with no trailer and no forced push,
   when the story's own change reads the same after it. A merge no authorization names is refused as today.
3. After an authorized merge, a change inside a region granted at B, or at a later base where the file is unchanged
   since B, passes `handoff` with no new review round, and the hand-off names the paths. A change outside such a
   region still needs a round.
4. A region granted at B no longer fails the hand-off's check of the merge itself.

Test scenarios:

- **Authorizing**: M with parents (R, B) is recorded with `merge`; parents (B, R), a third parent, a B inside R's
  history, a B off the delivery base, and an M not on the story's branch are each refused and journal nothing; a
  second merge authorized after the fact from the head the first carried.
- **Hand-off** (beside `test_authorized_base_merge_carries_the_review_at_hand_off`, in its fixture): an untrailered
  merge named by an authorization carries; the same merge with no authorization refuses with "did not authorize"; an
  after-the-fact merge whose resolution changed the story's own hunk refuses with the delta report; an authorization
  journaled with `merge: M`, and the lane hands off M2 instead, with the same parents and a different resolution in a
  file outside the story's change, refuses with "did not authorize" and journals nothing.
- **Granted lines**: lines inside a region granted at B, committed after the merge, hand off with `grantedPaths`, and
  `lead-accept` accepts that hand-off's carry; beside that pass row, a line added after the merge inside a lane claim
  granted at the reviewed head's fork, and one inside a lane claim granted after the fork but before B, each refuse
  with "review the new head", so the deny and allow sides meet at B; one line outside the region refuses; a region
  granted at a base older than the reviewed head's fork does not count; a new file after the merge refuses; a region
  granted at a base B' later than B, on a file unchanged between B and B', passes, and the same with the file changed
  between B and B' refuses, naming the regrant at B; a `candidate.handed` whose `carry.grantedPaths` differs from what
  `verify_base_merge` finds, once with a path missing and once with an extra path, is refused by `lead-accept` with
  "review carry refused".
- **Sibling landing**: a base merge across a sibling story's landing in a claimed file, whose spans were released,
  refuses at hand-off naming the claim that no longer maps and the regrant, and changes nothing recorded.
- **State tool**: a `candidate.handed` with `carry.grantedPaths` validates and its words still read; an authorization
  with `merge` validates; `test_base_merge_handoff_requires_authorization_for_its_review_and_each_parent` stays green.
- **Interruption**: an authorization journaled, then the lane pushes one more non-granted commit before hand-off:
  refused, and the authorization still serves once that commit is dropped.

Pins that move: the row for `base.merge.authorized` in `tests/test_journal_kinds.py` (`candidate.handed`'s row
names only `carry?` and stays); the `carry` type under `types` in `journal-kinds.json`, whose `additionalProperties`
is false; the parser's usage line for `lead-authorize-base-merge`, the tool's module docstring and its row in
`skills/run-delivery/SKILL.md`.

### V26-3629. Let the lead move a running delivery onto its own integration base

Lane 1, tier 3, after V26-3839 and V26-3949. Characterization-first. Files:
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/adapters/`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/run-delivery/references/config.md`, `skills/delivery-views/scripts/views_common.py`,
`tests/test_run_delivery.py`, `tests/test_orchestration_state.py`, `tests/test_journal_kinds.py`,
`tests/test_journal_shape.py`, `tests/test_forge_adapters.py`, `tests/test_run_delivery_tool_commits.py`,
`tests/test_delivery_views_plan.py` and `tests/test_run_event_emission_corpus.py`.

It is characterization-first because the move changes what a running record, its lead checkout and its lanes'
checkouts say their base is. Those readings are captured on a default-branch fixture before anything changes.

Part A, asking at setup:

- `draft_delivery`'s refusal, and `Config.load_delivery`'s, name each served base once: `base.ref`, then each entry
  of `bases` that differs from it.
- The refusal is worded as the question to put to the operator: the default branch, where stories land one at a
  time, or a named branch matching a served pattern, reviewed into the default branch at close-out, with what each
  means for review, for conflicts with other deliveries and for the close. It offers only what the binding serves.
- `lead-setup` takes `--base-chosen-by WHO`. With several served bases it is required with `--base` or
  `--integration`; with one it is not asked for. The delivery file gets an approval `base`, done, naming the base and
  who chose it. A file drafted again keeps it.
- `skills/orchestrate-work/SKILL.md`'s and `skills/run-delivery/SKILL.md`'s setup steps tell the lead to ask, and
  never to pass a base the operator did not name.

Part B, the move, `lead-sync --to-integration BRANCH --reason TEXT`, from the lead checkout of a delivery whose base
is the binding's standing base:

- **Refusals, before anything is written:** the delivery already has an `integrationTarget`; BRANCH is not served,
  equals the default branch, or already exists locally or on the remote; a queue item is checking or merging, naming
  it; a base move is pending; the lead checkout is not clean at the published base.
- **What it does,** under the supervisor lock, the base's merge slot and the queue lock, with a pending intent and
  `--resume` as `--merge` has: creates BRANCH at the default branch's published tip, by epic 1's start rule: the lead
  checkout clean and at the fetched remote tip (`setup_start`'s checks, through `setup_head` and
  `remote_target_tip`). It does not go through `integration_checkout`, which refuses a key whose delivery file is
  already in the tree and would run epic 2's content check on a plan already delivering; it records neither
  `mergedAtSetup` nor `stackedOn`, since a move merges nothing and stacks on nothing. It commits there the delivery
  file with `baseBranch` and `integrationTarget` and the binding with `base.ref` set to BRANCH, as `lead-setup
  --integration` writes them; puts the lead checkout on BRANCH; publishes it; then reconciles the record once:
  `meta.baseHead`, `meta.integration`, and one `base.switched` entry with the reason. The record directory does not
  move. The plan log gets its `changed` entry. `--abandon` drops a move that has not published. `lead_sync`'s refusal
  of a delivery without `integrationTarget` stays for `--merge` only.
- **Landed stories** stay on the default branch. A later `lead-sync --merge` places them: by `landedSha`, or, for an
  item without one, by a change request merged into the branch the `base.switched` entry says the delivery left.
- **Open stories.** For each story with a hand-off or a pushed branch: its PR is retargeted to BRANCH through the
  forge's `retarget`; its lane checkout's recorded base is rewritten on this machine; a queued item is put back to
  queued. BRANCH starts at the story's own base plus two files no lane owns, so its merge base and its delta are
  unchanged, its aligned review stands at the same head, and the queue's sync brings the new base in. The command
  prints, per story, what was done and what the lane still does (nothing, or a manual retarget where the forge
  command can't). These steps are the move's last phase, after the record reconciles and before the intent is
  removed. Each is idempotent (a PR already on BRANCH, a lane base already rewritten, an item already queued is left
  as it is), so `--resume` re-runs them all.
- **Close-out** is an integration delivery's: `meta.integration` is what `lead-integrate` and the close read.
- **The old refusal** in `integration_checkout` ("use a new delivery key") names this command for a running delivery.
- **Forge.** `retarget` is added to `forge_github.py` and `forge_bitbucket.py`, to `ADAPTER_COMMANDS`, and to the
  contract in `config.md`. It refuses a PR that is not open and prints `{"url", "destination"}`.

Acceptance criteria:

1. A running delivery on the default branch moves its unlanded stories onto a new integration base with one command,
   keeping its key, record, landed stories and review evidence.
2. An open story's branch and PR follow the move, and an aligned review carries when the story's delta is unchanged.
3. The move is shown in the record and the plan, with its reason, and the close-out integrates the base into the
   default branch as for a delivery set up on one.
4. The move refuses, naming what blocks it: a candidate checking or merging, a pending base move, a branch that
   exists, a base the binding doesn't serve, a delivery already on an integration base.
5. An interrupted move resumes to one `base.switched` entry, and a move that has published nothing can be abandoned.
6. Setup asks the operator which base the delivery targets, the default branch or an integration branch, with what
   each means, and records the answer and who gave it with the delivery. With several served bases, `lead-setup`
   refuses a base given without who chose it.
7. The choices offered are exactly the binding's served bases (`base.ref` and `bases`), each named once, in the
   question and in `lead-setup`'s refusal.

Test scenarios:

- **Characterization first**: on a default-branch delivery with one story merged and one handed off, what the record,
  `doctor --delivery`, the lead checkout and the lane's `lane.json` say the base is.
- **Setup** (`RunDeliverySetupTests`): a binding with `base.ref` main and `bases` main and a pattern lists two names;
  no `--base` refuses with the question; `--base` without `--base-chosen-by` refuses; with it, the approval is
  drafted; a one-base binding asks for nothing; `--integration` with a branch outside the patterns refuses as now.
- **The move**: the happy path above, then `lead-wait`, `lead-accept` and a merge of the open story land it on BRANCH
  and leave the default branch untouched; the plan chapter shows the change; `lead-integrate` accepts its first fact.
- **Refusals**: each of criterion 4's, with nothing written and no branch created.
- **Interruption**: stopped after the branch is created, after the commit, after publication and before the record
  is reconciled, and after the record is reconciled and before the open stories are retargeted; each resumes to the
  same end, once. Abandoned before publication, the delivery runs on as before.
- **Forge**: `retarget` on both adapters against the adapter tests' fake forge: an open PR moves; a merged or closed
  one is refused; a repository's own forge command without it gets the printed manual step, and the move completes.
- **After the move**: `lead-sync --merge` on the moved delivery, its pre-move story squash-merged into the default
  branch, with and without `landedSha`.
- **Views**: the plan chapter renders a `changed` entry that names no story; the hosted snapshot of a moved record
  validates against the hosted schema unchanged.

Pins that move: `ADAPTER_COMMANDS`; the new kind's row in `tests/test_journal_kinds.py`, with `messaging: null`,
which that module requires of every kind outside its messaging table since operator messaging landed; its writer's
row in `tests/test_journal_shape.py`'s `INVENTORY`, its row in the guide's tracker table, and `REFERENCED_KINDS` in
`tests/test_run_event_emission_corpus.py` if skill text names it; the sentence listing the commands that commit, in
`config.md`, which `tests/test_run_delivery_tool_commits.py` pins; every test and fixture that runs `lead-setup` on a
binding with `bases`, which gains `--base-chosen-by`; the `lead-sync` and `lead-setup` rows of
`skills/run-delivery/SKILL.md`, and the `lead-setup` line of the tool's module docstring (which names no
`lead-sync`).

## Tracker changes before setup

- **V26-3839.** Replace its Acceptance Criteria with the eight above (they merge V26-3526's five and V26-3529's
  constraints and tests, and replace "falls back to today's head check" with the ruled fallback). Add to Test
  Scenarios the abandon, interruption and legacy-record rows above. Add the missing sections: Summary (its Problem
  and Outcome, with the ruling), Scope (recording, checking, abandoning, guides, audit; out of scope: a backport of
  `landedSha`), Dependencies (none; a record-shape change, so a release candidate), Labels (none). Its Compounding
  Opportunity stays.
- **V26-3951.** Settle the either-or in its Outcome: the claims check accepts the claim; `lead-own` records it as
  typed. Replace its Acceptance Criteria with the four above. Add the missing sections: Summary, Scope, Test Scenarios
  (above), Compounding Opportunity (None expected), Dependencies (none), Labels (none).
- **V26-3949.** Replace its Acceptance Criteria with the four above. In Expected Sensors replace
  `tests.test_review_base_reopening`, which tests the review skill's base reopening and reads none of this, with
  `tests.test_orchestration_state` and `tests.test_journal_kinds`, and drop `tests.test_region_grants` unless the lane
  adds a case there. Add the missing sections: Summary, Scope (with `grantedPaths` and `merge` named as record-shape
  changes), Test Scenarios (above), Compounding Opportunity (a solution note on granting at the merged-in base, if the
  delivery bears it out), Dependencies (V26-3951), Labels (none).
- **V26-3629.** Its criteria are a checklist under "Acceptance", which setup does not read: rename the heading to
  "Acceptance Criteria" and replace the list with the seven above. Settle its command name and its retarget either-or
  as decisions 8 and 10. Add the missing sections: Summary, Scope, Test Scenarios (above), Execution Posture
  (characterization-first), Expected Sensors (see Sensors), Compounding Opportunity (None expected), Dependencies
  (V26-3839, V26-3949; epic V26-4111), Labels (none). See Risks for the split.
- **V26-4113.** Its story list names V26-3949 before V26-3951; this plan runs V26-3951 first. No edit is needed for
  setup.

## Shared resources

- **Files both lanes change while both run,** each in its own functions, classes or sections, granted by the lead
  with `lead-own --region` and owned whole by neither:
  - `skills/run-delivery/scripts/run_delivery.py`: lane 1 has `lead_sync`, the base-move helpers around it and the
    `lead-sync` parser lines; lane 2 has `lead_authorize_base_merge`, `verify_base_merge`, `check_base_merge_delta`,
    the hand-off's carry lines, `accept_named`'s carry check and the `lead-authorize-base-merge` parser lines.
  - `skills/orchestrate-work/scripts/delivery_state.py`: lane 1 has `RUNNER_QUEUE`, `FIELD_MAP`'s `queue` entry and
    `merged_item`'s callers; lane 2 has `base_merge_evidence`.
  - `tests/test_run_delivery.py`: lane 1 has `BaseMoveTests`; lane 2 has the base-merge cases in
    `RunDeliveryCharacterizationTests`.
  - `tests/test_orchestration_state.py`: lane 1 has `SchemaAgreementTests` and `ReconcileTests`; lane 2 has
    `CarryReviewTests` and `FactsReviewReaderTests`.
  - `skills/run-delivery/SKILL.md` and `skills/run-delivery/references/adopting.md`: by section.
  Spans are granted one line wider than the edit, as the solution note
  `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md` says. Once V26-3949 merges, lane 1
  takes each file whole. Two wave-2 deliveries met what happens between: a story's spans released at its merge
  leave lines no lane claims, and the other lane's spans may then not map ("repeated lines make the span's mapping
  ambiguous"), stopping the queue and refusing a carve until the lead revokes and regrants by hand. The working rule
  in this delivery (decision 15): the lead grants a lane-2 story's spans with `--story`, and after the story lands
  gives the file back whole, to the lane that held it, at the landing, rather than carving. The next lane-2 story's
  spans are granted afresh at that landing. It is a rule the lead follows, not a code change.
- **Registries that can't be split by span.** The table in `tests/test_journal_kinds.py` and `INVENTORY` in
  `tests/test_journal_shape.py` are each one Python literal. V26-3949 and V26-3629 both change the first, which is
  why V26-3629 comes after V26-3949. Epic 6 changes both too; the second epic to integrate merges them by hand at
  `lead-integrate merged`.
- **`provenance.lock.json`** is a regenerable listing in the binding: each story refreshes it with
  `.venv/bin/python scripts/update-provenance.py`, and the queue regenerates it at sync. No story adds or removes a
  listed output: no script and no test module is added.
- **`catalog.json` and `profiles/`.** No skill gains or loses a file, so neither changes unless a story adds one; a
  story that does updates the catalog entry, each selected profile and the digest in the same change.
- **Epic 6** runs beside this one. It edits `merge_queue.py` (`run_checks` and `rerun_on_base`; this epic edits
  `merge`), `run_delivery.py` (`suite_run` and a new `lead_known_failure`; this epic edits `lead_sync` and the
  base-merge functions), `delivery_state.py`, `journal-kinds.json`, `schemas.json`, `orchestration-guide.md` and
  `skills/orchestrate-work/SKILL.md`, and adds `check_failures.py` to `provenance.lock.json`. The second of the two to
  integrate takes the first's merge at `lead-integrate merged`, as the program plan says. Neither can take the
  other through `lead-sync --merge` before this epic's release is applied (see Record shape and release).
- **Epic 2** is still running on `integrate/setup-content` and changes `integration_checkout`, `lead_setup`,
  `draft_delivery`, `lead_init`, `lead_push`, `lead_plan` and the tracker snapshot's schema. V26-3629 changes the same
  setup functions. Once this epic's base holds a squash-merged story, `lead-sync --merge` can't bring main in, so
  epic 2's changes reach it only at `lead-integrate merged`; V26-3629, in tier 3, runs on a base that cannot hold
  them. It reads `draft_delivery` and `integration_checkout` as epic 2's integration branch has them when it starts,
  keeps its edits to its own lines there, and names in its hand-off what it assumed of epic 2.
- **The machine.** Suite and gate runs are serialized by the delivery's machine claims. No test binds a fixed port.

## Record shape and release

This epic changes record shapes, so its release goes out as a candidate first, is applied here, and is promoted on the
same commit.

- **Record field:** `landedSha` on a merged queue item (V26-3839). A generation before this one refuses a record that
  holds it, so the lead applies the candidate and moves the writer (`lead-upgrade-writer`, or the base move's own
  transition) before any queue writes it.
- **Journal data:** an optional `merge` on `base.merge.authorized`, and an optional `grantedPaths` on the `carry` a
  `candidate.handed` holds (V26-3949).
- **Journal kind:** `base.switched` (V26-3629). `meta.integration` keeps its shape and gains a second writer.
- **Delivery file:** no new field. An approval with the id `base` (V26-3629); `baseBranch` and `integrationTarget`
  set on a delivery that had neither.
- **Binding and `run-delivery.json`:** no new key.
- **Adapter contract:** a new forge operation, `retarget` (V26-3629). A repository's own forge command need not
  answer it.
- **Machine-local, not a record:** the pending-move file gains the switch's own intent.

Until this release is applied here, no epic in the program runs `lead-sync --merge` on a base that holds a
squash-merged story. That still holds at `e7ab22a3`: `lead_sync` is unchanged and this binding squash-merges, so it
binds this epic's own base, epic 6's and epic 2's.

The release is wave 3's, carrying epic 6's shape changes too (the failure shape, a journal kind for an excused check,
a state field for known failures), so the candidate is cut once both epics are on main.

## Sensors

Per story, from the repository root, after `python3 scripts/bootstrap-test-environment.py`:

- **V26-3839:** `.venv/bin/python -m unittest tests.test_merge_queue tests.test_orchestration_state
  tests.test_own_deliveries`, and `.venv/bin/python -m unittest tests.test_run_delivery.BaseMoveTests
  tests.test_run_delivery.RunDeliveryAdoptionGuideTests tests.test_run_delivery_peers.PeerWordingTests`, for the
  guide, `docs/own-deliveries.md` and the command row it edits.
- **V26-3951:** `.venv/bin/python -m unittest tests.test_region_claims tests.test_region_grants`.
- **V26-3949:** `.venv/bin/python -m unittest tests.test_run_delivery.RunDeliveryCharacterizationTests
  tests.test_orchestration_state tests.test_journal_kinds`.
- **V26-3629:** `.venv/bin/python -m unittest tests.test_run_delivery tests.test_orchestration_state
  tests.test_forge_adapters tests.test_journal_kinds tests.test_journal_shape tests.test_run_delivery_tool_commits
  tests.test_delivery_views_plan tests.test_run_event_emission_corpus`.
- **Every story's acceptance:** the checks the lead's selection proposal names as readers of its changed paths,
  passed to `lead-accept --checks`; the lists above are the floor, not the whole.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`.
- **The epic,** on the integration candidate: `.venv/bin/python scripts/run-tests.py --workers 4 --budget
  tests/suite-budget.json`, and `python3 scripts/cut-release.py --version v0.0.0-rc.0 --out DIR`, as CI runs it, with
  DIR outside the checkout, exits 0 once bytecode under `skills/` is cleared.

The budget is not raised. `BaseMoveTests` already builds a release once in `setUpClass` and keeps one fixture per set
of settings through `kept_fixture`; the squash, legacy, abandon and switch cases add settings to that builder, at most
two more builds, and start no process the class doesn't already start. Region cases reuse `Repo` and `CommandCase` in
`tests/test_region_claims.py`. Queue cases add assertions to cases that already merge. If a run goes over, the story
that added the time makes its cases cheaper before it hands off.

## Approval handoffs

1. The operator rules on decisions 2 to 11, each marked proposed, and approves this plan after its review aligns.
   Decisions 13 to 18 are the lead's rulings of 2026-12-09 under the operator's delegation: recorded, not pending.
2. The tracker edits above are made, and the split under Risks is ruled on, before `lead-setup`.
3. Epic 1 has landed (met at `e7ab22a3`); V26-3629 re-reads epic 2's setup changes before it starts.
4. The operator approves cutting the release candidate, applying it here, and promoting it.

## Risks

- **V26-3629 is two stories.** Asking at setup (with the once-each list) and the move share no code and no test, are
  judged by different criteria, and the first is small and useful alone. A split is needed: file a new story under
  V26-4113 for part A, with criteria 6 and 7, and leave V26-3629 with 1 to 5. This is a tracker change for the
  operator; no key is invented here. Once it has a key, it gets its own heading and a row in lane 1, tier 3, before
  V26-3629. Until then both parts are planned under V26-3629.
- **What epic 1 left.** V26-4111 landed: `setup_start` is the one start rule, checked against the checkout setup
  runs in, and `integration_checkout` keeps the refusal for a key that already has a delivery file. Part B reuses the
  rule's checks without `integration_checkout` (see Part B). If a resumed move finds the lead checkout no longer at
  the default branch's tip, it resumes from its intent, as `--merge` does, rather than re-running the start check.
- **What epic 2 leaves.** `--base-chosen-by` joins `draft_delivery` after epic 2 has changed what it requires, and
  epic 2 is not on main when this epic starts. A second required flag on a several-base setup changes every fixture
  that sets one up; the story counts them first, on epic 2's integration branch as well as main.
- **Unreviewed lines.** Decision 7 lets lines the lead granted after review land with no lens having read them. The
  hand-off names them, and the lead's acceptance still stands between them and the queue. If the operator rules
  against it, criterion 3 of V26-3949 cannot be met as the ticket words it, and the ticket is changed instead.
- **The forge's word.** The fallback trusts the forge that a change request merged into the base. It is used only for
  an item with no `landedSha`, pinned to the recorded head, and a record made after this release never needs it.
- **Where the lead checkout is.** A default-branch delivery's lead may work in the operator's checkout, with its
  record under the delivery's lane folder, which then is not a worktree. Whether the move makes the worktree there or
  refuses and names the step is open; the characterization decides it, and the lane brings it to the lead before
  building.
- **A plan change that names no story.** Decision 9 assumes the plan chapter draws a `changed` entry with no subject.
  If `views_common.py` refuses one, the story adds what the chapter needs and says so at hand-off.
- **Region grants in six shared files** cost the lead a round-trip each, and each merge in lane 2 releases spans
  the other lane's may then fail to map (Shared resources). If they prove slow, the lead runs V26-3949 after V26-3839
  instead and grants whole files; the order in the table allows it.
- **Ticket sensors.** V26-3949 names `tests.test_review_base_reopening`, which does not cover this mechanism; see
  the tracker changes.
