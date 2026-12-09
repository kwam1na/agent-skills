from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

REQUIRED_PHRASES: dict[str, tuple[str, ...]] = {
    "skills/review-work/SKILL.md": (
        "The workflow default is four rounds",
        "A round past the grace round is obtained only under a grant the caller records first, for one subject and"
        " one delta, with its reason.",
        # Pinned by operator decision on the item reconciling these pins.
        "a repository instruction file may declare a smaller bound; a larger"
        " bound is an operator decision recorded before the first round",
        "This workflow bounds delivery review; plan review remains outside this"
        " reduction and may be unbounded",
        "The last counted delivery-review round is round N",
        "the single grace verification round is round N+1 with declared bound N"
        " and remains outside the count",
        "A reopened pass preserves the logical round's number and kind and does"
        " not create another counted round",
        "every obtained pass, including a grace or reopened pass, remains in the"
        " supplied history",
        "typed blocker `review.loop-bound-reached` naming the open findings and does"
        " not run another round",
        "by that lens's closure report, by that lens's withdrawal with its reason,"
        " or, for a finding it filed as a deferral, by that deferral",
        "A deferral's follow-up is a tracked item the executor records before the"
        " delivery reports done",
        "the deferral's evidence names what that item must say, and the lens files"
        " nothing itself",
        "One tracked item may carry several deferrals, one item per shippable"
        " outcome",
        "Where no tracker is configured, those follow-up items are the actionable"
        " tracking handoff in the executor's delivery result rather than a"
        " blocker",
        "A deferral is fixed only when a later round of the lens that filed it lists it"
        " in `resolvedFindings` with the state `closed`, `fixed` or `withdrawn`.",
        "In each verification round a lens re-checks every finding it deferred in an"
        " earlier round and lists each one it finds fixed.",
        "A deferral listed as `deferred` or `open`, listed only by another lens, or not"
        " listed is still deferred, and the close-out files its follow-up item; a result"
        " that leaves a deferral out is still a valid result.",
        "The review is bound to the release installed when the delivery's first"
        " round is acquired: a release installed mid-review is recorded and does"
        " not invalidate rounds already carried, and the delivery's closing record"
        " names the bound release's `releaseId` and `archiveSha256`",
        "A lens result may mark some of its own findings as late: findings that"
        " lens raised against lines unchanged since its own most recent"
        " result-carrying round before this one",
        "A late finding is still a finding and is reduced exactly like any other,"
        " so the mark never changes the outcome of a round",
        "The mark is visible dissent about the lens rather than about the"
        " candidate, and the returned value carries every marked finding with the"
        " lens and the round that filed it",
        "A late finding a lens recorded as a deferral rather than as a finding is"
        " marked late in that deferral, and neither the returned value nor the"
        " count below carries it",
        "P0 and P1 findings are blocking. A P0 is never deferred, and neither is a"
        " P1, except one a delivery review's verification round files first"
        " outside the delta",
        "Under `review.green/1` that exception is limited to `expansion` scope",
        "An `in_contract` P2 or P3 deferral requires the consumer to declare"
        " `review.green/2` in the review obligation's accepted payload specs",
        "That version admits `in_contract` and `expansion` deferrals under the"
        " same rule, never `adjacent` findings",
    ),
    "skills/obtain-review/SKILL.md": (
        "`granted`: round k past the grace round with declared bound N, obtained under a grant recorded for one"
        " subject and one delta, outside the count;",
        "a grace round is a verification round, and so is a granted round, over its granted delta.",
        "A lens's assessment round is its first result-carrying round for the"
        " loop, and it reviews the whole review subject",
        "The delivery's selected lens set is fixed before its first round and"
        " remains fixed for every later round",
        "its delta runs from the candidate of that lens's most recent"
        " result-carrying entry",
        "A grace round obtained at the bound is such a verification round, like"
        " any other, with no special kind, scope, or carry-forward",
        "one active retained entry from every prior round in which that lens was"
        " selected",
        "binding tuple with its result-less state where the acquisition failed",
        "A round in which the lens was not selected requires no nonexistent entry",
        "and nothing else, nothing narrower",
        "The previous candidate's `candidateRef` is read from the lens's most"
        " recent result-carrying entry",
        "An assessment round spans no delta and needs no resolution pair",
        "a pair of the exact `candidateRef` text (its `opaque` member) and the"
        " revision it resolves to",
        "matches each pair's `candidateRef` text by equality, never by parsing",
        "The lens re-derives its carried set from those entries",
        "returns `changes-requested` with a P0 finding naming the defect",
        "when a prior round in which the lens was selected is accounted for by"
        " neither an obtained entry nor a result-less one",
        "when a resolution is missing, unpaired, or paired with a reference that is"
        " neither of the two the delta spans",
        "or when any narrower scope is supplied",
        "report each one closed, open, raised with its new severity, withdrawn with"
        " its reason, or still deferred",
        "then to review the delta between the previous round's candidate and this"
        " one",
        "filed severity and in-scope status are a floor: the filing lens may raise"
        " them on re-check and never lower them",
        "A carried P0 or P1 is discharged only by the filing lens's closure report"
        " or by that lens's withdrawal with its reason, never by a later deferral",
        "a finding the lens filed as a deferral is discharged by that deferral",
        "A new finding outside the delta is filed only at P0",
        "and its approval condition against the delta the lens derives itself,"
        " and the executor adds no list",
        "and a P1 first filed outside the delta in a delivery-review verification"
        " round",
        "a change adopted differently from its approval condition, or declined,"
        " is re-checked like any carried finding",
        "The approval conditions add to the carried-finding re-check and the"
        " late-finding marking; they replace neither",
        "That out-of-delta rule is delivery review's; plan review, the"
        " `unbounded` case, has no deferral path and files such a finding at P0"
        " or P1",
        "Every lens result ends its `evidence` with approval conditions: for each"
        " finding it raises, deferrals included, whether the change that finding"
        " proposes, adopted as written, resolves it",
        "Approval conditions are report text inside `evidence`;"
        " `review-lens-result/1` does not change, and nothing enforces them",
        "recorded as a deferral with a follow-up item",
        "belong in `evidence` as deferrals with a follow-up item",
        "A deferral's follow-up is a tracked item, and the executor records it, not"
        " the lens",
        "the lens records in its evidence what that item must say: the outcome the"
        " item must reach, the deferral's identifier, and the lens that filed it",
        "A lens is read-only and files nothing itself",
        "One tracked item may carry several deferrals, one item per shippable"
        " outcome",
        "Where no tracker is configured, those follow-up items are the actionable"
        " tracking handoff in the executor's delivery result rather than a"
        " blocker",
        "A round obtained only because the base moved, under an unchanged"
        " deliverable identity, does not count against the bound",
        "Within that case the round counter advances only when the candidate's"
        " deliverable identity differs from the round before",
        "A round obtained for any other reason counts against the bound even"
        " where the identity is unchanged",
        "a round obtained to dispute a finding, to carry an authorized repair,"
        " or to retry an acquisition that failed under unchanged deliverable"
        " identity spends the bound like any other",
        "The bound measures dissent, not the merge traffic a delivery happens to"
        " sit behind",
        "A reopened round is realized like the round it reopens, keeping that"
        " round's kind, its lens set, and its carry-forward rules",
        "The portable Python reducer receives every obtained pass in"
        " `round_history`",
        "The reducer verifies every content digest and requires the two entry"
        " lists to be byte-identical",
        "Equal caller summary digests, an unchanged deliverable token alone, or"
        " a missing comparison cannot reopen a round",
        "The provider rejects mixed legacy and history shapes, unknown members,"
        " incomplete history, stale comparison bindings, and an outer candidate"
        " that is not the exact final active candidate",
        "where it is unchanged the replay reopens the round bound to the previous"
        " candidate, whether that round is still open or already closed, carrying"
        " its number, its kind, its declared lens set, and its carried findings",
        "Every later result-carrying round of that lens that advances the round"
        " counter is a verification round",
        "identity is unchanged only when the diff of the new candidate against"
        " its base is byte-identical to the diff of the previous candidate"
        " against its base, over the same set of paths, with no path added,"
        " removed, or renamed",
        "For this comparison, a diff consists of each path and its added and"
        " removed line bytes; hunk position headers and unchanged context lines"
        " do not participate",
        "The executor computes that comparison and retains its output as"
        " evidence; a comparison that was not run, or that reports any"
        " difference at all, is a differing identity",
        "a rebase whose conflict resolution altered one delivered byte spends a"
        " round like any other change",
        "not the reason the base moved, not the disjointness of the upstream"
        " commits, and not a lens's agreement that nothing changed",
        "the lens's retained entry for that round number is the replay's entry",
        "the superseded entry stays in the delivery's history but is supplied"
        " neither as carry-forward nor as that round's entry to the reduction",
        "the entries a later round carries include no more than one active entry"
        " per lens per logical round, and that later round's delta runs from the"
        " replayed candidate",
        "A result may also carry `lateFindings`, each naming one of that same"
        " result's own `findings` that the lens raised late; a lens carries none"
        " on its assessment round, and acquisition rejects the member outright in"
        " a first round, where no lens has a round behind it",
        "Realize every lens with a brief that states where in the loop its round"
        " sits",
        "The template is the shape of every lens brief, whether the realization"
        " is harness-supplied or follows the host convention",
        "The brief uses exactly one of these round statements",
        "`ordinary counted`: round k of N",
        "`grace`: round N+1 with declared bound N",
        "`reopened`: reopened round k",
        "`unbounded`: unbounded round k",
        "Plan review is the `unbounded` case because `$plan-work` leaves it"
        " boundless: its rounds are realized outside the bound-and-reduction machinery"
        " `$review-work` describes, count against no bound that workflow reduces"
        " against, and reach no `review.loop-bound-reached`",
        "every reviewer, in plan review and delivery review alike, optimizes for"
        " the lowest number of rounds, and a finding the lens can raise now is"
        " raised now",
        "asks the lens for a conscious effort to find everything it can in this"
        " round",
        "every finding the lens can raise against lines unchanged since its own"
        " most recent result-carrying round was expected in that round",
        "A finding the lens raises after its assessment round against lines"
        " unchanged since its own most recent result-carrying round is still a"
        " finding, judged on its merits like any other, and the lens marks it late"
        " in its own report",
        "Such a finding falls outside that round's delta and remains subject to"
        " the out-of-delta rule: `lateFindings` names only"
        " findings the result filed, and a late finding that rule keeps out of"
        " `findings` is marked late in the deferral it records instead",
        "The mark is dissent about the lens, not about the candidate, and it"
        " never changes what the round reduces to",
        "Round N, the last counted round, is judged exactly as any other, and the"
        " brief says so",
        "A lens neither aligns because no repair room remains nor blocks to force"
        " an escalation; the grace round and the deferral rule handle a real"
        " finding raised at the bound",
        "Every selected lens runs in its own clean checkout of the prepared"
        " candidate tree, separate from the executor and every other lens",
        "verify that the checkout's tree SHA equals the prepared candidate tree"
        " and that its status is clean immediately before the lens reads it",
        "Repeat both checks after the lens finishes",
        "Temporary probes are permitted only in that lens's private checkout and"
        " must be removed before the ending identity and clean-status checks",
        "The lens names the reviewed tree SHA and both successful identity checks"
        " in its evidence",

        "In that checkout the lens runs the adopting repository's scoped check"
        " set, never its full suite; the full suite runs once, outside the"
        " round, at the delivery's tail",
        "A lens needing evidence beyond that set names each additional test"
        " file, one path at a time, with what it is evidence for, and never"
        " widens a run to a directory",
        "A lens that mutates or injects faults limits both to the candidate's"
        " changed lines and the code that calls them, and says so in its"
        " evidence",
    ),
    "skills/obtain-review/references/round-brief-template.md": (
        "a new finding outside the delta is filed only at P0",
        "for delivery review, a new finding outside the delta is filed only at"
        " P0, and a P1 becomes a deferral with a follow-up item; for plan review"
        " (`unbounded`), it is filed at P0 or P1, with no deferral",
        "re-check every carried finding and its approval condition against the"
        " delta this lens derives itself from its most recent result-carrying"
        " entry and this round, then review that delta; the executor adds no"
        " list",
        "for delivery review, the deferrable findings",
        "A change adopted differently from its approval condition, or declined,"
        " is re-checked like any carried finding",
        "The approval conditions add to the carried-finding re-check and the"
        " late-finding marking; they replace neither",
        "End `evidence` with the approval conditions: for each finding this"
        " result raises, deferrals included, whether the change that finding proposes,"
        " adopted as written, resolves it",
        "Approval conditions are report text inside `evidence`; the result shape"
        " does not change, and nothing enforces them",

        "The lens runs the adopting repository's scoped check set in its own"
        " checkout, never the repository's full suite: the full suite runs once,"
        " outside the round, at the delivery's tail",
        "names each additional test file, one path at a time, with what it is"
        " evidence for, and never widens a run to a directory",
        "A lens that mutates or injects faults limits both to the candidate's"
        " changed lines and the code that calls them, and says so in its"
        " evidence",
    ),
    "skills/run-delivery/templates/round-brief.md": (
        "Run the scoped check set below in your checkout, never the"
        " repository's full suite",
        "Mutation and fault injection stay on the candidate's changed lines and"
        " the code that calls them, and your `evidence` says so",
        "names each additional test file, one path at a time, with what it is"
        " evidence for; never widen a run to a directory",
        "the full suite runs once, outside the round, at the delivery's tail",
    ),
    "personas/testing-policy.md": (
        "Limit mutation and fault injection to the candidate's changed lines and"
        " the code that calls them",
        "say in your evidence that your mutants kept to that scope",
        "Run the scoped check set your brief names, never the full suite",
    ),
    "skills/execute-work/SKILL.md": (
        "state the bound in effect for the delivery",
        "The mandated lenses are the two the delivery product ships, correctness"
        " and testing, under the names the adopting repository declares for them",
        "Every other lens is the executor's own selection, chosen by the depth of"
        " the delivery, and the declaration names the mandated pair, the full"
        " selected set, and the reason for the selection",
        "A repository cannot widen what counts as mandated",
        "Never declare a second bound for the same delivery",
        "The review is bound to the release installed when the delivery's first"
        " round is acquired: record a release installed mid-review, keep every"
        " round already carried valid, and name the bound release's `releaseId`"
        " and `archiveSha256` in the delivery's closing record",
        "The lens set is declared before the first round and held unchanged for the"
        " delivery",
        "no lens is added after the first round",
        "dropping a lens disposes of nothing it filed",
        "record a disposition for every finding, each citing the lens",
        "The executor closes, defers, and declines nothing on its own judgement",
        "Reaching the bound with dissent open, or with a failed acquisition and"
        " no round left, is terminal. With dissent open, record the typed blocker"
        " `review.loop-bound-reached` naming the open findings, report `partial`,"
        " and stop",
        "record the same blocker naming the failed lens, report `partial`, and stop",
        "When every lens is aligned at the bound and a required change would alter"
        " the candidate, the delivery obtains exactly one grace verification round"
        " for that change",
        "at most once per delivery, declared as the grace round when it is obtained",
        "The grace round is an ordinary verification round under the same lens set"
        " and the same carry-forward rules",
        "If the grace round does not align, or a further candidate change is required"
        " after it, record the typed blocker `review.loop-bound-reached` naming"
        " what is open, report `partial`, and stop",
        "The grace round is not available with dissent open or where the latest"
        " round was blocked by a failed acquisition",
        "Before the delivery reports done, every finding any lens recorded as a"
        " deferral has a tracked follow-up item recorded through the tracker's"
        " `create-work`",
        "one item per shippable outcome, each deferral cited by its identifier and"
        " the lens that filed it, related to the delivering work item",
        "A deferral with no tracked item is an open item for the finish line",
        "record the typed blocker `review.deferral-untracked` naming the deferrals"
        " that lack one, report `partial`, and stop",
        "Where no tracker is configured, those follow-up items are the actionable"
        " tracking handoff in the executor's delivery result rather than a blocker",
        "against it, and record a disposition for every finding, each citing the"
        " lens; - name the release the review is bound to by its `releaseId` and"
        " `archiveSha256`, and any release installed mid-review; these release"
        " identifiers form the delivery's closing record for its review-bound"
        " identity;",        "Report the result category, execution posture, completed scope and"
        " finish-line items, sensor results, retained evidence, review provenance"
        " and outcome, the bound review release's `releaseId` and `archiveSha256`,"
        " any release installed mid-review, compounding outcome",
    ),
    "skills/plan-work/SKILL.md": (
        "Plan review carries no round bound",
        "Every plan-review lens ends its result's `evidence` with approval"
        " conditions: for each finding, whether the change it proposes, adopted"
        " as written, resolves it",
        "re-checks each carried finding and its approval condition against the"
        " delta the lens derives itself, and a change adopted differently or declined"
        " is re-checked like any carried finding",
        "In a follow-up round, a new finding against unchanged plan text is"
        " raised only at P0 or P1, because a plan has no deferral path",
        "it runs until its lenses align unless the operator ends it by decision,"
        " and no round count ends it",
        "Plan review is separate from the delivery review that `$review-work`"
        " bounds",
        "A plan review that is not converging may end by operator decision rather"
        " than by count; termination is not guaranteed",
        "Each plan-review lens carries this mandate in its own round brief",
        "its `plan-review` command runs these rounds for any plan, before the plan"
        " is a delivery and with no delivery file, binding or record:"
        " `plan-review prepare --plan <path> --lenses <ids>`",
        "The plan names its review with `reviewSlug: <slug>` in its front matter,"
        " committed before round 1, so renaming the plan file keeps its review",
        "when the plan becomes a delivery, its `lead-setup` or `lead-init` adopts"
        " that store, so the delivery's plan chapter shows every round",
        "Leaving plan review unbounded is a recorded decision rather than an"
        " omission, so a later plan review does not re-derive the question",
        "every lens reviewing a plan optimizes for the lowest number of rounds",
        "every finding a lens can raise against the plan as it stands is raised in"
        " the current round, not held for a later one",
        "One sufficient signal is a round after the first that raises a finding"
        " not raised before while"
        " leaving the number of open findings no lower than the round before it."
        " Surfacing that signal to the operator is the caller's responsibility;"
        " supplying the channel is outside this workflow's scope:"
        " a plan-review round is realized outside this workflow, which neither"
        " carries a channel to the operator nor assumes one",
        "The caller running the loop is what puts each round in front of the"
        " operator who may end it, and where the caller surfaces nothing the loop"
        " still runs to alignment with no one positioned to end it early",
        "For each unit that extends a registry, enum, or counted collection, search"
        " the existing tests for literal identifiers, arrays, and counts that will"
        " become stale",
        "Allocate separate resources or name the repository or host mechanism that"
        " serializes their use, including its owner and release point",
    ),
    "skills/compound-delivery-kernel/SKILL.md": (
        "Declare the delivery-review round bound before its first round; every"
        " round of delivery review counts, except one grace round obtained at the"
        " bound and a round reopened because the base moved under an unchanged"
        " deliverable identity; the default is four rounds",
        "Unbounded plan-review rounds count against no delivery-review bound",
        "Later rounds verify closure and review the delta",
        "only P0 and P1 findings block",
        "the lens, not the executor, closes or defers a finding",
        "Name the tracked follow-up item recorded for every deferral any lens"
        " filed",
        "One tracked item may carry several deferrals, one item per shippable"
        " outcome",
        "Where no tracker is configured, those follow-up items are the actionable"
        " tracking handoff in the executor's delivery result rather than a"
        " blocker",
    ),
    "skills/orchestrate-work/references/orchestration-guide.md": (
        "then files a follow-up for each finding still deferred at its story's last"
        " captured round, journals `delivery.closed`",
        "A deferral is fixed only when a later round of the lens that filed it lists it"
        " in `resolvedFindings` as `closed`, `fixed` or `withdrawn`; one listed as"
        " `deferred` or `open`, listed by another lens, or not listed stays deferred, and"
        " the close-out files its follow-up.",
        "A delivery file that declares `\"noDeferrals\": true` takes no deferrals: a"
        " finding still deferred when its story merges is journalled as a"
        " `deferral.breached` on the story, shown in \"Needs you\" and holding the close"
        " until the lead resolves it with `lead-resolve`, and no follow-up is filed for"
        " it.",
    ),
    "skills/run-delivery/references/config.md": (
        '"noDeferrals": true, // optional: the delivery takes no deferrals. A finding'
        " still deferred // when its story merges is a deferral.breached the lead"
        " resolves with // lead-resolve, never a follow-up; false or absent, it is"
        " filed as one",
    ),
}


class ReviewBoundCorpusTests(unittest.TestCase):
    """Pin the bounded-convergence rules in the shipped workflow text."""

    def test_bounded_convergence_phrases_are_present(self) -> None:
        for relative, phrases in REQUIRED_PHRASES.items():
            normalized = " ".join(
                (ROOT / relative).read_text(encoding="utf-8").split()
            )
            for phrase in phrases:
                with self.subTest(path=relative, phrase=phrase):
                    self.assertIn(phrase, normalized)

if __name__ == "__main__":
    unittest.main()
