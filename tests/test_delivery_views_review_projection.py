"""The one projection from review outcomes to `roundDetail`, as a plan review uses it, and C4a's fitting.

The native review cards' use of the same projection is held by the existing native-review tests and goldens, which pass
unchanged across the move. Here: a plan review's fixed closures carry the commit of the round that reports them closed,
and whatever the review's length, the fitted `planReview` passes the plan validator within 256 KiB.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tests.delivery_views_fixtures import ROOT, VIEW, reading, reference, render, report, views_common
import review_projection  # noqa: E402  (beside views_common, on the path the fixtures put first)


A, B = "lens.outcome-correctness", "lens.adversarial-testing"
COMMITS = {1: "1" * 40, 2: "2" * 40, 3: "3" * 40}


def outcome(number: int, results: dict, *, candidate: str | None = None, aligned: bool = False) -> dict:
    """A plan-review round as `plan-review reduce` stores it: one obtained entry per lens."""
    entries = []
    for lens, (verdict, findings, closures) in results.items():
        ref = candidate or COMMITS[number]
        binding = {"subjectRef": "plan", "candidateRef": ref, "round": number}
        entries.append({"lens": lens, "state": "obtained", "binding": binding, "result": {
            "schemaVersion": "review-lens-result/1", "lensId": lens, **binding, "outcome": verdict,
            "findings": findings, "resolvedFindings": closures, "evidence": ["the plan"]}})
    return {"round": number, "outcome": "aligned" if aligned else "unresolved", "finishedAt": f"2026-10-30T1{number}:00:00Z",
            "entries": entries}


def finding(ident: str, severity: str = "P1", summary: str = "A finding.") -> dict:
    return {"id": ident, "severity": severity, "summary": summary, "state": "open"}


def closure(ident: str, state: str = "fixed", resolution: str = "Fixed in the plan.") -> dict:
    return {"id": ident, "state": state, "resolution": resolution}


def plan(review: dict) -> dict:
    """The smallest valid plan holding the review."""
    return {"schemaVersion": "delivery-plan/1", "updated": "2026-10-30T12:00:00Z",
            "outcome": {"summary": "s", "text": "t"}, "requiredLenses": [], "proofKinds": [], "units": [],
            "finish": [], "approved": {"at": "2026-10-30T12:00:00Z", "snapshot": {"units": [], "finish": []}},
            "changes": [], "evidence": {}, "planReview": review}


class PlanReviewProjectionTests(unittest.TestCase):
    def test_each_fixed_closure_carries_the_commit_of_the_round_that_reports_it_closed(self) -> None:
        outcomes = [
            outcome(1, {A: ("changes-requested", [finding("oc-r1-1"), finding("oc-r1-2", "P2", "Line one\nline two")], []),
                        B: ("aligned", [], [])}),
            outcome(2, {A: ("changes-requested", [finding("oc-r2-1")],
                            [closure("oc-r1-1"), closure("oc-r1-2", "withdrawn", "Not a problem.")]),
                        B: ("aligned", [], [])}),
            outcome(3, {A: ("aligned", [], [closure("oc-r2-1", "closed", "Round three confirms it.")]),
                        B: ("aligned", [], [])}, aligned=True),
        ]
        rounds = review_projection.round_detail(outcomes, COMMITS)
        self.assertEqual(rounds, [
            {"round": 1, "candidateRef": "1" * 40, "at": "2026-10-30T11:00:00Z", "outcome": "changes",
             "findings": {"P0": 0, "P1": 1, "P2": 1, "P3": 0},
             "verdicts": {A: "changes", B: "approve"},
             "raised": [{"id": "oc-r1-1", "lens": A, "severity": "P1", "summary": "A finding.", "state": "resolved"},
                        {"id": "oc-r1-2", "lens": A, "severity": "P2", "summary": "Line one line two",
                         "state": "resolved"}],
             "settled": []},
            {"round": 2, "candidateRef": "2" * 40, "at": "2026-10-30T12:00:00Z", "outcome": "changes",
             "findings": {"P0": 0, "P1": 1, "P2": 0, "P3": 0},
             "verdicts": {A: "changes", B: "approve"},
             "raised": [{"id": "oc-r2-1", "lens": A, "severity": "P1", "summary": "A finding.", "state": "resolved"}],
             "settled": [{"id": "oc-r1-1", "lens": A, "state": "fixed", "fixCommit": "2" * 40,
                          "resolution": "Fixed in the plan."},
                         {"id": "oc-r1-2", "lens": A, "state": "dropped", "fixCommit": None,
                          "resolution": "Not a problem."}]},
            {"round": 3, "candidateRef": "3" * 40, "at": "2026-10-30T13:00:00Z", "outcome": "approve",
             "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 0},
             "verdicts": {A: "approve", B: "approve"},
             "raised": [],
             "settled": [{"id": "oc-r2-1", "lens": A, "state": "fixed", "fixCommit": "3" * 40,
                          "resolution": "Round three confirms it."}]},
        ])
        review = review_projection.fit_plan_review(rounds, [A, B], "aligned")
        self.assertEqual(review, {"lenses": [A, B], "state": "aligned", "rounds": rounds})
        views_common.validate_plan(plan(review))

    def test_a_round_every_lens_approved_with_notes_still_open_says_so(self) -> None:
        notes = [finding("oc-r1-1", "P3")]
        rounds = review_projection.round_detail([
            outcome(1, {A: ("aligned", notes, []), B: ("aligned", [], [])}),
            outcome(2, {A: ("aligned", [], []), B: ("changes-requested", [], [])}),
            outcome(3, {A: ("aligned", [], []), B: ("aligned", [], [])}, aligned=True),
        ], COMMITS)
        self.assertEqual([entry["outcome"] for entry in rounds], ["notes-open", "changes", "approve"])
        views_common.validate_plan(plan(review_projection.fit_plan_review(rounds[:2], [A, B], "open")))
        # An open note that blocks is never an approval with notes, whichever round carried it, and a blocked round reads the same.
        carried = outcome(1, {A: ("changes-requested", [finding("oc-r1-1", "P1")], []), B: ("aligned", [], [])})
        kept = outcome(2, {A: ("aligned", [], [closure("oc-r1-1", "open", "Still open.")]), B: ("aligned", [], [])})
        closed = outcome(2, {A: ("aligned", [], [closure("oc-r1-1")]), B: ("aligned", [], [])})
        self.assertEqual([entry["outcome"] for entry in review_projection.round_detail([carried, kept], COMMITS)], ["changes", "changes"])
        # Nothing open leaves nothing to call a note, and an outcome the projection doesn't know stays unsaid.
        self.assertEqual([entry["outcome"] for entry in review_projection.round_detail([carried, closed], COMMITS)], ["changes", None])
        other = outcome(1, {A: ("aligned", [finding("oc-r1-1", "P3")], []), B: ("aligned", [], [])})
        other["outcome"] = "paused"
        self.assertIsNone(review_projection.round_detail([other], COMMITS)[0]["outcome"])
        # A severity filed lower later doesn't undo the strongest filing.
        lowered = outcome(2, {A: ("aligned", [finding("oc-r1-1", "P3")], []), B: ("aligned", [], [])})
        self.assertEqual([entry["outcome"] for entry in review_projection.round_detail([carried, lowered], COMMITS)], ["changes", "changes"])
        stopped = outcome(1, {A: ("aligned", [finding("oc-r1-1", "P3")], []), B: ("aligned", [], [])})
        stopped["outcome"] = "blocked"
        self.assertEqual(review_projection.round_detail([stopped], COMMITS)[0]["outcome"], "notes-open")
        schema = json.loads((Path(views_common.__file__).parents[1] / "references" / "delivery-plan.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$defs"]["reviewRound"]["properties"]["outcome"]["enum"], ["approve", "changes", "notes-open", None])
        # A lens that could not be obtained leaves the round without a stated result.
        missing = outcome(1, {A: ("aligned", [], []), B: ("aligned", [], [])})
        missing["entries"][1]["state"] = "unavailable"
        self.assertIsNone(review_projection.round_detail([missing], COMMITS)[0]["outcome"])

    def test_a_round_over_thirty_findings_lists_the_worst_thirty_and_counts_the_rest(self) -> None:
        findings = [finding(f"oc-r1-{i}", "P3" if i < 10 else "P1") for i in range(35)]
        rounds = review_projection.round_detail([
            outcome(1, {A: ("changes-requested", findings, []), B: ("aligned", [], [])}),
        ], COMMITS)
        rounds[0]["settled"] = [{"id": f"x-{i}", "lens": A, "state": "fixed" if i == 30 else "open",
                                 "fixCommit": "1" * 40 if i == 30 else None, "resolution": "r"} for i in range(31)]
        review = review_projection.fit_plan_review(rounds, [A, B], "open")
        entry = review["rounds"][0]
        self.assertEqual(len(entry["raised"]), 30)
        self.assertEqual([note["severity"] for note in entry["raised"]], ["P1"] * 25 + ["P3"] * 5)
        self.assertEqual(entry["clipped"], {"findings": 5, "closures": 1, "texts": False})
        # The fixed closure is listed first and keeps its commit; an open one is the one left out.
        self.assertEqual(entry["settled"][0], {"id": "x-30", "lens": A, "state": "fixed", "fixCommit": "1" * 40,
                                               "resolution": "r"})
        self.assertEqual(entry["findings"], {"P0": 0, "P1": 25, "P2": 0, "P3": 10})
        views_common.validate_plan(plan(review))

    def test_a_fold_over_rounds_holding_over_thirty_closures_counts_them_all(self) -> None:
        outcomes, commits = [], {}
        for number in range(1, 35):
            commits[number] = f"{number:040x}"
            raised = [finding(f"oc-r{number}-{i}", "P2") for i in range(12)]
            carried = [closure(f"oc-r{number - 1}-{i}") for i in range(12)] if number > 1 else []
            outcomes.append(outcome(number, {A: ("changes-requested", raised, carried), B: ("aligned", [], [])},
                                    candidate=commits[number]))
        rounds = review_projection.round_detail(outcomes, commits)
        review = review_projection.fit_plan_review(rounds, [A, B], "open")
        entries = review["rounds"]
        self.assertEqual(len(entries), 32)
        self.assertEqual([entries[0]["round"], entries[1].get("fromRound"), entries[1]["round"], entries[2]["round"],
                          entries[-1]["round"]], [1, 2, 4, 5, 34])
        self.assertEqual(entries[1]["clipped"], {"findings": 36, "closures": 36, "texts": False})
        self.assertEqual(entries[1]["findings"], {"P0": 0, "P1": 0, "P2": 36, "P3": 0})
        self.assertEqual((entries[1]["raised"], entries[1]["settled"]), ([], []))
        self.assertEqual(entries[1]["verdicts"], {A: "changes", B: "approve"})
        self.assertEqual(entries[1]["candidateRef"], f"{4:040x}")
        views_common.validate_plan(plan(review))

    def test_the_worst_case_yields_32_entries_within_256_kib_keeping_every_listed_fix_commit(self) -> None:
        outcomes, commits = [], {}
        ident = lambda n, i: f"lens-r{n}-{i}-".ljust(64, "x")  # noqa: E731
        for number in range(1, 41):
            commits[number] = f"{number:040x}"
            raised = [finding(ident(number, i), "P1", "s" * 280) for i in range(32)]
            carried = [closure(ident(number - 1, i), "fixed" if i % 2 else "open", "r" * 600)
                       for i in range(32)] if number > 1 else []
            outcomes.append(outcome(number, {A: ("changes-requested", raised, carried), B: ("aligned", [], [])},
                                    candidate="c" * 2048))
            for entry in outcomes[-1]["entries"]:
                entry["binding"]["candidateRef"] = "c" * 2048
        rounds = review_projection.round_detail(outcomes, commits)
        review = review_projection.fit_plan_review(rounds, [A, B], "open")
        entries = review["rounds"]
        self.assertEqual(len(entries), 32)
        self.assertEqual((entries[1]["fromRound"], entries[1]["round"]), (2, 10))
        self.assertEqual([entry["round"] for entry in entries[2:]], list(range(11, 41)))
        self.assertLessEqual(views_common.plan_review_size(review), views_common.PLAN_REVIEW_BYTES)
        views_common.validate_plan(plan(review))
        # Every entry keeps its verdicts and counts; every closure it lists keeps its round's commit, fixed ones first.
        for entry in entries:
            self.assertEqual(entry["verdicts"], {A: "changes", B: "approve"})
            self.assertEqual(entry["findings"]["P1"], 32 * (9 if entry.get("fromRound") else 1))
            states = [note["state"] for note in entry["settled"]]
            self.assertEqual(states, sorted(states, key=lambda state: state != "fixed"))
            for note in entry["settled"]:
                self.assertEqual(note["fixCommit"], commits[entry["round"]] if note["state"] == "fixed" else None)
        # The newest entry lists what it can; whatever an entry doesn't list, it counts.
        self.assertTrue(entries[-1]["raised"])
        for entry in entries[2:]:
            listed = len(entry["raised"]) + entry.get("clipped", {}).get("findings", 0)
            self.assertEqual(listed, 32)
            closed = len(entry["settled"]) + entry.get("clipped", {}).get("closures", 0)
            self.assertEqual(closed, 32)

    def test_a_native_review_projects_as_it_did_before_the_move(self) -> None:
        # Without commits, the projection is the native cards': deferred issues, details flags and the reported commit.
        rounds = review_projection.round_detail([
            {"round": 1, "outcome": "unresolved", "entries": [
                {"lens": A, "state": "obtained", "binding": {"candidateRef": "c1"}, "result": {
                    "outcome": "changes-requested", "findings": [
                        {"id": "F1", "severity": "P2", "summary": "s", "state": "deferred", "deferredIssue": "FX-9"}],
                    "resolvedFindings": []}},
                {"lens": B, "state": "missing", "binding": {"candidateRef": "c1"}}]}])
        self.assertEqual(rounds, [{"round": 1, "candidateRef": "c1", "at": None, "outcome": "changes",
                                   "findings": {"P0": 0, "P1": 0, "P2": 1, "P3": 0},
                                   "verdicts": {A: "changes", B: "unavailable"},
                                   "raised": [{"id": "F1", "lens": A, "severity": "P2", "summary": "s",
                                               "state": "deferred", "filed": "deferred", "deferredIssue": "FX-9"}],
                                   "settled": [], "detailsUnavailable": True}])


DEFERRED = ROOT / "tests" / "fixtures" / "delivery-views" / "round-card-deferred" / "document.json"


class ClosureOnceTests(unittest.TestCase):
    """A closure counts once: the same lens listing a closure again, with no raise of the finding since, adds no
    settled note and changes no state, in both projections."""

    COMMITS = {number: str(number) * 40 for number in range(1, 5)}

    def relisted(self) -> list[dict]:
        return [
            outcome(1, {A: ("changes-requested", [finding("oc-r1-1")], []), B: ("aligned", [], [])}),
            outcome(2, {A: ("aligned", [], [closure("oc-r1-1")]), B: ("aligned", [], [])}),
            outcome(3, {A: ("aligned", [], [closure("oc-r1-1", "closed", "Still fixed.")]), B: ("aligned", [], [])},
                    aligned=True),
        ]

    def settled(self, rounds: list[dict]) -> list[list[tuple]]:
        return [[(note["lens"], note["id"], note["state"]) for note in row["settled"]] for row in rounds]

    def test_the_same_lens_closing_a_finding_again_adds_no_note_in_either_projection(self) -> None:
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None):
                rounds = review_projection.round_detail(self.relisted(), commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "fixed")], []])
                self.assertEqual(rounds[0]["raised"][0]["state"], "resolved")
        # A withdrawal is a closure too: listed again, it counts once.
        withdrawn = [
            outcome(1, {A: ("changes-requested", [finding("oc-r1-1")], []), B: ("aligned", [], [])}),
            outcome(2, {A: ("aligned", [], [closure("oc-r1-1", "withdrawn", "Not a problem.")]), B: ("aligned", [], [])}),
            outcome(3, {A: ("aligned", [], [closure("oc-r1-1", "withdrawn", "Still not.")]), B: ("aligned", [], [])}),
        ]
        # A relist in another word changes nothing: the finding stays resolved and no note is added.
        reworded = self.relisted()[:2] + [
            outcome(3, {A: ("aligned", [], [closure("oc-r1-1", "deferred", "Later.")]), B: ("aligned", [], [])}),
        ]
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None, closed="withdrawn"):
                rounds = review_projection.round_detail(withdrawn, commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "dropped")], []])
                self.assertEqual(rounds[0]["raised"][0]["state"], "resolved")
            with self.subTest(plan=commits is not None, closed="reworded"):
                rounds = review_projection.round_detail(reworded, commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "fixed")], []])
                self.assertEqual(rounds[0]["raised"][0]["state"], "resolved")
        review = review_projection.fit_plan_review(review_projection.round_detail(self.relisted(), self.COMMITS),
                                                   [A, B], "closed")
        self.assertEqual(sum(len(row["settled"]) + row.get("clipped", {}).get("closures", 0)
                             for row in review["rounds"]), 1)
        self.assertEqual(review["rounds"][1]["settled"][0]["fixCommit"], "2" * 40)

    def test_a_finding_raised_again_and_closed_again_counts_again(self) -> None:
        outcomes = self.relisted()[:2] + [
            outcome(3, {A: ("changes-requested", [finding("oc-r1-1")], []), B: ("aligned", [], [])}),
            outcome(4, {A: ("aligned", [], [closure("oc-r1-1")]), B: ("aligned", [], [])}, candidate=self.COMMITS[4],
                    aligned=True),
        ]
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None):
                rounds = review_projection.round_detail(outcomes, commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "fixed")], [], [(A, "oc-r1-1", "fixed")]])
                self.assertEqual(rounds[2]["raised"][0]["state"], "resolved")
                if commits is not None:
                    self.assertEqual(rounds[3]["settled"][0]["fixCommit"], "4" * 40)
        # A closure that left it deferred isn't a resolution: the later fix still counts.
        deferred = self.relisted()[:1] + [
            outcome(2, {A: ("aligned", [], [closure("oc-r1-1", "deferred", "Later.")]), B: ("aligned", [], [])}),
            outcome(3, {A: ("aligned", [], [closure("oc-r1-1")]), B: ("aligned", [], [])}, aligned=True),
        ]
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None, deferred=True):
                rounds = review_projection.round_detail(deferred, commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "deferred")], [(A, "oc-r1-1", "fixed")]])
                self.assertEqual(rounds[0]["raised"][0]["state"], "resolved")

    def test_another_lens_closing_the_same_id_settles_as_today_and_leaves_the_finding_alone(self) -> None:
        outcomes = [
            outcome(1, {A: ("changes-requested", [finding("oc-r1-1")], []), B: ("aligned", [], [])}),
            outcome(2, {A: ("changes-requested", [], []), B: ("aligned", [], [closure("oc-r1-1")])}),
            outcome(3, {A: ("changes-requested", [], []), B: ("aligned", [], [closure("oc-r1-1")])}),
        ]
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None):
                rounds = review_projection.round_detail(outcomes, commits)
                self.assertEqual(self.settled(rounds)[1], [(B, "oc-r1-1", "fixed")])
                self.assertEqual(rounds[0]["raised"][0]["state"], "unresolved")
        # Once the finding's own lens has closed it, another lens's closure of the id is still its own.
        after = [
            outcome(1, {A: ("changes-requested", [finding("oc-r1-1")], []), B: ("aligned", [], [])}),
            outcome(2, {A: ("aligned", [], [closure("oc-r1-1")]), B: ("aligned", [], [])}),
            outcome(3, {A: ("aligned", [], []), B: ("aligned", [], [closure("oc-r1-1")])}),
        ]
        for commits in (self.COMMITS, None):
            with self.subTest(plan=commits is not None, after=True):
                rounds = review_projection.round_detail(after, commits)
                self.assertEqual(self.settled(rounds), [[], [(A, "oc-r1-1", "fixed")], [(B, "oc-r1-1", "fixed")]])


class FiledStateTests(unittest.TestCase):
    """A raised finding keeps how its lens filed it beside the state later rounds give it, on both projections."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.outcomes = json.loads(DEFERRED.read_text(encoding="utf-8"))["reviewEvidence"]["WORK-1"]["outcomes"]

    def filings(self, rounds: list[dict]) -> list[tuple]:
        return [(note["id"], note["severity"], note["filed"], note["state"]) for note in rounds[0]["raised"]]

    def test_the_native_projection_keeps_each_deferred_filing_after_a_later_round_fixes_it(self) -> None:
        rounds = review_projection.round_detail(self.outcomes)
        self.assertEqual(self.filings(rounds), [("oc-1", "P2", "deferred", "resolved"), ("oc-2", "P3", "deferred", "resolved"),
                                                ("at-1", "P3", "deferred", "resolved"), ("at-2", "P3", "deferred", "resolved")])
        self.assertEqual(rounds[0]["outcome"], "approve")

    def report_rounds(self, outcomes: list[dict]) -> list[dict]:
        """The same review as a run's round reports: round 1 raises what its lenses filed, round 2 reports what it
        closed, and the run's finding history observes each deferred and then resolved."""
        first, second = outcomes
        raised = [{"id": finding["id"], "lens": entry["lens"], "severity": finding["severity"], "summary": finding["summary"],
                   "state": finding["state"], "deferredIssue": finding["deferredIssue"]}
                  for entry in first["entries"] for finding in entry["result"]["findings"]]
        resolved = [{"id": closure["id"], "state": closure["state"], "fixCommit": closure["fixCommit"], "deferredIssue": None}
                    for entry in second["entries"] for closure in entry["result"]["resolvedFindings"]]
        ids = [note["id"] for note in raised]
        history = [{"id": ident, "label": ident, "fields": [{"label": "State", "value": state}]}
                   for state in ("deferred", "resolved") for ident in ids]
        view = {**VIEW, "sections": [*VIEW["sections"],
                                     {"id": "reports", "items": [reference(1, "artifact-round-1"), reference(2, "artifact-round-2")]},
                                     {"id": "finding-history", "items": history}]}
        readings = {"artifact-round-1": reading(report(1, raised=raised, resolved=[])),
                    "artifact-round-2": reading(report(2, raised=[], resolved=resolved))}
        summary = render.summarize_run_view(view, {"runId": "run-7"})
        return render.with_round_reports(summary, view, readings, ["review-round-report/1"])["roundDetail"]

    def test_the_round_report_projection_keeps_each_deferred_filing_after_the_run_observes_it_resolved(self) -> None:
        self.assertEqual(self.filings(self.report_rounds(self.outcomes)),
                         [("oc-1", "P2", "deferred", "resolved"), ("oc-2", "P3", "deferred", "resolved"),
                          ("at-1", "P3", "deferred", "resolved"), ("at-2", "P3", "deferred", "resolved")])

    def test_a_finding_filed_open_reads_open_and_a_plan_review_says_nothing_of_filing(self) -> None:
        outcomes = json.loads(json.dumps(self.outcomes))
        outcomes[0]["entries"][0]["result"]["findings"][0].update(state="open")
        self.assertEqual(review_projection.round_detail(outcomes)[0]["raised"][0]["filed"], "open")
        # Each projection reads the filing from the finding's own state, not from whether it names a follow-up.
        self.assertEqual(self.report_rounds(outcomes)[0]["raised"][0]["filed"], "open")
        plan = review_projection.round_detail(outcomes, {1: "1" * 40, 2: "2" * 40})
        self.assertFalse(any("filed" in note for entry in plan for note in entry["raised"]))



class DeferralDetailTests(unittest.TestCase):
    """A deferral carries what its card's detail shows, a closure of it keeps the word it was closed with, and a
    finding's state is its own lens's; the hosted cut publishes all of it within its schema."""

    def outcomes(self) -> list[dict]:
        outcomes = json.loads(DEFERRED.read_text(encoding="utf-8"))["reviewEvidence"]["WORK-1"]["outcomes"]
        first = outcomes[0]["entries"][0]["result"]["findings"][0]
        first.update(failureScenario="A stale head\nis kept.", proposedChange="Rebase, then assert the head.",
                     deferredIssue="Pin that the queue line reads the head after a rebase, whatever the branch.")
        outcomes[1]["entries"][0]["result"]["resolvedFindings"][0]["state"] = "closed"
        return outcomes

    def test_a_deferral_carries_its_detail_and_its_closure_the_word_it_was_closed_with(self) -> None:
        rounds = review_projection.round_detail(self.outcomes())
        detailed, plain = rounds[0]["raised"][0], rounds[0]["raised"][1]
        self.assertEqual(detailed["detail"], {"failureScenario": "A stale head is kept.",
                                              "proposedChange": "Rebase, then assert the head.",
                                              "followUp": "Pin that the queue line reads the head after a rebase, whatever the branch."})
        # A follow-up too long for a key is the detail's prose, not a key the card would link.
        self.assertIsNone(detailed["deferredIssue"])
        # A deferral that records nothing more has no detail, so the native cards' entries stay as they were.
        self.assertNotIn("detail", plain)
        closed, fixed = rounds[1]["settled"][0], rounds[1]["settled"][1]
        self.assertEqual((closed["state"], closed["closedAs"]), ("fixed", "closed"))
        self.assertNotIn("closedAs", fixed)

    def test_an_open_finding_carries_no_detail_and_its_closure_no_word(self) -> None:
        outcomes = self.outcomes()
        outcomes[0]["entries"][0]["result"]["findings"][0]["state"] = "open"
        rounds = review_projection.round_detail(outcomes)
        self.assertNotIn("detail", rounds[0]["raised"][0])
        self.assertNotIn("closedAs", rounds[1]["settled"][0])

    def test_a_long_detail_text_is_cut_at_its_cap(self) -> None:
        outcomes = self.outcomes()
        outcomes[0]["entries"][0]["result"]["findings"][0]["failureScenario"] = "x" * 5000
        detail = review_projection.round_detail(outcomes)[0]["raised"][0]["detail"]
        self.assertEqual(len(detail["failureScenario"]), review_projection.DETAIL_LENGTH)

    def test_the_hosted_cut_publishes_a_deferrals_detail_within_its_schema(self) -> None:
        import importlib.util
        from jsonschema import Draft202012Validator
        from tests.delivery_views_fixtures import config
        spec = importlib.util.spec_from_file_location("public_projection_for_detail",
                                                      render.__file__.replace("render.py", "public_projection.py"))
        public = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(public)
        document = json.loads(DEFERRED.read_text(encoding="utf-8"))
        document["reviewEvidence"]["WORK-1"]["outcomes"] = self.outcomes()
        value = public.project(document, {}, config(), source_fingerprint="1" * 64)
        Draft202012Validator(public.SCHEMA).validate(value)
        public.validate(value)
        rounds = value["reviews"]["WORK-1"]["roundDetail"]
        self.assertEqual(rounds[0]["raised"][0]["detail"]["proposedChange"], "Rebase, then assert the head.")
        self.assertEqual(rounds[1]["settled"][0]["closedAs"], "closed")


if __name__ == "__main__":
    unittest.main()
