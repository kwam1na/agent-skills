---
title: Judge a failed check correctly in the merge queue - Plan
type: feat
date: 2026-12-17
topic: queue-verdicts
reviewSlug: workflow-hardening-queue-verdicts
execution: code
status: approved
approved: 2026-12-17
---

# Judge a failed check correctly in the merge queue - Plan

## Goal

The merge queue, the supervisor's full run and the release rule blame a red result on the candidate, the base or the
environment correctly, and never call a sound base broken:

- a forge that is briefly unavailable, or a base that moves under a candidate, pauses or re-syncs the candidate and
  never marks the base broken;
- a diff-scoped check's base re-run runs over the candidate's scope, so failures the base already had are told apart
  from new ones;
- a base re-run that timed out, deferred, or failed other tests than the candidate failed gives no break;
- after a clean sync the queue checks the review the lead accepted rather than waiting for a review of the sync commit;
- a suite whose only failures are known flakes (named tests the change doesn't touch, never a whole check) goes on, to
  a merge or a release tag, without a rerun, and any other failure still holds;
- a full run that deferred for lack of a slot is unverified, not broken, and runs again;
- a stopped batch keeps its passed checks, a candidate accepted while a turn waits for slots joins that turn, and an
  exclusive claim at the head of the machine's line no longer stalls every short run behind it.

This is epic 2 of the workflow hardening program (`docs/plans/workflow-hardening/plan.md`) and answers epic V26-4248.
Its stories are V26-4226, V26-2073, V26-4230, V26-3355, V26-4136, V26-4225, V26-4229, V26-3608, V26-3607, V26-4075 and
V26-4184. Pins V26-3494 to V26-3501 are already pinned or fixed at the base and close as obsolete (see Tracker changes
before setup).

## How it works today

Read from main at `5dcc2dfd` (the program plan's commits on `faf58bc3`, linear-v4.12.0 applied). Functions are named
by file; line numbers are left out because they move.

**The base re-run and its verdict (V26-4226, V26-2073).**

- `Runner.check_watched` in `skills/orchestrate-work/scripts/merge_queue.py` runs the selected checks through
  `Runner.run_checks`, then calls `Runner.classify` with every failed or timed-out check.
- `classify` re-runs a failed check on the base only when every path its `argv` and `cwd` name exists unchanged on the
  base. It calls `Runner.rerun_on_base` with those checks and always ends by raising `Stop("check_failed")`.
- `rerun_on_base` runs each check whole in a checkout of the base head, with the context's `head` set to the base head
  and `baseHead` unchanged. Per check, `results` gets `passed`, `failed`, `known`, `not_judged`, `not_started` or
  `not_on_base`. A run that `stopped_run` reads as stopped (a signal, or an exit from 129 to `128 + NSIG - 1`) ends the
  re-run with no verdict through `Runner.rerun_stopped`, which puts the candidate back once per pair of heads and stops
  it as `base_rerun_stopped` the second time.
- Any other failed base run (`failed_run`: a timeout, or any non-zero exit, `75` included) that `known_cover` doesn't
  excuse raises `Stop("base_broken")`. The queue journals `base.broken` and stops serving until `base.repaired`
  (`QUEUE_STOPPING`). Which tests the base failed is not compared with the tests the candidate failed.
- No check declares a scope. A check that computes its own scope from the diff against `{baseHead}` sees an empty diff
  on the base checkout, covers nothing and passes, so the verdict is always `candidate_failed`.
- The placeholders a check's argv may use are `PLACEHOLDERS` (`candidate`, `branch`, `head`, `expectedHead`, `base`,
  `baseHead`, `treeSha`, `ref`, `workRoot`, `checkMode`), each a whole element, filled by `Context.element`.
- Already delivered: `lead-known-failure` (`lead_known_failure` in `run_delivery.py`, `known_cover` in the queue)
  excuses named failures of any check, with a reason and a repair, and lapses when the base moves other than by the
  queue's own landing. V26-4226's "known-failure exception works for any check" is that.
- The batch path calls `classify` only for a culprit found first (`found == 1` in `Runner.batch_round`), and only
  `base_broken` or `base_rerun_stopped` from it changes the culprit's stop.

**Flakes (V26-4230).**

- `Runner.flake_refs` reads the binding's `flakes`, else the record's `liveFlakes` at the base head. A declaration
  without `tests` covers the whole check. A failure all of whose ids a declaration covers is retried once, in
  `run_checks` and in `rerun_on_base`, journaled `check.retried`. The retry must pass.
- `lead_flake` in `run_delivery.py` writes `liveFlakes` (dropping declarations at other base heads) and journals
  `flake.declared`. `--test` is optional.
- `lead_suite` and `suite_run` run the binding's `fullHealth` and record `passed`, `over-budget`, `failed` or
  `unreadable` in `<delivery>.suite.jsonl` and, with an integration step, `integration.suite`. `suite_failures` names
  failures from `fullHealthReports` or the binding's failure pattern. Nothing reads declared flakes there, and a failed
  run exits non-zero.
- The supervisor's post-merge `fullHealth` (`run_full_health`, `record_full_health`) journals `base.broken` on a
  failure unless `flaky_tests` re-runs the named tests alone and they pass (`fullHealthRerun`), when it journals
  `base.flaky`. V26-4191 records a test that fails alone, so that rerun can't pass for it.
- `AGENTS.md`'s release paragraph lets a flaky failure through only when "it passes when rerun on its own at the
  tagged commit", and `docs/product-generation.md` repeats it. `tests/test_declared_mechanics_corpus.py` pins the
  `AGENTS.md` sentence.
- `selection.readers` in this repository's binding maps changed paths to the catalogue checks that read them; a
  catalogue id is a test module (`tests.test_x`), so a failure id `tests.test_x.Class.test_y` belongs to it.

**A full run that never ran (V26-3355).**

- `run_full_health` runs the argv under `in_detached_checkout`, and any non-zero exit is `failed`, so a runner that
  defers for a shared slot and exits non-zero journals `base.broken` (source `fullHealth`). In this repository the
  run's machine claim (`claim_full_health`) waits uncapped, so the deferral comes from the run's own command, as it
  did in the adopter where the item was seen. `machine.py` already uses exit 75 (`EX_TEMPFAIL`) for a capped wait that
  ended unadmitted, and the forge adapters use 75 for a transient failure.
- `post_merge_step` runs `fullHealth` once per base head; `full_health_results` reads the latest result at a head.

**Forge errors and base moves (V26-4225).**

- `ready`, `merge` and `reviewGate` run through `run_argv` in `Runner.merge` and `Runner.review_gate`. A non-zero exit
  stops the candidate as `ready_refused`, `merge_refused` or `review_not_current`. None of these stops the queue. The
  candidate step (`Runner.resolve`) refuses as `candidate_unresolved`.
- The forge adapters exit 75 on a timeout, a connection error, a 429 or a 5xx. Only `pr-review-current --wait` and
  `pr-review --wait` retry it (`retried` in `run_delivery.py`), and at the deadline they refuse with exit 2. This
  repository's own binding calls `gh` for `ready` and `merge`, which never exits 75.
- After the forge merges, `Runner.merge` refuses as `merged_unverified`, a queue-stopping reason that journals
  `base.broken`, when the merged head's tree isn't the synced tree or its first parent isn't the base head it fetched.
  A commit that lands on the base from outside the queue between that fetch and the forge's merge does both.
- `Runner._run_one` re-syncs once after a `base_moved` stop (more when a base move carries checks, `carry_plan`). A
  second move stops the candidate as `base_moved`, and only a new hand-off or the lead's requeue takes it again.
- `Runner.stopped` journals nothing for a stop with `requeued` set (it only puts the row back), so a pause has no
  cause in the record.

**The review gate after a sync (V26-4229).**

- `Runner.merge` moves the lane's branch to the synced head, runs `ready`, then `review_gate` at the synced head, then
  `merge`, all under the merge slot. `pr-review-current --head {expectedHead} --wait` (`review_gate` in
  `run_delivery.py`) waits up to `review.pr.waitSeconds` for the pipeline's review of that head, and refuses with
  exit 2 whether the review never arrived, the pipeline failed or a gate is unmet (`Silent` exits 3).
- A sync is checked by `Runner.compare_with_review`: the synced tree must equal the reviewed head merged with the base,
  outside the regenerable paths. `Runner.merge_in` resolves conflicts only in regenerable paths.
- The lane side the ticket names is delivered: `base-merge` and `check_base_merge_delta` carry a lane's review across
  an authorized, clean base merge whose story delta reads the same
  (`test_a_lane_merges_the_base_before_hand_off_and_the_review_carries` in `tests/test_run_delivery.py`).

**A stopped batch (V26-4136).** `Runner.check_watched` writes a `stoppedRun` for a lone candidate stopped by a failed
check (`stopped_record`), and `stopped_reuse` reads it on a re-queue at the same handed head, base head and synced
tree. `batch_round` sets each member's stage with `drop=("stoppedRun",)`, writes no record for the culprit or for the
members it puts back, and `check_tree` reads only the lane's evidence (`reusable`). The guide's list of runner-written
fields (`orchestration-guide.md`, its first section) doesn't name `stoppedRun`; `RUNNER_QUEUE` in
`delivery_state.py` does.

**A listed path taking the candidate's side (V26-3608).** `Runner.merge_in` asks `listing_side` of each conflicted
path with a listing. When the base's listing equals the merge base's and the candidate's doesn't, it takes the
candidate's version of the file whole; the regenerators then refresh its digests. Whatever else the base changed in
that file is dropped unseen. `Runner.verify_shared_outputs` already proves, in a fresh worktree, that a version of a
shared output is what the generators make from a tree.

**Hand-off conflict refusals (V26-3607).** `check_base_conflict` in `run_delivery.py` refuses a merge-tree exit other
than 0 or 1, a listed path absent at one side, and a listing that isn't a JSON array.
`test_a_head_that_conflicts_with_the_base_is_refused_at_hand_off_and_told_to_merge_it` pins the absent path and the
non-array listing; nothing pins the merge-tree error exit.

**The machine's line (V26-4075, V26-4184).**

- `admission` in `skills/orchestrate-work/scripts/machine.py` is strictly first come, first served: any earlier
  waiting claim blocks a later one, and an exclusive claim waits for the machine to drain. `waiting_line` says how
  many slots are in use and free, not what blocks. `Ledger.reading` lists running and waiting claims.
  `_own_claim_waits` in `delivery_state.py` gives `lead-wait` a claim that has waited long, and `wake_words` in
  `run_delivery.py` prints "claim X has waited N seconds".
- `serve` calls `Runner.claim_turn(waiting)` (`Ledger.acquire`, which waits) with the queued subjects it read, then
  `run_command("batch" if several else "run", waiting)`. A candidate accepted during the wait waits for the next turn.
  `Claim.resize` changes only a running claim's slots.

**Pins overtaken (V26-3494 to V26-3501).** Each was re-read at `5dcc2dfd`; see Tracker changes before setup. V26-3498
is closed and not taken.

Notes in `docs/solutions/` that bear on this work: `best-practices/a-stopped-base-rerun-is-not-a-broken-base-2026-11-14.md`
(a re-run with no verdict is not a break, which decisions 6 and 15 extend),
`best-practices/one-merge-slot-for-each-base-2026-11-15.md` (the gate wait happens under the slot) and
`best-practices/qualifier-sensors-read-the-real-machine-ledger-2026-11-25.md`.

## Scope

**V26-4226: a diff-scoped check's base re-run covers the candidate's scope.** A check declares `scope: "diff"` and
takes the scope as a file; the base re-run runs it over the candidate's paths on the base tree; failures are compared
by id; every candidate failure already on the base is `pre_existing`, which doesn't stop the candidate unless the check
is `strict`; doctor flags a diff check that can't take a scope; views say how many failures are new.

**V26-2073: attribute a red check to the base or the environment.** In this repository's merge queue, a base re-run
that timed out or exited 75 gives no verdict, and one whose failures share no test with the candidate's is
`unrelated` and breaks nothing. Athena's `gate` command is out of scope (decision 4).

**V26-4230: known flakes proceed.** One judgement, in `check_failures.py`, says whether a run's failures are all known
flakes. The queue lets a check through on it, `lead-suite` records `flaky` and exits 0, the supervisor's full run
journals `base.flaky` without a rerun, and `AGENTS.md`, `docs/product-generation.md` and the skills say the release
and delivery rule.

**V26-3355: a deferred full run is unverified.** A `fullHealth` run that exits 75 journals `base.unverified`, breaks
and repairs nothing, and runs again at the same head on the next pass.

**V26-4136: a stopped batch keeps its passed checks.** The batch writes each member's stopped-run record and reads one
back, and the guide names `stoppedRun`.

**V26-4225: a forge error or a base move is not a broken base.** Forge steps that exit 75 are retried, then the
candidate goes back to the queue as `forge_unavailable`. A commit that lands from outside the queue during a merge is
recorded beside the merge. A candidate the base keeps moving under goes back to the queue. Each pause is journaled
with its cause.

**V26-4229: carry the review across a clean sync.** Where the binding allows it, the gate checks the reviewed head
before the branch moves, and a sync with no conflicted path needs no new review. A review that doesn't arrive in the
wait stops the candidate saying so, and the wait shows on the checking panel.

**V26-3608: a listed path takes the candidate's side only when the base changed nothing the regenerators don't
write.**

**V26-3607: pin the hand-off's merge-tree error refusal.**

**V26-4075: backfill short claims behind a waiting head.** A later claim that fits now and ends before the head could
start is admitted; no claim is backfilled once the head has waited `BACKFILL_SECONDS`; `status` and `lead-wait` name
what blocks a claim.

**V26-4184: a candidate accepted while a turn waits for slots joins it.**

## Decisions recorded here

The operator's rulings, from the program plan:

1. **Known flakes proceed, in deliveries and releases** (program decision 6). A failure counts as a known flake only
   when it is a named test that an open flake ticket, or a `lead-flake --test` declaration on the delivery, matches,
   and the candidate or release doesn't change that test or the paths it reads. A whole-check declaration excuses
   nothing. At a release tag on the default branch only an open flake ticket applies. Any other failure holds the
   merge or the tag. The tag's annotation names each such failure and its ticket.
2. **Candidate first** (program decision 4). This epic changes record shapes, so its wave goes out as a candidate.
3. **The base is asked at setup** (program decision 1).

The lead's rulings of 2026-12-17, under the operator's standing grant for this program:

4. **V26-2073 applies here in its outcome, not its code.** It was filed against Athena's harness `gate`
   (`packages/cli/src/commands/gate.ts`, `gate.reported`), which the program puts out of scope as Athena work. Its
   outcome, a red result attributed to the base tree or the environment before it is reported, is this repository's
   merge queue base re-run, and this epic delivers it there (decisions 5 and 6). Athena's gate takes it in its own
   epics. Its ticket is rewritten to this scope.
5. **Exit 75 means no verdict, everywhere this epic reads an exit.** A check run on the base, a `fullHealth` run and a
   forge step (`candidate`, `ready`, `reviewGate`, `merge`) that exits 75 (`EX_TEMPFAIL`) reached no verdict for a
   transient reason. It is never a failure of the tree. The guide states it once, for adopters' runners.
6. **The base re-run's verdict for a fixed-scope check.**
   - A base run that timed out, or exited 75, gives no verdict: `rerun_on_base` takes the `rerun_stopped` path, so the
     candidate goes back once per pair of heads and stops as `base_rerun_stopped` the second time. A hang that is the
     base's is still found by the post-merge full run.
   - A base run whose failures and the candidate's are both complete lists (decision 8) and share no test is
     `unrelated`: the failure stays the candidate's (`candidate_failed`), no `base.broken` is journaled, and the base's
     own failing tests stay on the row's `baseRerun` for the lead to read. A base that is really broken in those tests
     fails them for the next candidate too, where the lists overlap.
   - A base run that fails a test the candidate failed, or whose failures can't be named completely on either side, is
     judged as today: `base_broken`.
7. **A diff-scoped check.**
   - The binding marks a check `"scope": "diff"`; absent, or `"fixed"`, it runs as today. A diff check may set
     `"preExisting": "strict"`; the default is `"proceed"`.
   - The queue gives the scope as a file: a new whole-element placeholder, `{scopeFile}`, names a file outside the
     checkout holding the scope's paths, NUL-terminated and sorted, the shape `git diff -z --name-only` prints. A file,
     not arguments, because a scope can outgrow an argv. On the candidate's run the scope is the paths the candidate
     changes against the base head (`Runner.changes`) that exist in its tree; on the base re-run, the same paths that
     exist on the base. `run-checks`, a lane's run, writes it from its `--base` and `--head`.
   - A diff check whose argv lacks `{scopeFile}` can't take a scope: it runs and is re-run as today, and `doctor` says
     so, naming it. `binding_errors` refuses `{scopeFile}` on a check that isn't `diff`, and `preExisting` on one that
     isn't.
   - Its base re-run compares failure ids (decision 8). Every candidate failure also failed on the base is
     `pre_existing`; any other is new. All `pre_existing`, with `proceed`: the check doesn't stop the candidate. With
     `strict`, or any new failure: `check_failed`, and the stop says "N new, M already failing on the main line" and
     names the new ones first. A diff check never yields `base_broken`: the base's own diff covers nothing, so by its
     own measure the base isn't broken.
   - A diff check's result depends on the base, so it is never reused from a lane's record or carried across a base
     move: `undetermined` counts it.
8. **Failures compare by id, only from complete lists.** A list is complete as `known_cover` already reads it: from a
   report, `more` 0, `totals.failed` (when given) equal to the listed count and no `unread`; with no report, the
   failure pattern's ids, of a run that names at least one. A timed-out run is never complete. Where either side is
   incomplete, nothing is `pre_existing`, `unrelated` or a known flake, and the queue judges as today.
9. **A pre-existing culprit in a batch lands first.** When a batch's culprit is found first and every failed check of
   its prefix run is `pre_existing` with `proceed`, the batch lands it alone, from that prefix run's record, and puts
   the rest back to queued. A later culprit stops as today; its lone re-queue gets the full judgement.
10. **One judgement of known flakes**, `known_flakes` in `skills/orchestrate-work/scripts/check_failures.py`, pure,
    called by the queue, `lead-suite` and the supervisor's full run. Given a run's failures, the declarations, the
    changed paths and the binding:
    - declarations are the binding's `flakes` entries and the record's `liveFlakes` entries that have `tests`; one
      without `tests` is ignored, so a whole-check declaration excuses nothing;
    - a failure is a known flake when a declaration's pattern fully matches its id, the declaration's check is the
      failure's check, and the change touches none of the test's paths. The failure's check is the check the run
      names; where a run names none (`lead-suite` and the full run read a pattern), it is the catalogue id that is a
      dotted prefix of the failure's id, and a failure with no such catalogue id matches no declaration and holds;
    - a test's paths are its module's file, found as the longest dotted prefix of its id that is a `.py` file in the
      tree the run checked, and every path pattern a `selection.readers` entry maps to the catalogue check whose id is
      a dotted prefix of the failure's id. Each caller's resolver reads that tree while it is readable, or at the
      commit with `git cat-file -e <commit>:<path>`. A failure whose module can't be found holds: what it reads is
      unknown;
    - the result is `proceed` only when the list is complete (decision 8), every failure is a known flake, and at
      least one failed. It names each flake with its declaration's reference, and each held failure with why.
11. **The change each caller compares.**
    - The queue: the candidate's changes against the base head (`Runner.changes`). Declarations: the binding's and
      `liveFlakes` at the base head, as `flake_refs` reads them.
    - `lead-suite`: the commit against its merge base with the record's integration target, else with the delivery's
      base branch. Declarations: the binding's and `liveFlakes` as the record holds them.
    - The supervisor's full run: the base head against the head of the latest `fullHealth` result that passed or was
      flaky, else against the base head `record.started` names. Declarations as `lead-suite`'s.
12. **The queue excuses first and retries second.** A failed check whose failures are all known flakes passes the
    candidate with no retry, journaled `check.excused` with `flake` naming the references; the row keeps `state:
    failed` with `flake`, as a known failure's keeps `known`, and its dependants run. Otherwise the retry is as today,
    for any declaration that covers the failure, whole-check declarations included: a retry that passes is a pass on
    the record, never an excuse, so decision 1 doesn't reach it. On the base re-run, failures that are all known flakes
    read as the base passing, as a known failure does there.
13. **`lead-suite` says `flaky` and exits 0.** A run whose failures `known_flakes` lets proceed records `result:
    flaky`, with `flakes` (`{id, ref}`) on the suite line and on `integration.suite`, prints "only known flakes
    failed: ..., name each and its ticket in the PR's Validation", and exits 0. Any other failure prints, for each, why
    it holds, and keeps the run's exit. Nothing reruns anything. `suite_run` resolves module paths inside `suite()`,
    while the detached checkout exists, or with `git cat-file` at the commit: `in_detached_checkout` has removed the
    checkout by the time `suite_failures` runs. `SUITE_FINISHED` in `run_delivery.py`, and `suitePasses` and the
    result-word maps in `skills/delivery-views/assets/line-map.js`, learn `flaky`, so a `flaky` `integration.suite` is a
    finished run that passes on the view and counts toward the expected seconds.
14. **The supervisor's full run proceeds on known flakes without its rerun.** A failed `fullHealth` whose failures
    `known_flakes` lets proceed is `flaky`: it journals `base.flaky` with `flakes`, and `flaky_tests` doesn't run. Any
    other failure goes to `fullHealthRerun` as today.
15. **A deferred full run.** A `fullHealth` run that exits 75 records `result: unverified` in the full-health log and
    journals `base.unverified` (`source: fullHealth`, `head`, `after?`, `detail`, the output's last 300 characters,
    which carry the holder's label when the runner prints it). It breaks nothing, repairs nothing and holds nothing at
    the close by itself. `full_health_results` reads an unverified head as one with no run, so the next pass runs it
    again. One `base.unverified` is journaled per head until a verdict comes; later deferrals at that head go only to
    the log. `run_full_health` and `record_full_health` leave `unverified` entries out of `before`, as
    `full_health_results` does, so the repair test (`latest`) and `merge_words`' `journalThrough` read the last
    verdict: a pass after a failure and a deferral journals `base.repaired`.
16. **The release rule.** `AGENTS.md`'s paragraph becomes, in substance: a failure doesn't hold a release when it is a
    known flake, a named test an open flake ticket names, in a test module the release doesn't change since the
    previous version tag, reading no path the release changes; a whole check or module named flaky excuses nothing; no
    rerun is needed; the tag's annotation names each such failure and its ticket; any other failure holds the tag until
    it is diagnosed. No delivery's declaration applies at a tag. `docs/product-generation.md` says the same. The
    person tagging checks the ticket is open; no tool reads the tracker for it.
17. **Forge steps retry exit 75, then pause the candidate.** The candidate step, `ready`, `merge` and `reviewGate` are
    tried again on exit 75, after 5 seconds doubling to at most 60, until the binding's new `forgeRetrySeconds`
    (default 300, at most 3600) have passed. Still 75: the candidate goes back to the queue as `forge_unavailable`,
    with the step and its last line, the base untouched, and serve takes it again on a later turn. A `merge` that exits
    75 is first checked: when the base now holds the synced tree on the base head, the candidate is merged.
18. **A commit landing beside a merge is no break.** When the forge's merge lands on a base that moved after the fetch,
    the base head it checked is an ancestor of the merged head's first parent (`git merge-base --is-ancestor`), and
    the merged tree equals `git merge-tree --write-tree` of that first parent and the synced head, the candidate is
    merged: `candidate.merged` gains `beside`, the commits between the base head it checked and the first parent, and
    the queue goes on. The ancestry test keeps `beside` to commits added on top of the checked base; a rewritten base
    is not one. The post-merge full run checks the combination at the new head. Any other first parent or mismatch is
    `merged_unverified`, as today.
19. **A base that keeps moving puts the candidate back.** When `_run_one` has spent its re-sync and the base moves
    again, the candidate goes back to the queue as `base_moved` instead of stopping, so no lead action is needed. The
    requeue is decided before `prepared` settles the stop through `stopped`: once the re-sync is spent, the step
    `_run_one` hands `prepared` re-raises a `base_moved` stop with `requeued` set, so `stopped` writes it as a pause.
    The raises in `check` and `merge` are unchanged.
20. **A pause is journaled.** A stop with `requeued` set whose reason is `forge_unavailable` or `base_moved` journals
    `candidate.stopped` with `requeued: true`, its reason and detail, as a batch's put-back already does. Other
    requeued stops (`base_rerun_stopped`, `batch_tree_mismatch`) keep what they journal today.
21. **The review carry is the gate at the reviewed head.** A binding's `reviewGate` may set `"carry": "clean-sync"`.
    Then, when `git merge-tree --write-tree <handed head> <base head>` exits 0 (the sync conflicted nowhere) and the
    synced head passed `compare_with_review`, `Runner.merge` runs the gate with `{expectedHead}` the handed head,
    before the branch moves, and not at the synced head. That checks the review the lead accepted is still current,
    on the forge, now. It journals `review.gate.carried` (`from` the handed head, `to` the synced head, `base`). A
    sync with any conflicted path, regenerable ones included, never carries. A batch member carries by the same test
    against the base head it lands on. Without `carry`, nothing changes. No new queue row field: the test is
    recomputed at merge time.
22. **The gate's exits.** `pr-review-current` exits 4 when its wait ended before every required review arrived, and 75
    when its last forge call failed transiently; other refusals keep exit 2, and `Silent` 3. The queue words exit 4 as
    "the review of <head> didn't arrive within N s" (`review_not_current`), and exit 75 as decision 17's. While the
    gate runs, the checking panel shows a step "review at <head>" with its start.
23. **Not taken from V26-4229.** Merging a head that lacks the base is declined: the queue merges only a head that
    contains the base it checked, which `merged_unverified` and `base_moved` guard. A base move during the wait
    re-syncs as today; with the carry, that re-sync needs no new review. The lane side is delivered (see How it works
    today).
24. **Not taken from V26-4225.** The shared forge rate budget is epic 6's (V26-4228). This epic's retries stay inside
    one step.
25. **A stopped batch's records.** The culprit's `stoppedRun` holds the passed checks of its failing prefix run, at
    that run's tree; each member put back after a failed check holds the whole batch run's passed checks, at the whole
    batch's tree. `check_tree` reuses a pass from any member's record whose handed head, base head and tree all match
    the tree it checks, through the reader `stopped_reuse` already uses, made one function for both paths. A lone
    re-queue reads it as today, so a first culprit's record, whose tree a lone sync reproduces, is reused alone too.
26. **The base's side of a listed path.** Before `merge_in` takes the candidate's side of a conflicted listed path, it
    asks `verify_shared_outputs` whether the base's version is what the regenerators make of the base's tree from the
    merge base's version. When it isn't, the base changed more than the regenerators write, and the sync stops as
    `source_conflict` naming the path. Lead inputs aren't run for the base's side.
27. **Backfill.** `admission` admits a later non-exclusive claim ahead of the first waiting claim (the head) when:
    - it fits the slots free now;
    - it has a measured estimate (an unmeasured one waits);
    - it is expected to end by the head's shadow time, or it fits in the slots the head won't need then. Whether it
      ends in time is judged from the slowest passed run that `estimate_from` already holds for it, not the median,
      so a claim that usually runs long isn't admitted on its typical time. The shadow time is the earliest moment, by
      running claims' expected ends, when the head fits (for an exclusive head, when every running claim has ended). A
      running claim with no expected end makes the shadow time the head's enqueue time plus `BACKFILL_SECONDS` (1800);
    - the head has waited less than `BACKFILL_SECONDS`. After that, backfill stops until the head starts.

    Only the head is protected, as in EASY backfill. It is admitted `admittedBy: "backfill"`, recorded in the history.
    A backfilled claim that overruns even its slowest run is not stopped: the head waits for it, and once the head has
    waited `BACKFILL_SECONDS` no new claim is backfilled ahead of it.
28. **What blocks a claim is said.** `Ledger.reading` gives each waiting claim `blockedBy`: the head it waits behind,
    and what that head waits on, or the running claims holding the slots. `waiting_line`, `machine.py status`,
    `_own_claim_waits` and `wake_words` say it, as "behind exclusive <label> (delivery D), which waits on <label>".
29. **A waiting turn takes joiners.** `serve` requests the turn's claim without waiting, then polls it. Between polls it
    reads the queue again; a candidate newly queued and taken by serve's own filters (not pending, the named repair
    alone while the base awaits repair) joins the turn, the claim's slots follow the larger set, and a `turn.joined`
    entry names it. Once the claim is admitted the members are fixed, and `run_command` runs them, as a batch when
    there are several. `Claim.resize` changes a waiting claim's slots, in either direction, keeping its place.
30. **Three lanes.** Lane 1 owns the check run and the base re-run (`run_checks`, `classify`, `rerun_on_base`,
    `batch_round`, `check_tree`), `check_failures.py`, `lead-suite` and the supervisor's full run. Lane 2 owns the
    merge step and the sync (`merge`, `review_gate`, `resolve`, `_run_one`, `stopped`, `merge_in`, `build_batch`,
    `land`) and `pr-review-current`. Lane 3 owns `machine.py`, `serve` and `claim_turn`. No function is edited by two
    lanes except `binding_errors`, where lanes 1 and 2 each add the checks for their own keys, in blocks of their own
    (see Shared resources).

## Out of scope

- Athena's `gate` command and its run-event payloads (decision 4).
- A shared forge rate limiter or backoff across processes (epic 6, V26-4228).
- Merging a head that lacks the base (decision 23), and the lane side of V26-4229 (delivered).
- Changing which checks a candidate runs, the reader map's contents, or the selection proposal (epic 5).
- A timed-out check's record and its log (epic 5, V26-4237, V26-4238).
- Pushing stops to the lead or changing `lead-wait`'s wake rules (epic 3). This epic only adds words to a wake it
  already makes.
- The test runner, the suite budget's numbers and every load-flake item (epic 1).
- Making this repository's `ready` and `merge` call an adapter that exits 75: they call `gh`, and stay as they are.
- Changing which claims are exclusive, or the ledger's capacity rules.

## Finish line

1. A fixture diff-scoped check: the base fails it on path A, a candidate changes A and adds nothing, and the candidate
   merges with `pre_existing` on its base re-run and no `base.broken`; with one new failure it stops naming that one
   and the pre-existing count; with `strict` it stops; a fixed check is judged exactly as at `5dcc2dfd`; `doctor`
   names a diff check without `{scopeFile}`.
2. A base re-run that times out, or exits 75, puts the candidate back once and journals no `base.broken`; one whose
   failures share no test with the candidate's stops the candidate as `check_failed` and journals no `base.broken`;
   one that fails a test the candidate failed still stops the queue as `base_broken`.
3. The deny side holds in the queue, in `lead-suite` and in the supervisor's full run, each proved by a row: a
   whole-check flake declaration excuses nothing; a failure in a flake-declared test the change touches, by its module
   or a path its readers name, holds; a failure no declaration matches holds; an incomplete failure list holds.
4. With every failure a known flake: the queue merges the candidate with `check.excused` naming the flake and no
   retry; `lead-suite` records `flaky` and exits 0; the full run journals `base.flaky` with `flakes` and no rerun.
5. `AGENTS.md` and `docs/product-generation.md` state decision 16's rule; a corpus pin holds its words, and absence
   pins hold that no skill in the profile and neither document still asks for a passing rerun of a known flake.
6. A `fullHealth` that exits 75 journals `base.unverified`, no `base.broken`, keeps the queue serving, and runs again
   at the same head on the next pass, whose verdict is journaled; a pass after a failure and a deferral journals
   `base.repaired`.
7. A two-candidate batch that stops on one check, re-queued at the same heads and base, runs only the check that
   didn't pass; after a base move it runs every check. The guide names `stoppedRun`.
8. A forge step exiting 75 is retried; still failing, the candidate goes back as `forge_unavailable` with the queue
   serving and the base healthy, and merges on a later turn once the step answers. A commit landing from outside during
   the merge is recorded as `beside`, with no `base.broken`; a base rewritten under the merge, or a moved base that
   receives a tree that isn't the combination, is `merged_unverified`. A candidate the base moves under twice goes back
   to the queue, journaled, not stopped.
9. With `carry: "clean-sync"`, a clean sync merges after the gate passes at the handed head, journaling
   `review.gate.carried`; a sync with a conflicted path runs the gate at the synced head; a gate that exits 4 stops the
   candidate saying the review didn't arrive in its wait.
10. A conflicted listed path whose base version the regenerators don't reproduce stops as `source_conflict`; one they
    do takes the candidate's side as today. A merge-tree error exit at hand-off is refused, pinned.
11. Behind an exclusive claim waiting on a running 4-slot claim with an expected end, short measured claims that end
    before it are admitted by backfill; a long or unmeasured one waits; the exclusive claim starts when the running
    claim ends; a backfilled claim that overruns its slowest run makes the head wait for it, and once the head has
    waited `BACKFILL_SECONDS` no new claim is backfilled; `status` and `lead-wait` name what blocks.
12. A candidate accepted while a single-candidate turn waits for slots is checked and merged in that turn, as a batch,
    with `turn.joined`; one accepted after the claim is admitted waits for the next turn.
13. Every new kind and field is in the registry, the schemas and the guide, and every journal-kinds pin passes.
14. The full suite passes inside `tests/suite-budget.json`, with no number in it raised.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4226, V26-2073, V26-4230, V26-3355, V26-4136 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/check_failures.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/references/config.md`, `skills/delivery-views/assets/line-map.js`, `AGENTS.md`, `docs/product-generation.md`, `tests/test_merge_queue.py`, `tests/test_check_failures.py`, `tests/test_run_delivery.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_declared_mechanics_corpus.py`, `tests/test_orchestration_state.py`, `tests/delivery_views_page/line-map-failures.test.mjs`, `tests/delivery_views_page/line-map-integration.test.mjs`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 2 | V26-4225, V26-4229, V26-3608, V26-3607 | `skills/orchestrate-work/scripts/merge_queue.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/references/config.md`, `tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/`, `provenance.lock.json` |
| 1 | 3 | V26-4075, V26-4184 | `skills/orchestrate-work/scripts/machine.py`, `skills/orchestrate-work/scripts/merge_queue.py`, `skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_machine.py`, `tests/test_merge_queue.py`, `tests/test_lead_wait.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/`, `provenance.lock.json` |

Every path exists at `5dcc2dfd`. No new module, script or test module is added, so no catalogue entry, registry list or
lock output is added by hand. Shared files are split by function under Shared resources.

## Stories

### V26-4226. Run a diff-scoped check's base re-run over the candidate's scope, and tell pre-existing failures from new ones

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/check_failures.py`, `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/references/adopting.md`, `skills/delivery-views/assets/line-map.js`,
`tests/test_merge_queue.py`, `tests/test_check_failures.py`, `tests/test_run_delivery.py`,
`tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`tests/delivery_views_page/line-map-failures.test.mjs`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 7 to 9.

- `PLACEHOLDERS` gains `scopeFile`. `binding_errors` and `selection_errors` accept `scope` and `preExisting` on a
  check, with decision 7's refusals; `check_definition` in `delivery_state.py` counts `scope` and `preExisting`, since
  they change how the check runs and is judged; `undetermined` counts a diff check.
- `run_checks` writes the candidate's scope file under the run's work folder and sets `{scopeFile}` for diff checks;
  `rerun_on_base` writes the base's; `run_records` (`run-checks`) writes its own from `--base` and `--head`.
- One pure helper in `check_failures.py`, `complete_ids(failures, found, timed_out)`, returns a run's failure ids or
  None when its list isn't complete. `known_cover` and this story both call it.
- `rerun_on_base` gains the result `pre_existing` for a diff check, holding the counts; `classify` returns without a
  stop when every failed check is `pre_existing` with `proceed` and nothing was skipped; otherwise it stops as today,
  with the stop naming new failures first and the pre-existing count. A diff check never sets `broken`.
- A queue row's check gains optional `preExisting` (`{count, ids}`, ids bounded at `STOP_FAILURES`). The line map's
  failure rows say "N new, M already failing on the main line".
- `batch_round`, for a first culprit that `classify` lets through, lands it alone (decision 9).
- `doctor` lists each diff check without `{scopeFile}`, as a warning.

**Extension pins this story owns.** `rerunVerdict` gains `pre_existing` and `rerunResults` gains `pre_existing`, with
vectors reaching `base.rerun.finished`'s new head. The binding schema's check (three places, as for `report`) gains
`scope` and `preExisting`; the state schema's queue check gains `preExisting`. `ContractTests` placeholder lists move
with `PLACEHOLDERS`.

**Test scenarios.** In `CheckVisibilityTests` and `KnownFailureTests`, on the adopter they build, with a fixture diff
check whose script fails per listed path with a `FAIL: <path>` line. The batch rows go in `StoppedBaseRerunTests`,
which already runs batches through `run_command("batch", ...)`, since `BatchTests` is lane 2's.

- The base fails on A; the candidate changes A, adds nothing: merged, `base.rerun.finished` verdict `pre_existing`, no
  `base.broken`, the row's `preExisting` count.
- The same plus one new failure on A: `check_failed`, the stop naming the new failure and the count.
- The same with `strict`: `check_failed` with the count.
- A diff check whose candidate failures can't be named completely (11 with 10 listed): `check_failed` as today, no
  `pre_existing`.
- A diff check whose base re-run passes: `candidate_failed`.
- A diff check that others need, `pre_existing`: its dependants were skipped, so it stops as today.
- A candidate that adds a path: the base's scope file leaves it out, and the candidate's has it.
- A fixed check: every existing `CheckVisibilityTests` row passes unchanged.
- A diff check is never reused from a lane's record or carried.
- A diff check without `{scopeFile}`: re-run as today; `doctor` names it. `{scopeFile}` on a fixed check is refused.
- Batch: a first culprit whose only failure is `pre_existing` lands, and the rest go back to queued.
- Batch: a three-member batch whose culprit is the second or third member, with only `pre_existing` failures, stops
  as today (its lone re-queue gets the full judgement) and doesn't land from the prefix record.
- Page: a stopped row shows "1 new, 62 already failing on the main line".

### V26-2073. Attribute a red check to the base tree or the environment before calling the base broken

Lane 1, tier 1, after V26-4226. Characterization-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/adopting.md`,
`tests/test_merge_queue.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 4 to 6 and 8.

- First pin what holds: a base re-run failing a test the candidate failed stops the queue as `base_broken`; a stopped
  base re-run puts the candidate back (`StoppedBaseRerunTests` stays green unchanged).
- In `rerun_on_base`, a base run that timed out or exited 75 joins the `stopped` path with its own words ("timed out
  on the main line, which says nothing of it", "deferred (exit 75)").
- A failed base run whose ids and the candidate's are complete and disjoint records `unrelated` and doesn't set
  `broken`; the verdict is `candidate_failed`.
- The guide states decision 5's meaning of exit 75 once, for checks, the full run and forge steps.

**Extension pins this story owns.** `rerunResults` gains `unrelated`, with a vector.

**Test scenarios.** In `StoppedBaseRerunTests` and `CheckVisibilityTests`.

- A candidate failing `test_a` whose base re-run fails `test_b` only: `check_failed`, result `unrelated`, no
  `base.broken`, the base's ids on the row's `baseRerun`.
- The same with the base failing `test_a` and `test_b`: `base_broken`.
- A base re-run that reports 11 failures and lists 10, none of them the candidate's: `base_broken`, no `unrelated`.
- A candidate that reports 11 failures and lists 10, with the base failing a disjoint listed test: `base_broken`, no
  `unrelated`.
- A base re-run that times out: the candidate goes back once; a second time at the same heads, `base_rerun_stopped`;
  never `base.broken`.
- A base re-run that exits 75: as a timeout.
- A base re-run exiting 1 with no ids the pattern reads: `base_broken`, as today.
- `test_a_rerun_that_fails_by_itself_still_breaks_the_base` stays green: its exits (1, 128, `128 + NSIG`, 255) name no
  test, so they are judged as today.

### V26-4230. Proceed past a suite whose only failures are known flakes, without waiting on a rerun

Lane 1, tier 1, after V26-2073. Test-first. Files: `skills/orchestrate-work/scripts/check_failures.py`,
`skills/orchestrate-work/scripts/merge_queue.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/delivery-views/assets/line-map.js`, `tests/delivery_views_page/line-map-integration.test.mjs`, `AGENTS.md`,
`docs/product-generation.md`, `tests/test_check_failures.py`,
`tests/test_merge_queue.py`, `tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`,
`tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_declared_mechanics_corpus.py`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 1 and 10 to 16.

- `check_failures.known_flakes` holds the judgement, pure: no git, no clock. Each caller passes the changed paths, the
  declarations, the catalogue ids (for a run that names no check) and a resolver from failure id to paths that reads
  the tree the run checked. The queue's resolver reads its checkout; `suite_run`'s resolves inside `suite()` or with
  `git cat-file` at the commit, and `run_full_health`'s with `git cat-file` at the commit, since their detached
  checkouts are gone when the failures are read (decision 13).
- The queue: `run_checks`' finish asks it before `flake_refs`; a `proceed` journals `check.excused` with `flake` and
  marks the row; otherwise the retry is as today. `rerun_on_base` asks it of a failed base run, with no change, before
  its flake retry.
- `check.excused` takes either `repair` or `flake` (a list of references), exactly one; its words are cased on which.
  The row's check gains `flake`.
- `suite_run` asks it of a failed run's `suite_failures`; `suiteResult` gains `flaky`; the suite line and
  `integration.suite` gain `flakes`. `lead_suite` exits 0 for `flaky`. `SUITE_FINISHED` gains `flaky`, and a `LeadSuiteTests` row pins that a `flaky` run's
  time counts in `suite_started`'s `expectedSeconds`.
- The line map: `suitePasses` and the result-word maps in `line-map.js` learn `flaky`, so a `flaky`
  `integration.suite` reads as passed, doesn't hold the rejoin, and counts toward the expected seconds.
- `run_full_health` asks it before `flaky_tests`; `record_full_health` journals `base.flaky` with `flakes`.
  `base.flaky`'s words say "known flakes, tracked at ..." when `flakes` is present.
- Docs: `AGENTS.md` and `docs/product-generation.md` take decision 16. The guide's integration and release steps,
  `skills/orchestrate-work/SKILL.md`, and `skills/run-delivery/SKILL.md`'s `lead-suite` and `lead-flake` rows say
  decisions 12 and 13; `lead-flake`'s row says `--test` is what lets a known flake proceed, and a declaration without
  it only earns a retry. Per `AGENTS.md`'s rule on withdrawing an allowance, every skill in the profile is searched by
  meaning for the rerun requirement ("passes when rerun", "rerun on its own", "passing rerun", "re-run alone" for a
  flake), and each hit is changed or kept with a reason in the lane's hand-off.

**Extension pins this story owns.** `check.excused`'s row in `TABLE` (`repair?`, `flake?`), `base.flaky`'s
(`flakes?`), `integration.suite`'s (`flakes?`), with vectors for every bracket; `suiteResult` gains `flaky`;
`tests/test_journal_shape.py`'s inventory gains no write (the new facts ride existing writes). The `AGENTS.md` pin in
`tests/test_declared_mechanics_corpus.py` moves to decision 16's words, beside absence pins for "passes when rerun on
its own at the tagged commit" and "its passing rerun" in `AGENTS.md`, `docs/product-generation.md` and the profile's
skills. The pin's proof follows `AGENTS.md`: mutate the text and refresh its digest together.

**Test scenarios.**

- `known_flakes`, in-process in `tests/test_check_failures.py`. The allow side: every failure matched by a
  test-scoped declaration, with a changed path that is neither the test's module nor a path its readers name:
  `proceed`, naming each reference; and a run that names no check, whose failure's check is the catalogue id that is
  a dotted prefix of its id and equals the declaration's: `proceed`. The deny side, each its own row: a whole-check
  declaration matching the check; a matched test whose module file the change touches; a matched test a
  `selection.readers` path the change touches reads; a failure no declaration matches beside a matched one; an
  incomplete list (11 failures, 10 listed); a report `unread`; a timed-out run; a failure id whose module file doesn't
  exist; a test-scoped declaration whose pattern matches the id but whose check differs from the failure's check; a
  declaration whose pattern is a strict prefix of the failing id (`...test_a` against `...test_a_more`); a run that
  names no check, where the declaration is on another catalogue check than the one whose id prefixes the failure's;
  a complete report with zero failures from a failed run; a run that names no check, with a test-scoped declaration
  whose pattern fully matches a failure id that no catalogue id prefixes, its module file present and untouched,
  which holds and says that no catalogue check owns the failure. Each holds and says why.
- Queue, in `KnownFailureTests`: a candidate whose only failure is a `lead-flake --test` flake it doesn't touch merges
  with `check.excused` (`flake`), no `check.retried`, no base re-run. The same failure with a whole-check `lead-flake`:
  retried as today, and when the retry fails, `check_failed`. The same test changed by the candidate: retried, and on
  a failed retry, `check_failed`. The same test where the candidate changes a path the binding's `selection.readers`
  maps to its module: retried, and on a failed retry, `check_failed`. A failure no declaration matches:
  `check_failed`, no retry. A declared flake in an incomplete list (11 failures, 10 listed): no `check.excused`,
  `check_failed` as today.
- Base re-run: failures all known flakes read as passing for that check; the candidate stops `candidate_failed`.
- `lead-suite`, in `LeadSuiteTests`: a run whose only failures are declared flakes records `flaky` with `flakes`,
  exits 0 and prints the Validation line. The deny rows each record `failed` and keep the run's non-zero exit: a
  whole-check declaration; a declared test whose module the commit touches; a declared test a path its readers name
  that the commit touches reads; a failure no declaration matches; an incomplete list (11 failures, 10 listed); a
  failed run with a complete, empty failure list; and an integration branch carrying two commits, the first of which
  touches the declared test, so the compared range from the merge base reaches it.
- Full run, in `FullHealthRerunTests`: known flakes journal `base.flaky` with `flakes` and run no rerun. A
  whole-check declaration, a touched test (by its module), a test a touched readers path reads, an unmatched failure
  and an incomplete list (11 failures, 10 listed) each go to `fullHealthRerun` or `base.broken` as today. Two merges:
  the first touches a flake-declared test and its full run fails; a second, unrelated merge's full run fails the same
  test and is not `flaky`, because the compared range still reaches back to the last passing head.
- Page, in `tests/delivery_views_page/line-map-integration.test.mjs`: a `flaky` `integration.suite` doesn't read as
  failed, doesn't hold the rejoin, and its time counts toward the expected seconds.
- Corpus: the new `AGENTS.md` pin and the absence pins.

### V26-3355. Journal a deferred full run as unverified and run it again, not as base.broken

Lane 1, tier 1, after V26-4230. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/adopting.md`,
`tests/test_run_delivery_supervisor.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`,
`tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 5 and 15. `run_full_health` reads exit 75 before `flaky_tests`; `record_full_health` writes
`unverified` and journals `base.unverified` once per head; `run_full_health` and `record_full_health` leave
`unverified` entries out of `before`, so a pass's repair test and `merge_words` read the last verdict; `full_health_results` and `post_merge_step` treat an
unverified head as unrun; the close-out words name an unverified head as "not yet verified". The guide's post-merge
paragraph and `adopting.md` say a runner defers with exit 75.

**Extension pins this story owns.** A new kind, `base.unverified`: a row in `TABLE`, vectors for every bracket,
`messaging: null`, the guide's kinds table, the line map's history only if a piece's history shows base health (it
doesn't today, so no row there); `tests/test_journal_shape.py` gains `record_full_health`'s one write of it.

**Test scenarios.** In `SupervisorPostMergeTests` and `FullHealthRerunTests`, on their fixtures.

- A `fullHealth` that exits 75: `base.unverified` with head and detail, no `base.broken`, serve keeps taking work.
- The next pass at the same head runs it again; a pass journals `base.verified`, a failure `base.broken`.
- Two deferrals at one head journal one `base.unverified`.
- A `fullHealth` that exits 1: `base.broken` as today.
- A deferral after a standing `fullHealth` break repairs nothing.
- `fullHealth` fails at H1, a repair merges at H2, the H2 run defers, then the next pass at H2 passes: it journals
  `base.repaired`, which answers the break, and the queue serves again.

### V26-4136. Keep a stopped batch's passed checks for its re-queue, and name stoppedRun among the runner's fields

Lane 1, tier 1, after V26-3355. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py`,
`tests/test_declared_mechanics_corpus.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 25. `batch_round` builds the records from `Member.item` before its `drop`, and from each probe's
`Result`, and sets them on the culprit's stop (through `self.stopping`, which `stopped` already writes for
`check_failed`) and on each member it puts back. `stopped_reuse` becomes the one reader, taking the members and the
tree; `check_tree` calls it after `reusable`. The guide's runner-written fields name `stoppedRun`.

**Test scenarios.** In `StoppedRunReuseTests`, on the batch fixtures `BatchTests` builds.

- A two-candidate batch whose first member fails one check: re-queued at the same heads and base, the batch runs only
  that check, and notes the reused ones.
- The same after the base moves: every check runs, and the note says the base moved.
- The culprit re-queued alone: its sync's tree equals its prefix tree, so it reuses its passes.
- A changed selection: every check runs.
- Corpus: the guide's field list names `stoppedRun`.

### V26-4225. Retry forge errors and take unrelated base moves without calling the base broken

Lane 2, tier 1, not blocked. Characterization-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/references/schemas.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/run-delivery/references/adopting.md`,
`skills/run-delivery/references/config.md`, `tests/test_merge_queue.py`, `tests/test_journal_kinds.py`,
`tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 5 and 17 to 20, 24.

- First pin what holds: `ready_refused`, `merge_refused` and `review_not_current` stop only the candidate; a merged
  head with another tree on the base it fetched is `merged_unverified`.
- One helper, `forge_step`, runs a step and retries exit 75 within `forgeRetrySeconds`, with the clock and sleep the
  runner's seams already give tests. `resolve`, `merge`'s `ready` and `merge`, and `review_gate` call it. Still 75:
  `Stop("forge_unavailable", ..., requeued=True)`.
- `merge` checks a merge that exited 75 by the merged-tree test before deciding; `merge` takes decision 18's `beside`
  path, ancestry test first, before `merged_unverified`.
- `_run_one` turns the last `base_moved` into a requeued stop, deciding it before `prepared` settles the stop: once
  the re-sync is spent, the step it hands `prepared` re-raises `base_moved` with `requeued` set (decision 19).
- `stopped` journals decision 20's requeued stops.
- `binding_errors` accepts `forgeRetrySeconds`.

**Extension pins this story owns.** `reason` gains `forge_unavailable`; `candidate.merged` gains `beside?`, with
vectors. `candidate.stopped`'s words already read `requeued`.

**Test scenarios.** In `ReviewGateTests`, `MergeRefusalDetailTests` and `CarriedBaseMoveTests`, with the fixture forge
scripts those classes use made to exit 75 a set number of times.

- `ready` exiting 75 twice, then 0: merged, no stop, no `base.broken`.
- `merge` exiting 75 throughout: the candidate goes back as `forge_unavailable`, journaled, the queue serving another
  candidate; once `merge` answers, a later turn merges it.
- `merge` exiting 75 after it landed: merged.
- The candidate step exiting 75 throughout: `forge_unavailable`, not `candidate_unresolved`.
- A commit pushed to the base inside the `before_merge` seam's window, then the forge merging on top: merged with
  `beside`, no `base.broken`, the queue serving.
- A forge merge that lands another tree on the base it fetched: `merged_unverified`, as today.
- A commit pushed to the base inside the `before_merge` window, then the fixture forge landing a tree that differs
  from the merge-tree of that commit and the synced head: `merged_unverified`, `base.broken`, no `beside`.
- The base rewritten under the merge window (force-pushed to drop a commit the candidate was synced and checked on),
  then the forge merging on top with a tree equal to the merge-tree of its first parent and the synced head:
  `merged_unverified`, no `beside`.
- A base moved twice under a candidate: back in the queue, journaled `base_moved` with `requeued`; the next turn
  merges it.

### V26-4229. After a sync, carry the accepted review across a clean sync, and say when a review didn't arrive

Lane 2, tier 1, after V26-4225. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`, `skills/run-delivery/references/config.md`,
`tests/test_merge_queue.py`, `tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`,
`tests/fixtures/journal-kinds/vectors.json`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 21 to 23.

- `merge` decides the carry before `move_branch`: the binding's `reviewGate.carry`, then the merge-tree test; a carry
  runs `review_gate` at the handed head there and skips it after `ready`. `land` passes the member's handed head, so a
  batch member is judged the same way.
- `review_gate` maps exits 4 and 75 to decision 22's words and sets the checking panel's review step.
- In `run_delivery.py`, `review_gate` (the `pr-review-current` command) raises exit 4 for a pending read at the
  deadline and 75 for a transient last call; its usage text, `skills/run-delivery/SKILL.md` and `config.md` say the
  exits.
- `binding_errors` accepts `reviewGate.carry`.

**Extension pins this story owns.** A new kind, `review.gate.carried`: `TABLE`, vectors, `messaging: null`, the guide's
kinds table; `tests/test_journal_shape.py` gains `merge`'s write of it.

**Test scenarios.** In `ReviewGateTests` and `BatchTests`; in `tests/test_run_delivery.py`, the `pr-review-current`
rows beside the existing ones, on their fixture forge.

- `carry` set, a base move with no conflict: the gate runs once, at the handed head, before the branch moves;
  merged; `review.gate.carried` from handed to synced.
- `carry` set, a conflict in a regenerable path: the gate runs at the synced head.
- `carry` set, the review at the handed head no longer current: `review_not_current`, the branch never moved.
- No `carry`: the gate runs at the synced head, as today.
- A batch member with `carry`, clean against the base it lands on: carried.
- A batch with `carry` whose second member is clean against the starting base but conflicts with the first member's
  change, in a regenerable path so the sync completes: the gate runs at the second member's synced head, and no
  `review.gate.carried` is journaled for it.
- The fixture gate exiting 4: the stop says the review didn't arrive within its wait. Exiting 75: decision 17.
- While the gate runs, the checking panel holds the review step with its start.
- `pr-review-current --wait` with a review that never posts exits 4; with the forge answering 75 at the deadline,
  exits 75; with a failed pipeline, 2.

### V26-3608. Take the candidate's side of a conflicted listed path only when the base changed nothing the regenerators don't write

Lane 2, tier 1, after V26-4229. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py`, `catalog.json`, `profiles/`
and `provenance.lock.json`.

**Design.** Decision 26. In `merge_in`, after `listing_side` answers `candidate`, `verify_shared_outputs` runs with
the merge base, the base side's commit and that path, and its `shared_output_irreproducible` becomes `source_conflict`
naming the path and saying the base changed it beyond what the regenerators write. A generator failure stops as it
does today.

**Test scenarios.** In `RegenerableListingTests`.

- The base changed only digests of the listed file, the candidate added an output: the candidate's side, as today.
- The base also changed a field no regenerator writes: `source_conflict` naming the path; nothing pushed.
- The same in a batch: the member drops out with `source_conflict`.

### V26-3607. Pin the hand-off's refusal of a merge-tree error

Lane 2, tier 1, after V26-3608. Characterization-first. Files: `tests/test_run_delivery.py`.

**Design.** One row beside `test_a_head_that_conflicts_with_the_base_is_refused_at_hand_off_and_told_to_merge_it`: a
hand-off whose `git merge-tree` exits other than 0 or 1 (a fixture `PATH` shim for `git` on that call only, as the
module's other git shims do) refuses, saying `git merge-tree couldn't merge HEAD`. The absent-path and non-array rows
the ticket names exist.

### V26-4075. Let a short claim through while an exclusive claim waits for the machine to drain

Lane 3, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/scripts/machine.py`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/run-delivery/scripts/run_delivery.py`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/orchestration-guide.md`,
`tests/test_machine.py`, `tests/test_lead_wait.py`, `catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decisions 27 and 28. `admission` stays pure, taking the clock's now; `Claim.poll` and `_enqueue` pass it.
`estimate_from` also gives the slowest passed run it holds, and backfill judges a claim's end from that figure.
`BACKFILL_SECONDS` sits beside `POLL_SECONDS`. `admittedBy` gains `backfill` in the `machine-claim/1` schema. A pure
`blocked_by(mine, live, capacity)` feeds `reading`, `waiting_line` and `_status_text`; `_own_claim_waits` copies its
words into each claim wait, and `wake_words` prints them.

**Test scenarios.** In `AdmissionTests`, with `FakeClock`, and one row in `tests/test_lead_wait.py`.

- SHFT-7807's shape: an exclusive 1-slot claim waits on a running 4-slot claim with an expected end; six measured 1-2
  slot claims behind it, each whose slowest passed run ends before it, are admitted by backfill; the exclusive claim
  starts when the 4-slot claim ends, and no backfilled claim is running past that.
- A claim whose median ends before the head's shadow time but whose slowest passed run doesn't: waits.
- Overrun: a backfilled claim runs past its slowest passed run and past the head's shadow time. The head waits for
  it and starts when it ends; once the head has waited `BACKFILL_SECONDS`, no further claim is backfilled ahead of
  it.
- A long claim behind the exclusive head: waits.
- An unmeasured claim: waits.
- A running claim with no expected end: backfill only of claims ending before the head's enqueue time plus the bound.
- Starvation: a stream of short claims; once the head has waited the bound, none is admitted ahead of it, and it starts
  when the machine drains.
- A non-exclusive head needing 4 of 6 slots: a short claim ending after the head's shadow time and using slots the head
  needs then waits; one fitting in the spare slots starts.
- `status` and a claim wait's wake name "behind exclusive ... which waits on ...".

### V26-4184. Take a candidate accepted while a queue turn waits for machine slots into that turn's batch

Lane 3, tier 1, after V26-4075. Test-first. Files: `skills/orchestrate-work/scripts/merge_queue.py`,
`skills/orchestrate-work/scripts/machine.py`, `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_merge_queue.py`, `tests/test_machine.py`,
`tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/fixtures/journal-kinds/vectors.json`,
`catalog.json`, `profiles/` and `provenance.lock.json`.

**Design.** Decision 29. `Runner.claim_turn` gains a requesting form that doesn't wait; `serve` polls it, reading the
queue between polls with the filters it already applies, and resizes and relabels the claim when members join.
`Claim.resize` allows a waiting claim. `serve` journals `turn.joined` with the joining subjects and the turn's members,
and its log line says so.

**Extension pins this story owns.** A new kind, `turn.joined`: `TABLE`, vectors, `messaging: null`, the guide's kinds
table; `tests/test_journal_shape.py` gains serve's write of it.

**Test scenarios.** In `MachineClaimQueueTests`, on its held-claim fixture.

- A single-candidate turn waits behind a held claim; a second candidate is accepted during the wait; once the claim
  frees, one batch checks both and both land; `turn.joined` names the second.
- A candidate accepted after the turn's claim was admitted waits for the next turn.
- A candidate accepted while the base awaits repair doesn't join a turn of the named repair.
- `Claim.resize` on a waiting claim keeps its place in the line.

## Tracker changes before setup

**Close as obsolete**, each with its reason in the ticket:

- **V26-3494.** Pinned by `StoppedBaseRerunTests.test_a_batch_culprit_whose_rerun_is_stopped_goes_back_to_queued_and_the_rest_goes_on`.
- **V26-3495.** Pinned by `StoppedBaseRerunTests.test_a_rerun_that_fails_by_itself_still_breaks_the_base`, which runs
  exit `128 + signal.NSIG`; exits inside the range read as stopped in
  `test_a_rerun_whose_check_exits_137_with_no_signal_sent_reads_as_stopped`.
- **V26-3496.** Fixed: `name_repair` in `delivery_state.py` reads the journal inside `_tool_write`'s state lock, since
  `8f898c1f`.
- **V26-3497.** Pinned by `BaseRepairTests.test_a_base_repaired_by_hand_puts_back_what_the_break_stopped_and_serve_takes_them`:
  an unnamed fix merges while the base awaits repair, journals no `base.repaired`, and the stopped candidates stay
  stopped.
- **V26-3499.** Pinned by `test_select_warns_when_another_queued_selection_runs_the_same_check_id_differently`, whose
  last assertion selects against a stopped row and gets no warning.
- **V26-3500.** Pinned by `BaseRepairTests.test_naming_a_repair_is_refused_on_a_healthy_base_for_a_second_repair_and_for_a_row_not_queued`,
  which asserts a refusal of the named repair carries no named-repair words.
- **V26-3501.** Pinned by `BaseRepairTests.test_only_a_base_broken_break_names_the_head_a_repair_puts_back_at`.

**V26-2073.** Rewrite to this repository (decision 4). Summary: a red check in the merge queue is attributed to the
base tree or the environment before the base is called broken. Scope and acceptance criteria:

1. A base re-run that times out, or exits 75, gives no verdict: the candidate goes back once per pair of heads, and no
   `base.broken` is journaled.
2. A base re-run whose failures share no test with the candidate's, both lists complete, records `unrelated`; the
   candidate stops as `check_failed`; no `base.broken`.
3. A base re-run that fails a test the candidate failed, or whose failures can't be named completely, stops the queue
   as `base_broken`, as before.
4. The guide says exit 75 means no verdict, for checks, the full run and forge steps.

Out of scope: Athena's `gate` command and `gate.reported`. Execution posture: characterization-first. Expected
sensors: `tests.test_merge_queue`, `tests.test_journal_kinds`. Dependencies: V26-4226.

**V26-4226.** Remove the bullet "The known-failure exception works for any check" (delivered by `lead-known-failure`).
Add Summary, Scope, Test Scenarios (this plan's), Execution Posture `test-first`, Expected Sensors (this plan's) and
Dependencies "None". Acceptance criteria:

1. A check may declare `scope: "diff"`, taking its scope through `{scopeFile}`, and `preExisting: "strict"`. A binding
   without them is valid and behaves as before.
2. A diff check's base re-run runs over the candidate's changed paths that exist on the base. When every candidate
   failure also fails there, the verdict is `pre_existing` and, by default, the candidate isn't stopped.
3. A new failure stops the candidate as `check_failed`, naming it and the pre-existing count; `strict` stops it too.
4. A diff check never breaks the base, and is never reused from a lane's record or carried across a base move.
5. A fixed check is judged exactly as before.
6. `doctor` names a diff check that can't take a scope.
7. The live view says how many failures are new and how many were already failing.

**V26-4230.** Add Acceptance Criteria:

1. A failure is a known flake only when a test-scoped declaration (the binding's `flakes` with `tests`, or `lead-flake
   --test`) matches its id and the change touches neither the test's module nor a path its readers name; a
   whole-check declaration excuses nothing; any other failure holds.
2. The queue lets a candidate whose only failures are known flakes through without a retry, journaled `check.excused`
   with the flake's reference.
3. `lead-suite` records `flaky` and exits 0 when its only failures are known flakes, naming each and its reference.
4. The supervisor's full run journals `base.flaky` without a rerun when its only failures are known flakes.
5. `AGENTS.md`, `docs/product-generation.md` and the skills state the rule; at a release tag only an open flake ticket
   applies, and the tag's annotation names each such failure and its ticket. No skill still asks for a passing rerun of
   a known flake.

Add Test Scenarios (this plan's, the deny rows named), Execution Posture `test-first`, Expected Sensors and
Dependencies "V26-2073 (the same lane)".

**V26-3355.** Replace "suite slot" in Scope with "a deferral the run's own command reports, by exit 75"; criterion 1
names `base.unverified`. Change Expected Sensors to this plan's.

**V26-4136.** No change; this plan's scenarios add the culprit's lone re-queue.

**V26-4225.** Remove "Shared rate budget" (epic 6, V26-4228). Acceptance criteria:

1. A forge step that exits 75 is retried within `forgeRetrySeconds`; if it still fails, the candidate goes back to the
   queue as `forge_unavailable`, the base stays healthy, and the queue takes it again once the step answers.
2. A commit landing on the base from outside the queue during a merge is recorded beside the merge, with no
   `base.broken`.
3. A candidate the base moves under after its re-sync goes back to the queue rather than stopping.
4. Each pause is journaled with its cause, and the live view and history show it.
5. A merged tree that isn't the synced tree on the base it landed on still stops the queue as `merged_unverified`.

**V26-4229.** Remove "the lane side is consistent" and its acceptance row (delivered by `base-merge`'s carry), and the
stale-head merge (decision 23). Acceptance criteria:

1. With `reviewGate.carry: "clean-sync"`, a sync with no conflicted path merges after the gate passes at the reviewed
   head, before the branch moves, and journals the carry with both heads.
2. A sync with a conflicted path, or a binding without `carry`, runs the gate at the synced head.
3. A gate whose wait ends before the review arrives stops the candidate saying so; a forge error is decision 17's.
4. While the gate waits, the live view shows the review step and when it started.

**V26-3607.** Narrow to the merge-tree error exit: the absent-path and non-array refusals are pinned by
`test_a_head_that_conflicts_with_the_base_is_refused_at_hand_off_and_told_to_merge_it`.

**V26-3608.** Add Acceptance Criteria: a conflicted listed path takes the candidate's side only when the base's version
is what the regenerators make of the base's tree from the merge base's; otherwise the sync stops as `source_conflict`
naming the path.

**V26-4075.** Criterion 3 reads "a later claim with no measured estimate, or one expected to outlast the head's shadow
time and need its slots, still waits".

**V26-4184.** Criterion 3 names `turn.joined`.

## Shared resources

- **`merge_queue.py`.** Lane 1 edits `PLACEHOLDERS`, `binding_errors` and `selection_errors` for `scope`, `undetermined`,
  `run_checks`, `classify`, `rerun_on_base`, `known_cover`, `flake_refs`' caller, `stopped_reuse`, `check_tree`,
  `batch_round` and `run_records`. Lane 2's decision 19 change sits in `_run_one` alone; it edits neither `check`
  nor `prepared`. Lane 2 edits `binding_errors` for `forgeRetrySeconds` and `reviewGate.carry`, a new
  `forge_step`, `resolve`, `merge`, `review_gate`, `land`, `_run_one`, `stopped`, `merge_in`. Lane 3 edits `serve` and
  `claim_turn`. `binding_errors` is edited by lanes 1 and 2 in different keys' blocks: lane 2 appends its checks after
  lane 1's merge, or lane 1 after lane 2's, whichever is accepted second, with a region grant for its lines.
- **`run_delivery.py`.** Lane 1: `doctor`, `suite_run`, `lead_suite`, `suite_failures`, `run_full_health`,
  `record_full_health`, `full_health_results`, `post_merge_step` and `SUITE_FINISHED`. Lane 2: `review_gate`, `pr_review_current`, the
  usage text at the top of the file and the parser's `pr-review-current` entry. Lane 3: `wake_words`. Lane 1 changes
  no parser entry: `lead-flake`'s meaning is said in `skills/run-delivery/SKILL.md`.
- **`delivery_state.py`.** Lane 1: `check_definition`. Lane 3: `_own_claim_waits`.
- **`machine.py`.** Lane 3 alone.
- **`journal-kinds.json`, `schemas.json`, `vectors.json`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`.**
  Every lane adds entries: lane 1 (`pre_existing`, `unrelated`, `flaky`, `check.excused`, `base.flaky`,
  `integration.suite`, `base.unverified`), lane 2 (`forge_unavailable`, `candidate.merged.beside`, `review.gate.carried`),
  lane 3 (`turn.joined`, `admittedBy`). Each is an insertion at its own key; a conflict is resolved by keeping both
  sides, and the second lane's acceptance re-runs both modules.
- **`orchestration-guide.md`.** The kinds table gains rows from every lane, each at its kind's place. Lane 1's
  runner-written field list (V26-4136) and exit 75 paragraph (V26-2073), lane 2's merge step paragraph, lane 3's
  machine section.
- **`tests/test_merge_queue.py`.** Lane 1 adds to `CheckVisibilityTests`, `KnownFailureTests`, `StoppedBaseRerunTests`,
  `StoppedRunReuseTests`, `ContractTests`; lane 2 to `ReviewGateTests`, `MergeRefusalDetailTests`,
  `CarriedBaseMoveTests`, `RegenerableListingTests`, `BatchTests`; lane 3 to `MachineClaimQueueTests`. No class is
  edited by two lanes.
- **`tests/test_run_delivery.py`.** Lane 1: `RunDeliveryDoctorTests`. Lane 2: the `pr-review-current` rows and the
  hand-off conflict test's neighbour.
- **Epic 1 (suite budget), running beside this epic in wave 1.** Epic 1 owns `scripts/run-tests.py`,
  `tests/suite-budget.json` and its load-flake items' tests. This epic's lanes edit neither file, and edit no test
  method or class epic 1's items name (among them `SupervisorBackgroundHealthTests`, `HeldRunLockTests`,
  `SettledLockTests`, `LiveViewAddressTests`). Both epics add to `tests/test_merge_queue.py`,
  `tests/test_run_delivery_supervisor.py` and `tests/test_machine.py`, in different classes: this epic only adds
  cases to the classes named above, reusing their fixtures. If epic 1 moves a fixture or marks a class this epic adds
  to, whichever epic integrates second takes the other's merge at `lead-integrate merged`, re-runs both epics' named
  modules at the merged head, and keeps epic 1's marks. A lane that finds it must change an epic-1 test stops and asks
  its lead.
- **Epic 5 (wave 3) and the reader map.** Decision 10 reads `selection.readers` as the binding has it. Epic 5 widens
  what it names; this epic doesn't change it.
- **`catalog.json`, `profiles/`, `provenance.lock.json`.** Each story refreshes its outputs with
  `scripts/update-provenance.py`. A conflict in the lock alone is resolved by taking either side and running the writer.
- **`.agents/orchestration.json`.** Not changed. Setting `reviewGate.carry`, `scope` or `forgeRetrySeconds` in this
  repository's binding waits for the release to be applied (approval handoff 4).
- **The machine.** Lane and lens runs claim slots through `gate` and `check`. Lane 3's tests use `FakeClock` and a
  temporary ledger directory, never the machine's ledger. No test takes a fixed port.
- **Sensors that compare to the base.** `tests/test_journal_kinds.py` and `tests/test_declared_mechanics_corpus.py`
  read the registry and the corpus as merged; each is run again at the base after another lane's story merges.

## Record shape and release

This epic changes record shapes, so its wave goes out as a candidate first (decision 2).

- **New journal kinds:** `base.unverified`, `review.gate.carried`, `turn.joined`.
- **Journal fields:** `check.excused` takes `flake` and makes `repair` optional (exactly one present); `base.flaky`
  gains `flakes`; `integration.suite` gains `flakes` and the result `flaky`; `candidate.merged` gains `beside`;
  `base.rerun.finished`'s verdict gains `pre_existing` and its results `pre_existing` and `unrelated`; the stop reason
  gains `forge_unavailable`.
- **Record fields:** a queue row's check gains `preExisting` and `flake`. `stoppedRun` is written on batch members, in
  its existing shape.
- **Flow logs:** the suite line gains `flakes` and the result `flaky`; the full-health log gains the result
  `unverified`.
- **Binding keys:** a check's `scope` and `preExisting`, the placeholder `{scopeFile}`, `forgeRetrySeconds`,
  `reviewGate.carry`.
- **Machine ledger:** `admittedBy` gains `backfill`; `reading` gives a waiting claim `blockedBy`.
- **Exit codes:** `pr-review-current` exits 4 and 75 where it exited 2.

Every addition is optional or a new enum value, so a record or binding written before it stays valid: a minor version.
A record written after it is refused by an older generation, as any new field is. The hosted snapshot carries the
record as it is; a hosted page words the new kinds once its viewer is redeployed from the release's bundle.

## Sensors

Discovered from `AGENTS.md` and `.agents/orchestration.json`. A module runs as
`.venv/bin/python scripts/run-tests.py --workers 4 -p <module>.py`.

- **V26-4226:** `test_merge_queue.py`, `test_check_failures.py`, `test_run_delivery.py` (doctor),
  `test_journal_kinds.py`, `test_delivery_views_page.py`.
- **V26-2073:** `test_merge_queue.py`, `test_journal_kinds.py`.
- **V26-4230:** `test_check_failures.py`, `test_merge_queue.py`, `test_run_delivery_supervisor.py`,
  `test_journal_kinds.py`, `test_journal_shape.py`, `test_declared_mechanics_corpus.py`, `test_narrator.py`,
  `test_delivery_views_page.py`.
- **V26-3355:** `test_run_delivery_supervisor.py`, `test_journal_kinds.py`, `test_journal_shape.py`,
  `test_narrator.py`.
- **V26-4136:** `test_merge_queue.py`, `test_declared_mechanics_corpus.py`, `test_orchestration_state.py` (the guide
  is edited).
- **V26-4225:** `test_merge_queue.py`, `test_journal_kinds.py`.
- **V26-4229:** `test_merge_queue.py`, `test_run_delivery.py`, `test_journal_kinds.py`, `test_journal_shape.py`,
  `test_narrator.py`.
- **V26-3608:** `test_merge_queue.py`.
- **V26-3607:** `test_run_delivery.py`.
- **V26-4075:** `test_machine.py`, `test_lead_wait.py`, `test_orchestration_state.py`.
- **V26-4184:** `test_merge_queue.py`, `test_machine.py`, `test_journal_kinds.py`, `test_journal_shape.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py` and
  `.venv/bin/python scripts/update-provenance.py --check`; a story that edits the guide or a skill page adds
  `test_orchestration_state.py` and `test_declared_mechanics_corpus.py`.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11, and `scripts/cut-release.py` exiting 0 after clearing bytecode
  under `skills/`.

**Staying inside the budget.** No number in `tests/suite-budget.json` is raised.

- `known_flakes`, `complete_ids` and `blocked_by` are pure and tested in-process; the ledger cases use `FakeClock`.
- Queue cases join the classes named above and use the adopters they build; no class is added and none is marked
  `run_serially`. A fixture forge step that exits 75 retries on the runner's seam clock, never a real sleep.
- Supervisor cases join `SupervisorPostMergeTests`, `FullHealthRerunTests` and `LeadSuiteTests` on their fixtures.
- Page cases run in the one Node run the page lane already makes.
- If a full run still goes over, the story that tips it makes its own cases cheaper before it merges.

## Approval handoffs

1. The lead approves this plan under the operator's standing grant once its review aligns, and records that it did.
2. The tracker edits above are made before `lead-setup`, and the delivery base is asked at setup.
3. The wave's candidate, carrying this epic and epic 1, is cut, applied here, and promoted on the same commit
   (program decision 4).
4. After the release is applied, setting `reviewGate.carry`, a check's `scope` or `forgeRetrySeconds` in this
   repository's own binding is a follow-up, filed at close if the lead judges it worth doing.

## Risks

- **The reader map is incomplete until epic 5.** A known flake is excused only when the change touches neither its
  module nor its readers. A test that reads a path its readers row doesn't name can be excused while the change
  touches what it reads. The module file always counts, `lead-suite` prints which paths it compared, and the release
  rule asks the person tagging to judge what the test reads.
- **`unrelated` can let a candidate stop while the base is broken elsewhere.** The candidate's failure is still its
  own, and a base broken in other tests fails them for the next candidate, where the lists overlap, and in the
  post-merge full run.
- **A timed-out base re-run never breaks the base.** A base that hangs puts each candidate back once, then stops it as
  `base_rerun_stopped`; the full run then finds the hang. That is slower than today's break, and it never stops the
  queue on load.
- **Exit 75 is a convention.** A runner or forge command that reports a transient failure another way is judged as
  today. This repository's `ready` and `merge` call `gh`, which never exits 75.
- **`flaky` exits 0.** A script that treated `lead-suite`'s exit as "every test passed" now reads a run with known
  flakes as passing. The suite line keeps the run's own exit.
- **This epic's own suite runs on the installed generation.** Until the wave's release is applied, the lead applies
  decision 1 by judgement at this epic's integration, naming each flake and its ticket, as the program allows.
- **Design-heavy story.** V26-4226 is the largest: a binding key, a placeholder, a verdict, a batch path and a view. If
  its review does not converge, the view and `doctor` split into a story of their own by a plan change after the
  verdict merges.
- **Lane 1 is long.** Five stories in turn share `rerun_on_base` and `run_checks`. Lanes 2 and 3 are shorter, and the
  lead may move V26-4136 to lane 3 once V26-4226 has merged, since `batch_round` is then edited by no other open story.
