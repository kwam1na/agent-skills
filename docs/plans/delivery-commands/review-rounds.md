---
title: Run every review round through commands - Plan
type: feat
date: 2026-12-08
topic: review-rounds
reviewSlug: delivery-commands-review-rounds
execution: code
status: approved
approved: 2026-12-09
---

# Run every review round through commands - Plan

## Goal

No review round needs a hand-written brief, a hand-saved result, a hand-typed verdict or a lead round trip the tool
could have saved. The integration review's rounds are prepared and reduced by commands. A lens's final message is
saved to its result path by a command. The brief and the reduction say how to carry a deferred or a closed finding.
The lead grants a story's solution note with its assignment, and can grant one story one round past the bound, on the
record.

This is epic 4 of the delivery commands program (`docs/plans/delivery-commands/plan.md`) and answers epic V26-4114.
Its stories are V26-3609 (carrying its closed duplicate V26-3511), V26-3677, V26-3430, V26-3981, V26-3984 and
V26-3813.

## How it works today

These facts were read from main at `853d8c31`, in `skills/run-delivery/scripts/run_delivery.py` unless another file is
named. That main holds epic 1 (setup start), epic 5 (check selection) and operator messaging.

**The integration review (V26-3609).**

- `lead_integrate` journals four facts under the delivery's key. Its `round` fact writes `review.round` with the head,
  and takes the verdicts (`--verdict LENS=approve|changes`) and the counts (`--findings P0,P1,P2,P3`) as the lead
  types them. Nothing reads a lens result. Since epic 1, its `merged` and `requested` facts also say whether the
  target holds a stacked-on epic's work (`stacked_line`), and every fact ends with the deliveries merging into the
  same target (`target_peer_lines`).
- `review_prepare` and `review_reduce` take a story: `Config.require` refuses a key that is not one, and
  `check_candidate_ownership` reads the story's lane. No command makes an integration round's checkouts or briefs.
- Since epic 5, `review_prepare` builds the story's check proposal (`story_proposal`, over the diff from the story's
  merge base with the delivery base), passes its setup (`proposal_setup`) to `ready_lens_checkout`, so each lens
  checkout is set up for the proposed checks, and names the checks that read the diff in the brief (`reader_fill`,
  through `brief`'s `readers` argument).
- The orchestration guide's close-out step "Review the integration" and its section "Reviewing an integration base
  for the default branch" describe the round as steps the lead takes, and name `lead-integrate round` to journal it.
  `tests/test_run_delivery.py` pins that wording
  (`test_the_close_out_reviews_the_leads_integration_between_integrating_and_merging`). Since epic 1, the section
  also tells a stacked delivery to merge the target in again once the epic under it lands, and to review that merge
  as above. `skills/run-delivery/SKILL.md`'s `lead-integrate` row documents the `round` form;
  `references/adopting.md` names no `lead-integrate` command.
- The registry gives `review.round` no tracker update: its instruction says the lead posts the integration review's
  rounds on the epic. `tracker_publisher.Publisher.decide` therefore skips it.
- The line map already draws an integration round. `rejoinRoundRunning` in
  `skills/delivery-views/assets/line-map.js` reads a `review.started` under the delivery's key as the round running,
  and the integration step reads `review.round` under that key as its latest round.
- The queue writes the base head to the record's `meta.baseHead` each time a story lands.

**Saving a result (V26-3677).**

- A story round's prompt tells the reviewer to write its final JSON to its result path itself. `review_prepare` and
  the lane brief then say: for a reviewer that returned without writing, "save its final JSON message, exactly as
  returned, to its result path", and the skill's `review-wait` row says the lane saves it then.
  `references/adopting.md` still says the lane saves each reviewer's final message, exactly as returned.
  `plan_review_prepare` has no such write step and tells the lead to save every result.
- `read_result` strips one surrounding code fence when `review_reduce` reads a story result. `plan_review_reduce`
  strips it with its own copy of the same expression. Nothing checks a result before the reduction.

**A closed finding listed again (V26-3430).**

- Shipped: `finding_ledger` gives a lens's findings as open, closed and deferred. `plan_brief` and `brief` both print
  "Still open for this lens" and the closed ids from it. The story brief got its lines after the ticket's last comment.
- A story's `check_result` already accepts a closed finding listed again: its brief says one "may be listed again or
  left out".
- Open: `plan_check_result` refuses any `resolvedFindings` entry whose id is not in the open set, with "isn't an open
  finding this lens raised earlier", and `plan_review_reduce` then refuses the whole result. `plan_brief` says so:
  "The reduce refuses a result that lists one".

**A deferred finding repeated (V26-3981).**

- Shipped: a story's verification brief says to re-check each earlier deferral and list one found fixed in
  `resolvedFindings`, and prints "Deferred in an earlier round, to re-check as above" with the ids.
- Open: the brief never says a carried deferral must not be repeated under `findings`. A result that does repeat one
  is refused by `check_result` as "finding id X doesn't start with `<short>-r<N>-`", which names neither the rule nor
  the field the finding belongs in.

**The solution note (V26-3984).**

- `check_candidate_ownership` refuses a story that changes a file outside its lane's claims (`writer_not_owned`), in
  `review_prepare`, `review_reduce` and `handoff`. `whole_file_requests` prints the `lead-own --grant` that clears it.
- `lead_assign` warns about files the story's plan section names outside the lane (`outside_lane`) and can claim
  co-changed files with `--own-co-changed`, through `own_co_changed` and `grant_args`. It cannot grant a named path.
- The tool has no setting for where a repository keeps its solution notes. `compound-learning` writes them at
  `docs/solutions/<category>/<slug>-<date>.md` unless the repository's instructions say otherwise.

**A round past the bound (V26-3813).**

- `review_prepare` refuses a round above `review.bound + 1` ("round N is outside 1..B (plus one grace round)") and a
  round at `bound + 1` without `--grace`. Nothing records who allowed a grace round.
- `brief` renders two bounded statements, `ordinary counted` and `grace`. `obtain-review`'s template allows exactly
  four (`ordinary counted`, `grace`, `reopened`, `unbounded`), and `tests/test_round_brief_template_corpus.py` pins
  that the skill and the template list the same four.
- `review-work` says a delivery obtains one grace round at most, and that a change needed after it ends in the
  `review.loop-bound-reached` blocker. It also says a larger bound is an operator decision.
- `handoff` asks only that the last round is aligned at HEAD. `validate_review_outcomes` in
  `skills/orchestrate-work/scripts/delivery_state.py` takes up to 32 rounds and reads no bound.
- Since operator messaging, every kind in `journal-kinds.json` states `messaging`, null for all but `question.asked`,
  `question.answered`, `message.sent` and `delivery.closed`; `tests/test_journal_kinds.py` pins those four as
  `MESSAGING`. The lead records a question to the operator and its answer as facts (`lead-ask`, `lead-answer`,
  journalled as `question.asked` and `question.answered`).

## Scope

**V26-3981.** One sentence in the story verification brief, and one refusal that names its rule. No reduction rule
changes.

**V26-3430.** The open half only. `plan-review reduce` accepts a result that lists an already-closed finding with a
closing state, warns, and ignores the entry. The plan brief says so. An entry that says `open` for a closed finding,
and an entry for an id the lens never raised, are still refused.

**V26-3609.** Two subcommands of `lead-integrate`, `review-prepare` and `review-reduce`, with V26-3511's post on the
epic, guide text, refusals and end-to-end row. The integration brief carries the open-findings lines V26-3430's
comment asks for.

**V26-3677.** One saver for a lens's final message, reached from the story, plan and integration review commands.

**V26-3984.** `lead-assign` grants named paths with the assignment. The ticket's either-or is settled in decision 8.

**V26-3813.** A lead command that grants one story one round past the bound, journalled under a new kind, which
`review-prepare` reads. The ticket's open points are settled in decisions 9, 10, 13 and 14.

## Decisions recorded here

1. **The integration review's commands are `lead-integrate review-prepare` and `lead-integrate review-reduce`.** The
   operator's ruling, program plan decision 3. V26-3511's criteria are merged into V26-3609.
2. **Where an integration round is kept, and which lenses read it.** Its briefs, results and round files go in the
   work folder's `review/<delivery>/integration/`, beside the plan review's `plan/`. Its lenses are the declared story
   lenses that are not on request, fixed by round 1's meta. Its bound is `review.bound`, with one grace round.
   Proposed, the operator's to rule on at approval.
3. **Where the scope starts.** Round 1 reviews the lead's changes from the record's `meta.baseHead`, the base head
   the queue wrote when the last story landed, to the candidate. `--since <commit>` names another start, and the brief
   prints the start it used. Proposed, the operator's to rule on at approval.
4. **The round posts on the epic as the hand-off posts on a ticket.** `review-reduce` posts under the entry it
   journals, holding the publisher's ledger lock across the journal write, the post and its ledger line, the way
   `handoff_and_post` does. The registry keeps `review.round` without a tracker update, so a lane's rounds still post
   nowhere through the publisher. Proposed, the operator's to rule on at approval.
5. **`lead-integrate round` is removed.** V26-3609's second criterion says verdicts are never typed by the lead, and
   AGENTS.md says an instruction that allows a fallback is read as permission to use it. The guide, the skill text
   and the adopting guide name only the two new commands, with absence pins on the hand-journalling wording. The
   alternative is to keep the command for a round reviewed outside the tool. Proposed, the operator's to rule on at
   approval.
6. **An integration grace round carries its reason.** `lead-integrate review-prepare --grace` needs `--why`, which
   goes in the round's `review.started` entry, in its existing `why` field, and takes `--answer` as decision 13 says.
   This answers the comment on V26-3609: no record held the operator's grant. Proposed, the operator's to rule on at
   approval.
7. **One saver, three ways in.** `review-save <key> --round N --lens ID`, `plan-review save --lens ID [--plan PATH]`
   and `lead-integrate review-save --round N --lens ID` call one function. Each review family already resolves its
   own store and configuration, so one top-level command would need all three sets of options. Proposed, the
   operator's to rule on at approval.
8. **The note is named at assignment.** `lead-assign --grant PATH` grants the lane a whole-file claim with the
   assignment. The other option, treating a new unheld file in the note store as the lane's own, is not taken: the
   tool has no setting for where notes live, so it would need a new binding key, and it would give a lane a claim
   nobody journalled. The ticket's title, the epic and the program plan all say "at assignment". Proposed, the
   operator's to rule on at approval.
9. **The grant is its own journal kind, `review.granted`.** The command is `lead-grant-round KEY --from HEAD --why
   TEXT`, the ticket's own example, with decision 13's optional `--answer N`. `decision.recorded` holds only prose,
   which the registry says is never read to decide anything, and `review-prepare` must read the grant. The new kind
   has the tone `decision`, posts on the ticket and shows in the views through the registry's words. Proposed, the
   operator's to rule on at approval.
10. **A granted round is named in the portable contract.** `obtain-review`'s template and skill gain a fifth round
    statement, `granted`, and `review-work` gains one sentence: a round past the grace round is obtained only under a
    grant the caller records first, for one subject and one delta, on the operator's approval. Without it, the tool
    would run a round its own workflow text forbids, under a brief statement the template does not allow. The
    alternative is a run-delivery-only statement declared as a divergence in the corpus test, with `review-work`
    left saying the review stops. The core library's reducer (`agent_skills/workflows.py`) is not changed. Proposed,
    the operator's to rule on at approval.
11. **Two lanes.** Lane 1 takes the five stories that share `brief`, `check_result`, `review_prepare` and the plan
    review's functions, in order. Lane 2 takes V26-3984, whose function is `lead_assign`. Lane 2's lines in three
    shared files are granted as regions at assignment.
12. **An integration round's lens checkouts and checks.** The operator's ruling of 2026-12-09. The integration
    review's lens checkouts run only the binding's prepare commands and the dependency fingerprint, as today: the
    integration prepare builds no check proposal over its scope and passes `ready_lens_checkout` no proposal setup.
    Its brief names no reader checks, and its "Checks this lens runs" section says the integration candidate's
    full-suite run covers them.
13. **A grant may name the operator's recorded answer.** The operator's ruling of 2026-12-09. `lead-grant-round`
    (V26-3813) and the integration grace round (`lead-integrate review-prepare --grace`) take an optional
    `--answer N`, where N is the id of the `question.answered` journal entry the grant is because of. Each is refused,
    writing nothing, when N names no entry or an entry of another kind. `review.granted` records it in an optional
    `answer` field of type `entry`. The grace round's `review.started` names it in the entry's `because` link, which
    that kind already allows, so no field is added to it. `--why` stays required in both.
14. **A lead grants a round only on the operator's approval.** The ticket says "lead grant" and its one case had the
    operator's approval, and `review-work` makes a larger bound the operator's decision. So `lead-grant-round` is the
    lead's command, run on the operator's approval, said in `--why` and named with `--answer` when it is a recorded
    answer. The command cannot tell that approval from prose and does not try. The alternative is a lead granting
    alone. Proposed, the operator's to rule on at approval.

## Out of scope

- A delivery with no integration step. `lead-integrate` refuses it today, and so do the new subcommands.
- Putting an integration round's files in the delivery's archive. Epic 8 owns the close.
- Capturing an integration round's findings in the record. The journal holds its head, verdicts and counts, as
  `lead-integrate round` wrote them.
- Changing a story's reduction rules (V26-3981's own boundary), `review.bound`, the grace round, or the core
  reducer in `agent_skills/workflows.py`.
- A grant for the integration review, or for more than one round at a time.
- A setting for the solution-note store, and the compounding rules (V26-3984's own boundary).
- How a story's lens checkout is set up for its proposed checks, which epic 5 delivered (V26-3592), and the
  ticketing step printed when a plan review aligns (V26-3687, epic 2).
- What the program plan leaves out, V26-3428's guards inside `review-prepare` among it.

## Finish line

All of the following hold at the integration base's head when it merges into `main`.

1. A lead prepares and reduces an integration round with `lead-integrate review-prepare` and `lead-integrate
   review-reduce`, writes no brief and types no verdict, and the round is in the journal and on the epic.
2. A reduce after the target moved is refused and names the target's new head.
3. A lens's final message, fenced or not, reaches its result path through a save command for a story, a plan and an
   integration round, and the reduction accepts it.
4. `plan-review reduce` accepts, with a warning, a result that lists a closed finding as fixed.
5. A story verification brief says a carried deferral never goes under `findings`, and the refusal of one that does
   names the id and `resolvedFindings`.
6. A story assigned with `lead-assign --grant <note path>` passes `review-prepare` round 1 with that note in its
   change, and a note another lane holds is still refused.
7. With `lead-grant-round`, a story runs one round past `bound + 1` and hands off on it. Without it, the refusal is
   unchanged. The grant is a `review.granted` entry in the record and the views.
8. Every story's acceptance criteria, as its tracker item states them after the edits below, hold.
9. Catalog, profiles and provenance are current, and the full local suite passes on macOS with Python 3.11 inside
   `tests/suite-budget.json`.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-3981, V26-3430, V26-3609, V26-3677, V26-3813 | `skills/run-delivery/`, `skills/orchestrate-work/`, `skills/obtain-review/`, `skills/review-work/`, `tests/test_run_delivery.py`, `tests/test_run_delivery_plan_review.py`, `tests/test_run_delivery_review_wait.py`, `tests/test_round_brief_template_corpus.py`, `tests/test_review_bound_corpus.py`, `tests/test_journal_kinds.py`, `tests/test_journal_shape.py`, `tests/test_orchestration_state.py`, `tests/test_delivery_views_render.py`, `tests/fixtures/journal-kinds/`, `catalog.json`, `profiles/` |
| 1 | 2 | V26-3984 | `tests/test_lead_assign_owns.py` |

Lane 1's stories share functions, so they run one at a time. The order puts the two brief fixes first, so the
integration brief is built on the final wording, then the saver, which covers the integration round, then the grant,
which changes `review_prepare` last. Lane 2 works in `lead_assign` only: see Shared resources for its regions.

Every story that changes a releasable skill refreshes `provenance.lock.json` through `scripts/update-provenance.py` in
its own change, and its catalog entry and profiles where they change.

## Stories

### V26-3981. Say in the verification round's brief how to carry a deferred finding, and name the rule when review-reduce refuses

Lane 1, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_round_brief_template_corpus.py` and `tests/test_run_delivery.py`.

**Design.** `brief` adds one sentence to a story verification round's `resolvedFindings` rule: a finding deferred in
an earlier round is never repeated under `findings`; it is listed in `resolvedFindings` under its original id, or left
out. `check_result` gets the lens's earlier ids, open, closed and deferred, from `finding_ledger`. When a finding
under `findings` carries the id of an earlier finding of the same lens, the problem reads as a rule: the id, that it
was raised in round K, and that it belongs in `resolvedFindings` with a state, not in `findings`. Any other id that
fails the prefix keeps today's message. What is refused does not change.

**Acceptance criteria.**

- A story's verification and grace briefs state the rule in one sentence. A plan brief does not gain it.
- A result repeating a carried finding under `findings` is refused, and the message names the id and
  `resolvedFindings`.
- A result that was accepted before is still accepted, and one that was refused is still refused.

**Test scenarios.**

- The rendered verification and grace briefs hold the sentence, and the assessment and plan briefs do not.
- A round-2 result repeating a round-1 deferred id under `findings`: refused, naming the id and the field.
- The same with a round-1 open finding's id: refused the same way.
- A finding with a wrong prefix that matches no earlier id: today's message, unchanged.
- A finding carrying an id another lens raised earlier: today's message, since the ledger is the lens's own.
- The new sentence matches neither `DEFERRAL_EXCUSES` pattern, and `DEFERRAL_RECHECK` still renders whole.

**Pins that move.** The story brief's entries in `DIVERGENCES` and `KIND_ONLY` that hold the `resolvedFindings` rule,
in `tests/test_round_brief_template_corpus.py`.

### V26-3430. List a lens's open carried findings in the plan-review brief, and let reduce skip a closed one

Lane 1, tier 1, after V26-3981. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`tests/test_run_delivery_plan_review.py` and `tests/test_round_brief_template_corpus.py`.

**Design.** The brief half shipped. `plan_check_result` learns which findings the lens closed in earlier rounds.
A `resolvedFindings` entry for one of them with a closing state (`closed`, `fixed`, `withdrawn` or `dropped`) is no
longer a problem: it comes back as a warning. `plan_review_reduce` prints each warning, naming the lens and the id,
and reduces the round. The result's bytes and digest are kept as returned, and `plan_review_open` already ignores
such an entry. An entry that says `open` for a closed finding is still refused, since it would reopen it, and so is
an entry for an id the lens never raised. `plan_brief`'s closed-ids line changes from "never listed" and "The reduce
refuses a result that lists one" to: leave them out; one listed again as closed is ignored with a warning; one still
open that is left out is refused. The brief's `resolvedFindings` state list, and `plan_check_result`'s refusal of an
unknown state, name `dropped` beside `closed`, `fixed` and `withdrawn`, as `PLAN_REVIEW_CLOSED` already accepts it.

A story's reduction needs no change: `check_result` already accepts a closed finding listed again.

**Acceptance criteria.**

- A result that also lists an already-closed finding as fixed is accepted, and the reduce prints a warning naming
  the lens and the finding.
- The round's open findings, outcome and record are the same as if the entry had been left out.
- An entry that says `open` for a closed finding, an entry for an unknown id, and a result that leaves out an open
  finding are each refused as today.
- The plan brief says a closed finding listed again is ignored, not refused.

**Test scenarios.**

- Round 3 of a plan review where round 2 closed two findings: the lens lists them again, one as `fixed` and one as
  `dropped`, with its open ones. The round reduces, warns twice, and aligns when nothing else is open.
- The same entry with state `open`: refused, nothing written.
- An id from another lens, and an id never raised: refused.
- The reduced round's plan chapter and `<plan>.review.json` validate (`plan-review check`), with the relisted entry
  in the stored result.
- Reduce run twice: the second prints the summary and writes nothing.

**Pins that move.** In `tests/test_round_brief_template_corpus.py`: the two plan-brief entries holding "never listed
in `resolvedFindings`" and "The reduce refuses a result that lists one", and
`test_a_plan_brief_after_a_closing_round_names_only_the_ids_its_reduce_carries`, whose relisted case now expects a
warning and no problem.

### V26-3609. Prepare and reduce an integration review round with run-delivery

Lane 1, tier 1, after V26-3430. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/references/adopting.md`,
`skills/orchestrate-work/references/orchestration-guide.md`, `tests/test_run_delivery.py`,
`tests/test_round_brief_template_corpus.py` and `tests/test_journal_shape.py`.

**Design.**

- **Where it runs.** Both commands run in the lead's checkout of a delivery whose record has an integration step.
  They are refused, writing nothing, from a story's lane checkout, without the delivery scope on a shared record,
  and while `open_work` names a story not merged or settled.
- **Prepare.** `lead-integrate review-prepare --round N [--restart] [--grace --why TEXT [--answer N]] [--since
  COMMIT]` fetches the target, takes the clean HEAD as the candidate, and records the target's head with the round.
  It readies one private checkout per lens with `ready_lens_checkout`, passing no proposal setup, so only the
  binding's prepare commands and the dependency fingerprint prepare these, as they prepare a story's lens checkout
  today (decision 12). It builds no check proposal over the integration scope. It writes one brief per lens from
  `templates/round-brief.md`, through the same fill `brief` uses, with no reader checks: its "Checks this lens runs"
  section says the integration candidate's full-suite run covers them.
  - Round 1 is an assessment round. Its scope is the lead's changes from the start (decision 3) to the candidate,
    walked with `--first-parent`: the lead's own commits, and each merge of the target read as
    `git show --cc <merge>`, not as the incoming branch. The brief lists those merges and commits by id, and no story
    commit and no commit that came in with the target.
  - A later round is a verification round over `previous candidate..candidate`, its delta listed the way round 1's
    is: the lead's own first-parent commits in that range by id, and each target merge among them read as
    `git show --cc <merge>`, never as a plain range over it. Its brief carries the lens's earlier entries and the
    open, closed and deferred ids from `finding_ledger`.
  - It journals `review.started` under the delivery's key before it writes the round's meta, as a story's does. A
    grace round's entry holds `--why` in its `why` field and, with `--answer N`, names that `question.answered`
    entry in its `because` link (decision 13).
  - `--restart` discards a prepared round: its results are renamed aside and the restart is recorded.
  - It prints one prompt per lens, the result paths and the reduce command.
- **Reduce.** `lead-integrate review-reduce --round N` first looks for the round's file. A round already reduced
  skips the target check, as `review_reduce` does when its `done_path` exists: it only finishes the journal write
  and the post. For a round with no round file it fetches the target. If the target's head is not the one the round
  recorded, it refuses and names the new head: the lead merges the target in and prepares again. It then
  checks each result with `check_result` against the round's meta. A result that fails is kept as an attempt and
  only its lens is named to re-run. It writes the round file, validates the rounds with the release's validator, and
  journals `review.round` under the delivery's key with the head, and the verdicts and counts from the results,
  through `round_counts`: the counts tally the round's new findings, those under each result's `findings`. It
  removes the lens checkouts when the review aligns or reaches its bound.
- **A moved target.** After the lead merges the moved target in, the next preparation (the next round, or the same
  round with `--restart`) is a new candidate. Its brief carries the earlier rounds' open findings.
- **The post.** Decision 4. With `tracker.updates` manual, reduce prints the post for the lead. A post the tracker
  refuses does not fail the reduce: running reduce again on a reduced round journals nothing and posts when the epic
  lacks the entry's marker.
- **The guide.** "Review the integration" and "Reviewing an integration base for the default branch" name the two
  commands where they describe the steps. Phrases the close-out test pins stay, or move with their pin.
  `lead-integrate round` leaves the tool and the texts (decision 5).

**Acceptance criteria.** As the ticket reads after the edit under Tracker changes before setup.

**Test scenarios.**

- End to end on `IntegrationStepTests`' kept fixture, with its fake forge: every story merged, then one lead commit
  after the last landing and a merge of `main` with a resolved conflict. Round 1: prepare, one lens's result
  `changes-requested` with findings of at least two severities and the other lens's `aligned`, reduce. One brief per
  lens at the candidate, listing exactly the lead commit and the merge by id, naming the merge as `git show --cc`,
  naming no story commit and no commit that came in with the target, and printing the start equal to the record's
  `meta.baseHead`. The journalled `review.round` data, apart from its round, head and times, equals
  `{"verdicts": {<lens a>: "approve", <lens b>: "changes"}, "findings": <the per-severity tally of the round's new
  findings>}` exactly. Round 2 aligns, and its `review.round` holds its own verdicts and counts, asserted the same
  way. After reduce, `self.stops(self.record(fx))` shows the round stop filled, and `self.validates(fx, entry)`
  passes for each `review.started` and `review.round` entry journalled, with `subject` the delivery's key and `lane`
  null. The epic carries each round's post.
- Prepare with `--since <the lead commit>`, in process where the budget needs it: the printed start is that commit,
  and the lead commit is not listed.
- After a second merge of a moved target between round 1 and round 2: round 2's verification brief names that merge
  as `git show --cc <merge>` and never as a plain range over it, and lists the lead's first-parent commits in
  `previous candidate..candidate` by id.
- With an on-request lens declared: no brief for it. A lens added to the configuration before round 2: round 2's
  lenses are round 1's.
- A result with the wrong candidate, round, lens or subject: refused, kept as an attempt, only that lens named. A
  corrected result reduces.
- A missing result: named, and not counted as an attempt.
- The target moves after prepare, pushed from a separate clone as the existing lead-integrate test does: the lead's
  checkout does not hold the new head before reduce (`git cat-file -t` fails), and reduce exits 2, names that head,
  and journals nothing. After a merge and a second preparation, the brief carries the open findings.
- The target moves after round 2's prepare, with round 1 already reduced, pushed from a separate clone as above, and
  the lead's checkout not holding the new head (`git cat-file -t` fails): with round 1's file present and round 2's
  absent, reduce exits 2, names that head, and journals nothing.
- Each integration brief names no reader module, and its "Checks this lens runs" section names the integration
  candidate's full-suite run.
- `--restart` on a prepared round: results set aside, the reduced round records one restart.
- Round `bound + 1` without `--grace`, and `--grace` without `--why`: refused. With both: prepared, and the
  `review.started` entry holds the reason.
- `--grace --why` with `--answer` naming a `question.answered` entry: prepared, and the `review.started` entry's
  `because` names it. `--answer` naming no entry, or a `question.asked` entry: refused, writing nothing.
- From a lane checkout, on a record without an integration step, and with a story still queued: each refused, for
  both commands, with no checkout, brief or entry left. With one story settled and the rest merged: prepare succeeds.
- `lead-integrate round`: refused as a usage error, journalling nothing.
- Interrupted between the checkouts and the meta: a second prepare succeeds with no `--restart`.
- Reduce stopped after the round file and before the journal, then the target moves on the remote: a second reduce
  skips the target check and journals the round once.
- The tracker refuses the post: reduce exits 0 and says so. The target then moves on the remote, and a second reduce
  skips the target check and posts it once.
- With `tracker.updates` manual: reduce posts nothing and prints the post.
- The rendered integration briefs take part in the drift test: every difference from the story brief is declared.

**Pins that move.** In `tests/test_round_brief_template_corpus.py`: `_render`'s list of rounds, the `len(self.renders)
== 5` assertion, and new `KIND_ONLY` and `DIVERGENCES` entries for what only an integration brief renders. In
`tests/test_journal_shape.py`: `INVENTORY` gains the new function's `review.started` and `review.round` writes and
loses `lead_integrate`'s `review.round`. In `tests/test_run_delivery.py`: the close-out phrases,
`test_lead_integrate_journals_each_fact_under_the_delivery_s_key` and
`test_lead_integrate_refuses_what_it_cannot_record_and_journals_nothing`, which call `lead-integrate round`. The first
loses its `round` calls and keeps its `merged`, `requested`, `landed` and stacked-on assertions. Its line-map round
trip and its `self.validates` check on the `review.round` entries move to the end-to-end row above, which asserts
them on the entries the new commands journal.

### V26-3677. Save a lens's final message to its result path byte for byte

Lane 1, tier 1, after V26-3609. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md`,
`skills/run-delivery/references/adopting.md`, `tests/test_run_delivery_review_wait.py`,
`tests/test_run_delivery_plan_review.py` and `tests/test_run_delivery.py`.

**Design.** One function takes the message from `--from FILE`, or from stdin without it. It strips one surrounding
code fence, with or without a `json` tag, and nothing else. It parses the rest and checks it with the round's own
checker (`check_result` or `plan_check_result`) against the prepared round's meta. When it matches, it writes the
stripped bytes to the round's result path, through a temporary file and a rename. When it does not, it writes
nothing, names each problem, and exits 2. It is not an attempt: attempts stay the reduction's. A result already at
the path is left: the command refuses, unless its bytes are the same. The three ways in are in decision 7.

`read_result` becomes the one place a fence is stripped, and `plan_review_reduce` uses it. `review_prepare`, the
integration prepare, `plan_review_prepare` and the lane brief name the save command where they say today to save the
message by hand. The by-hand wording goes, with absence pins.

**Acceptance criteria.**

- A save command takes a lens's final message from a file or stdin, strips one surrounding code fence, validates it
  as `review-lens-result/1` against the round's brief, and writes it to the result path unchanged otherwise.
- `review-reduce`, `plan-review reduce` and `lead-integrate review-reduce` each accept what it wrote.
- A message that does not match its brief writes nothing and names what is wrong.
- A round that is not prepared, a lens outside the round's set, and a result already saved with other bytes are
  each refused.

**Test scenarios.**

- A fenced message from a file and a bare one from stdin, for a story round: the result path holds exactly the JSON
  bytes, and `review-reduce` reduces the round.
- The same through `plan-review save` and `lead-integrate review-save`.
- Text before the fence, two fences, or JSON that does not parse: refused, nothing written.
- The wrong round or candidate in the message: refused, naming the field. No attempt is counted.
- The same bytes saved twice: the second succeeds and changes nothing. Other bytes: refused.
- Interrupted mid-write, the fault planted in process between the temporary file's write and the rename: the result
  path holds the whole result or nothing, and `review-wait` does not count a partial one.

**Pins that move.** `tests/test_run_delivery_review_wait.py`:
`test_review_prepare_names_review_wait_and_its_prompts_tell_the_reviewer_to_write_its_result` and
`test_the_lane_briefs_your_turn_names_review_wait` pin "save its final JSON message, exactly as returned", and
`test_skill_md_documents_review_wait` pins the skill's `review-wait` row, which says the lane saves a reviewer's final
message itself. `test_every_command_the_guide_names_exists` in `tests/test_run_delivery.py` holds once `review-save`
is in the tool and the skill's command table.

### V26-3813. Let the lead grant one review round past the bound for a single story

Lane 1, tier 1, after V26-3677. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md`,
`skills/orchestrate-work/references/journal-kinds.json`, `skills/orchestrate-work/scripts/delivery_state.py`,
`skills/orchestrate-work/references/orchestration-guide.md`, `skills/obtain-review/SKILL.md`,
`skills/obtain-review/references/round-brief-template.md`, `skills/review-work/SKILL.md`,
`tests/test_run_delivery.py`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/`,
`tests/test_journal_shape.py`, `tests/test_orchestration_state.py`, `tests/test_round_brief_template_corpus.py`,
`tests/test_review_bound_corpus.py` and `tests/test_delivery_views_render.py`.

**Design.**

- **The grant.** `lead-grant-round KEY --from HEAD --why TEXT [--answer N]` runs in the lead's checkout. `--from` must
  be the candidate of the story's last reduced round, and that round must be `bound + 1` or later: below that, the
  story still has its own rounds. It journals `review.granted` under the story, with the round it permits (the last
  reduced round plus one), the `from` commit and the reason, and with `--answer N` the `question.answered` entry the
  grant is because of (decision 13). `--answer` naming no entry, or an entry of another kind, is refused, journalling
  nothing. One grant permits one round. A second grant for the same round is refused.
- **The kind.** `review.granted`: story altitude, tone `decision`, data `round`, `from` (a commit), `why` (prose) and
  an optional `answer` (an entry), posted on the ticket under "Review round granted". Its description in
  `journal-kinds.json` says the lead granted one round past the bound on the operator's approval, and its words name
  the answer entry when it has one. Its `messaging` is null, so it reaches no messaging channel and `MESSAGING` does
  not move. The state tool refuses one that names no story.
- **Prepare.** `review_prepare` accepts round N above `bound + 1` only when the story's journal holds a grant for
  exactly N whose `from` is the previous round's candidate. Without one, its two refusals are today's, word for word.
  A granted round takes no `--grace`.
- **The brief.** The round is a verification round over `from..candidate`, which is the delta the lens derives
  anyway. Its "Round and bound" statement is `granted` (decision 10): the round, the declared bound, the delta's
  base commit and the journal entry that granted it.
- **Reduce and hand-off.** `review_reduce` records the round as it records any round past the bound: aligned, or
  blocked. `handoff` already takes an aligned last round at HEAD.
- **Texts.** The lane brief and the guide say a round past the grace round needs the lead's grant, and that the lead
  grants one only on the operator's approval (decision 14), said in `--why` and named with `--answer` when the
  approval is a recorded answer.

**Acceptance criteria.**

- Without a grant, a round past `bound + 1` is refused exactly as today.
- With a lead grant for KEY, `review-prepare KEY --round <bound+2>` prepares a round whose brief names the granted
  delta, and `review-reduce` records it.
- `handoff KEY` accepts an aligned granted round at its head.
- The grant is journalled as `review.granted`, a lead decision naming the story, the delta's base commit and the
  reason, and it shows in the record's views.
- `--answer N` names the `question.answered` entry the grant is because of, and is recorded on the entry. An N that
  is no entry, or not a `question.answered`, is refused and nothing is journalled.
- A grant for one story does not change the round limit of any other story, and one grant permits one round.
- `review.bound` and the grace round's rules are unchanged.

**Test scenarios.**

- In `test_lane_and_lead_flow_end_to_end`, on the story that already walks to its grace round: round `bound + 2`
  with no grant is refused with today's text. A grant, then prepare, an aligned result, reduce and `handoff` succeed.
- A grant for story A, then `review-prepare` for story B past its bound: refused as today.
- `--from` naming a commit that is not the last reduced round's candidate, a story below `bound + 1`, a key that is
  not a story, and an empty `--why`: each refused, nothing journalled.
- A granted round that does not align: blocked. The next round needs a new grant.
- A second `lead-grant-round` for the same round: refused.
- A grant with `--answer` naming a `question.answered` entry: accepted, and the `review.granted` entry's `answer` is
  that id. `--answer` naming no entry, or a `question.asked` entry: refused, nothing journalled.
- The state tool refuses a `review.granted` journalled with no story.
- The lane commits again after the grant and before prepare: the round is prepared at the new head, over
  `from..candidate`.
- The registry's vector for `review.granted` gives its words, and the rendered record shows the entry.

**Pins that move.** `TABLE` in `tests/test_journal_kinds.py` and the vectors in `tests/fixtures/journal-kinds/`. The
guide's tracker table, which has one row per kind. `INVENTORY` in `tests/test_journal_shape.py`. `ROUND_STATEMENTS`
and the statement entries in `tests/test_round_brief_template_corpus.py`. The bound phrases in
`tests/test_review_bound_corpus.py`. `test_every_command_the_guide_names_exists`. `tests/test_review_grace.py` is a
guard and must pass unchanged.

### V26-3984. Let the lead grant a story's solution note at assignment, so review-prepare doesn't refuse it

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/SKILL.md`, `skills/run-delivery/templates/lane-brief.md` and `tests/test_lead_assign_owns.py`.

**Design.** `lead-assign` takes `--grant PATH`, repeatable. Each path is granted to the lane as a whole-file claim
through `change_ownership`'s own checks, by way of `grant_args`, as `own_co_changed` grants. So a path another lane
holds, or one that crosses a region claim, is refused by the rule `lead-own --grant` applies, before anything is
assigned. The grant is journalled as `ownership.granted`, as any grant is. The assignment message names each granted
path, so the lane knows where its note goes. When a story's plan section names a file no lane holds, `lead-assign`'s
existing warning ends with the `--grant` that would claim it: that is how the plan declares the path. The lane brief
template says a story's solution note is granted with its assignment, and that the lane asks the lead for
`lead-own --grant` when it needs another path. `lead-accept --take` keeps its meaning.

**Acceptance criteria.**

- A story assigned with `--grant <note path>` runs `review-prepare` round 1 with that note in its change, with no
  separate lead grant.
- A note another lane holds is still refused: at `lead-assign --grant`, naming the holder, and at `review-prepare`.
- A story that adds a note under a path nobody granted is refused as today, with the command that clears it.
- An assignment without `--grant` behaves as today.

**Test scenarios.**

- An assigned story with its note named: `review-prepare` passes, and the record holds the claim and one
  `ownership.granted`.
- A note path another lane holds: `lead-assign --grant` refuses, and nothing is assigned or journalled.
- A story whose plan section names an unheld new file, assigned without `--grant`: the warning names the option.
- `--grant` on a legacy record with no `laneOwnership`: refused, as `--own-co-changed` is.
- The same assignment run twice: the second grants nothing new.
- A grant that fails on the second of two paths: no `lane.assigned` is journalled, the first path's
  `ownership.granted` is, and a second run grants only the second path and assigns. A refusal on the first path
  journals nothing.

**Pins that move.** None found: `test_take_is_described_as_for_a_file_narrowed_out_after_hand_off` pins `--take`'s
help, which does not change.

## Tracker changes before setup

Each ticket's body takes the template's eight sections: Summary, Scope, Acceptance Criteria, Test Scenarios,
Execution Posture, Expected Sensors, Compounding Opportunity and Dependencies. Test Scenarios, where added, are the
story's scenarios above.

**V26-3609.** Rewrite Scope items 1 and 2 to the options in the design above. Add Test Scenarios and Dependencies
("None. Epic 5's V26-3592, now on main, changed how a lens checkout is prepared; this story calls the same
function."). Add to Expected Sensors: `tests/test_round_brief_template_corpus.py`, `tests/test_journal_shape.py` and
`tests/test_orchestration_state.py`. Replace Acceptance Criteria with:

1. From the lead's checkout of a delivery with an integration step and every story merged or settled,
   `lead-integrate review-prepare --round N` writes one brief per delivery lens at the candidate's commit, gives each
   lens a private checkout prepared by the binding's prepare commands, and prints the reviewer prompts. The lead
   writes no brief. The brief names no reader checks: the integration candidate's full-suite run covers them.
2. The brief's scope is the lead's changes since the last story landed, with each merge of the target read as
   `git show --cc`. A verification round's delta is listed the same way. Its brief lists the lens's open, closed and
   deferred findings by id.
3. `lead-integrate review-reduce --round N` refuses a result whose candidate, round, lens or subject does not match
   its brief, keeps it as an attempt, and names only that lens to re-run.
4. A reduced round is journalled once as `review.round` under the delivery's key, with its head, and with verdicts
   and finding counts read from the lens results, never typed by the lead. It shows in the record's views.
5. The round posts on the epic through the tracker publisher. With manual tracker updates the command prints the
   post.
6. A round whose target moved after preparation is refused at reduce, naming the target's new head. The next
   preparation, after the lead merges the target in, carries the earlier rounds' open findings.
7. `--restart` discards a prepared round and its results, and the reduced round records the restart.
8. A grace round is prepared only with `--grace --why TEXT`, and the record holds the reason. An optional
   `--answer N` names the operator's `question.answered` entry, and is refused when N is not one.
9. Both commands are refused, writing nothing, from a lane's checkout, on a record without an integration step, and
   while a story is not merged or settled.
10. The guide's two sections name the commands, and `lead-integrate round` is gone from the tool and the texts.
11. One test row runs prepare, reduce and the post end to end on a fixture delivery with an integration base and a
    fake forge.

**V26-3677.** Rename "Why" into Summary, and "Acceptance criteria" to "Acceptance Criteria". Add Scope (decision 7's
three ways in; out of scope: changing what a reduction accepts), Test Scenarios, Execution Posture (`test-first`),
Expected Sensors (`tests/test_run_delivery_review_wait.py`, `tests/test_run_delivery_plan_review.py`,
`tests/test_run_delivery.py`, `scripts/validate-registry.py`, `scripts/update-provenance.py --check`), Compounding
Opportunity ("None expected") and Dependencies ("After V26-3609, whose round it also saves for"). Replace Acceptance
Criteria with the four in the story above.

**V26-3430.** Retitle to "Let plan-review reduce skip a closed finding listed again". In Scope, mark item 1 shipped
in v3.2.0 and keep item 2. Add Test Scenarios, Execution Posture (`test-first`), Compounding Opportunity ("None
expected") and Dependencies ("None"). Add `tests/test_round_brief_template_corpus.py` to Expected Sensors. Replace
Acceptance Criteria with the four in the story above.

**V26-3981.** Add Compounding Opportunity ("None expected"). Name the sensors: `tests/test_run_delivery.py` and
`tests/test_round_brief_template_corpus.py`. Replace Acceptance Criteria with the three in the story above.

**V26-3984.** In Scope, replace the two alternatives with: `lead-assign --grant PATH`, repeatable; the plan declares
a path by naming it in the story's section, which the assignment warning turns into the option. Add Compounding
Opportunity ("None expected"). Name the sensor: `tests/test_lead_assign_owns.py`. Replace Acceptance Criteria with the
four in the story above.

**V26-3813.** Rename "Problem" and "Where it came up" into Summary, and "Outcome" into Scope, naming
`lead-grant-round`, the `review.granted` kind and the `granted` round statement. Add Dependencies ("None"). Add to
Expected Sensors: `tests.test_journal_kinds`, `tests.test_journal_shape`, `tests.test_orchestration_state`,
`tests.test_round_brief_template_corpus` and `tests.test_delivery_views_render`; say `tests.test_review_grace` must
pass unchanged. Replace Acceptance Criteria with the seven in the story above.

## Shared resources

- **`run_delivery.py`.** Lane 1 owns it. Lane 2 is granted two regions at assignment with `lead-own --region`:
  `lead_assign` with `grant_args`, and the `lead-assign` parser block. Spans are granted one line wider than the edit,
  as `docs/solutions/best-practices/granting-line-spans-in-shared-files-2026-11-19.md` says.
- **`skills/run-delivery/SKILL.md` and `templates/lane-brief.md`.** Lane 1 owns both. Lane 2 is granted the
  `lead-assign` row of the command table and the brief's ownership paragraph as regions.
- **`tests/test_round_brief_template_corpus.py`.** Four lane-1 stories move pins in it, one after another.
- **`catalog.json` and `profiles/`.** Lane 1's. Lane 2 adds no file and no capability, so it changes neither; if it
  finds it must, it asks the lead.
- **`provenance.lock.json`.** A declared shared output. Each story refreshes it with `scripts/update-provenance.py`.
  On a conflict confined to the lock, take either side and run the writer, as AGENTS.md says. The queue lands one
  story at a time.
- **Epic 5 (wave 1).** On main: V26-3592 changed how `review_prepare` prepares a lens checkout, giving
  `ready_lens_checkout` a `setup` argument and `brief` a `readers` argument, both from the story's check proposal.
  The integration prepare calls the same two functions and passes neither a proposal setup nor readers
  (decision 12).
  This epic waits on no unmerged epic, so the Epics table needs no `Cut from` entry for it.
- **Epic 2 (same wave).** V26-3687 prints a step when `plan-review reduce` aligns. V26-3430 edits
  `plan_check_result`, `plan_brief` and the refusal path of `plan_review_reduce`, and V26-3677 adds `plan-review
  save`. The second of the two epics to integrate takes the first's merge at its integration step and reviews it
  there.
- **The machine.** Each lane's module and suite runs claim slots through the delivery's `gate` and `check`.
- **Processes and ports.** No story starts a server. Fixtures' git repositories use `tests/quiet_git.py`.

## Record shape and release

- **A new journal kind: `review.granted`** (V26-3813), in `journal-kinds.json`, with its rule in the state tool. A
  release that lacks the kind cannot read a record holding one.
- **No new record field.** The integration round uses `review.started` and `review.round` as they are, with their
  existing `head`, `why`, `refused` and `restarts` fields, and a grace round's answer in `review.started`'s existing
  `because` link. `review.granted`'s optional `answer` is part of the new kind. `lead-assign --grant` writes the
  existing `ownership.granted`.
- **No delivery-file field and no binding key.**
- **A command removed:** `lead-integrate round`, if decision 5 stands.
- **The portable review contract's text changes** (decision 10): one round statement in `obtain-review`, one
  sentence in `review-work`.

So this epic changes a record's shape. Its wave's release goes out as a candidate first, is applied here, and is
promoted on the same commit. The program plan's Releases section already names this epic among its five shape
changes, for this journal kind.

## Sensors

- **V26-3981:** `.venv/bin/python scripts/run-tests.py -p test_round_brief_template_corpus.py` and `-p
  test_run_delivery.py`.
- **V26-3430:** `-p test_run_delivery_plan_review.py` and `-p test_round_brief_template_corpus.py`.
- **V26-3609:** `-p test_run_delivery.py`, `-p test_round_brief_template_corpus.py`, `-p test_journal_shape.py` and
  `-p test_orchestration_state.py`, which reads the orchestration guide this story edits.
- **V26-3677:** `-p test_run_delivery_review_wait.py`, `-p test_run_delivery_plan_review.py` and `-p
  test_run_delivery.py`.
- **V26-3813:** `-p test_run_delivery.py`, `-p test_journal_kinds.py`, `-p test_journal_shape.py`, `-p
  test_orchestration_state.py`, `-p test_round_brief_template_corpus.py`, `-p test_review_bound_corpus.py`, `-p
  test_review_grace.py` and `-p test_delivery_views_render.py`.
- **V26-3984:** `-p test_lead_assign_owns.py`.
- **Every story:** `.venv/bin/python scripts/validate-registry.py`, `.venv/bin/python scripts/update-provenance.py
  --check`, `.venv/bin/python tests/test_registry.py`, and the binding's gates.
- **What the readers add.** The standing binding's `selection.readers`, as epic 5 left them, add
  `tests.test_journal_shape` to any change of `run_delivery.py`, `delivery_state.py`, `merge_queue.py`, `collab.py` or
  `journal-kinds.json`, and six corpus modules (`test_declared_mechanics_corpus`, `test_lane_ruling_corpus`,
  `test_live_address_corpus`, `test_review_bound_corpus`, `test_round_brief_template_corpus` and
  `test_run_event_emission_corpus`) to any change of a `skills/**/*.md`. So every story here gets the journal-shape
  module in its proposal, and each story that edits a skill page gets the six. Each lane runs what its proposal names
  with the modules above.
- **The epic:** `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` on the
  integration candidate, on macOS with Python 3.11, and `scripts/cut-release.py` after clearing `skills/` bytecode.

**The budget.** No story adds a test module, so `CATALOGUE_MODULES` in `tests/test_own_deliveries.py` and the
binding's catalogue do not change. No story builds a new process-starting fixture: V26-3609 and the integration
saver use `IntegrationStepTests`' kept fixture, V26-3430 and the plan saver use `PlanReviewCommandTests`', V26-3677
uses `ReviewWaitTests`', V26-3813 extends the story `test_lane_and_lead_flow_end_to_end` already walks to its grace
round, and V26-3984 uses `AssignAcceptOwnsTests`'. Brief and checker cases run in process. If
`IntegrationStepTests` nears the budget's `unitSeconds`, V26-3609 moves its refusal cases to in-process calls. No
number in `tests/suite-budget.json` is raised.

## Approval handoffs

1. The operator rules on decisions 2 to 10 and 14 (whether a lead grants a round only on the operator's approval)
   and approves this plan after its review aligns. Decisions 12 (an integration round's checkouts and checks) and 13
   (`--answer` on a grant and an integration grace round) are the operator's rulings of 2026-12-09.
2. The tracker edits above are made before `lead-setup`, and V26-3511 stays closed as V26-3609's duplicate.
3. The integration change request into `main` is merged by the operator.
4. The operator approves the candidate that carries this epic, and its promotion, as the program plan's Releases
   section says.

## Risks

- **The grant changes the portable review contract.** Decision 10 edits `review-work` and `obtain-review`, which
  every profile ships, for a rule only run-delivery uses. If the operator rules for the alternative, V26-3813 drops
  those two skills and `tests/test_review_bound_corpus.py` from its files, and adds a declared divergence instead.
- **A story reviewed through a product run.** `ensure_recorded` skips the capture for a story with a `runId`,
  because its review goes through its run. Whether a granted round can reach such a story was not verified. Open
  question; the lane characterizes it first, and the lead asks the operator if the harness runtime refuses the round.
- **`meta.baseHead` as the scope's start.** The queue writes it at each landing, and also at other points
  (`merge_queue.py` assigns it in several places). The lane pins which writes can move it past the lead's own
  commits before it relies on it. `--since` is the way out, and the brief prints the start it used.
- **The delivery's key and the epic's key.** `lead_integrate` journals under `c.delivery`, and the line map reads
  integration entries under `meta.trackerParent`. The new commands follow `lead_integrate`. Where the two differ the
  view would not draw the round; that is today's behaviour and is not changed here.
- **Removing `lead-integrate round`.** An adopter's notes or scripts may call it. The release notes say so. Whether
  that makes the release major is the operator's call when the batch is cut.
- **A closed finding relisted in a plan's stored result.** The plan chapter and `<plan>.review.json` are built from
  the stored results. V26-3430 has a scenario for it; a projection that trips on the entry is fixed in that story.
- **One long lane.** Lane 1 holds five stories in one file. A stop on one holds the rest. The two Medium items come
  first, and V26-3984 runs beside them.
- **Stale ticket text.** V26-3813 cites `run_delivery.py:1952`; the check is in `review_prepare`. V26-3430's title
  still names the shipped half until its edit is made.
