"""The program model, delivery-views' program.py: a program plan's Epics table, membership, and the hub's document.

The model is pure: what a repository holds (records, archives, previews, review records) reaches it through `find` and
`read`, so each case here hands it exactly the repository it describes. `run-delivery program-view`, which finds those
in a real repository, is tested end to end in tests/test_run_delivery_plan_preview.py.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import http.client
import http.server
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

import agent_skills
from tests.quiet_git import quieten


PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
MODEL = PRODUCT_ROOT / "skills/delivery-views/scripts/program.py"
SCHEMA = PRODUCT_ROOT / "skills/delivery-views/references/program.schema.json"

_spec = importlib.util.spec_from_file_location("program_model_under_test", MODEL)
program = importlib.util.module_from_spec(_spec)
sys.modules["program_model_under_test"] = program
_spec.loader.exec_module(program)

AT = "2026-12-03T12:00:00Z"
NOW = datetime.datetime(2026, 12, 3, 12, 0, 0, tzinfo=datetime.timezone.utc)
FOLDER = "docs/plans/data-layer"
PLAN = f"{FOLDER}/plan.md"
ALIGNED = json.dumps({"schemaVersion": "plan-review-evidence/1", "outcome": "unanimous-alignment"})
OPEN = json.dumps({"schemaVersion": "plan-review-evidence/1", "outcome": "ended-without-alignment"})
SECRET = "SENTINEL-not-to-be-echoed"

# Built like the admin data layer's program plan: HTML lists in a Scope cell, no Cut from column.
ADMIN = """---
reviewSlug: data-layer
---

# Data layer: one way to load server data

## Epics

Each epic runs as its own delivery.

| # | Epic | Scope | Depends on |
| --- | --- | --- | --- |
| 1 | [PH-1](PH-1-lists.md): Lists show skeleton rows | <ul><li>The list contract</li><li>Lookups un-gated</li></ul> | none |
| 2 | [PH-2](PH-2-rest.md): Remaining lists onto the cache | State loads and holidays | 1 |
| 3 | [PH-3](PH-3-infinite.md): Infinite lists | The `infiniteQuery$` adapter | 1 |
| 4 | Detail and form reads | Single-record pages | 1, 3 |

**Plan change.** Text after the table.

## Design
"""

STACKED = """# Stacked program

## Epics

| # | Epic | Scope | Depends on | Cut from |
| --- | --- | --- | --- | --- |
| 1 | [PH-1](PH-1-lists.md): One | a | none | |
| 2 | [PH-2](PH-2-rest.md): Two | b | 1 | `ship/PH-1-main` |
| 3 | [PH-3](PH-3-infinite.md): Three | c | 2 | integration-PH-2 |
"""


HOSTED = "https://views.example/d/" + "a" * 64
HOSTED_TWO = "https://views.example/d/" + "b" * 64

# A program whose epics deliver from three repositories, grouped by the plan: the fixture for a cross-repository program
# with groups. Row 2 names its repository by a forge link, row 3 by its title and links its hosted page by its key, row 4
# links its hosted page by its repository, row 5 names its repository after its title, and row 6 has no key yet.
CROSS_ROWS = (
    ("1", "[PH-1](PH-1-lists.md): Lists show skeleton rows", "a", "none", "Foundations"),
    ("2", "[PH-11](https://github.com/acme/billing/blob/main/docs/plans/invoices.md): Invoices on the cache", "b", "1",
     "Foundations"),
    ("3", f"[PH-12]({HOSTED}): Payroll export (payroll)", "c", "1", "Money"),
    ("4", f"[PH-13](../../../payroll/docs/plans/tax.md): Tax tables ([payroll]({HOSTED_TWO}))", "d", "3", "Money"),
    ("5", "[PH-14](../../../billing/docs/plans/refunds.md): Refunds (acme/billing)", "e", "2 and 4", "Money"),
    ("6", "Reports (analytics)", "f", "5", ""),
)
CROSS = "# Admin platform: one release across three repositories\n\n## Epics\n\n" \
    "| # | Epic | Scope | Depends on | Group |\n| --- | --- | --- | --- | --- |\n" + \
    "".join(f"| {' | '.join(row)} |\n" for row in CROSS_ROWS)
# The same program with no Group column: the fixture for one without groups.
CROSS_FLAT = "# Admin platform: one release across three repositories\n\n## Epics\n\n" \
    "| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n" + \
    "".join(f"| {' | '.join(row[:4])} |\n" for row in CROSS_ROWS)


def table(*rows: str, header: str = "| # | Epic | Scope | Depends on |") -> str:
    return "# A program\n\n## Epics\n\n" + header + "\n| --- | --- | --- | --- |\n" + "\n".join(rows) + "\n"


class Repository:
    """The files of one working tree and where each key's delivery is, as `find` and `read` see them."""

    def __init__(self, files: dict[str, str] | None = None, found: dict[str, dict] | None = None):
        self.files = dict(files or {})
        self.found = dict(found or {})
        self.asked: list[tuple[str, str | None]] = []
        # What each record or archive holds, by key; a key not here reads as a delivery under way, heard from now.
        self.records: dict[str, dict] = {}
        self.releases: dict[str, dict] = {}
        # The hosted copy of each member from another repository whose hosted page reads, by key.
        self.copies: dict[str, dict] = {}
        # The member cards on the other repositories' remotes, and each card asked for, as (key, link).
        self.cards: list[dict] = []
        self.carded: list[tuple[str, str | None]] = []
        # The card the hub last read for each key, kept beside it.
        self.kept_cards: dict[str, dict] = {}
        # Each member's follow-up, as its follow-up record says, by key.
        self.follow_ups: dict[str, dict] = {}

    def facts(self, key: str, found: dict) -> dict:
        return self.records.get(key) or facts(live=found["source"] == "record", stops=[0, 1])

    def read(self, path: str) -> str | None:
        return self.files.get(path)

    def find(self, key: str, plan: str | None) -> dict:
        self.asked.append((key, plan))
        return self.found.get(key, {"source": "plan" if plan else "none"})

    def hosted(self, key: str, page: str) -> dict | None:
        self.asked.append((key, page))
        return self.copies.get(key)

    def card(self, key: str, link: str | None, repository: str) -> dict | None:
        self.carded.append((key, link))
        found = program.card_for(self.cards, key, link)
        return {"source": "card", "phase": found["phase"], "page": found["page"]} if found else None

    def build(self, text: str = ADMIN, plan: str = PLAN, others: dict[str, str] | None = None,
              repository: str | None = None, previous: dict | None = None, updated: str = AT,
              remote: str | None = None, claims: list[dict] | None = None,
              problems: list[dict] | None = None) -> dict:
        return program.build(plan, text, others=others or {}, updated=updated, find=self.find, read=self.read,
                             facts=self.facts, releases=self.releases, now=NOW, default="main",
                             check=lambda cut, branch: True, hosted=self.hosted, card=self.card,
                             kept_card=self.kept_cards.get, repository=repository, remote=remote, previous=previous,
                             claims=claims or [], problems=problems or [], follow_up=self.follow_ups.get)


def by_row(doc: dict) -> dict[int, dict]:
    return {line["row"]: line for line in doc["lines"]}


# The shared membership case (op-026): a program of two members, each delivering from a running record that claims the
# program, and the changes each case makes to it. The operator-experience program asserts its own reading against it.
MEMBERS = table("| 1 | [PH-1](PH-1-lists.md): One | a | none |", "| 2 | [PH-2](PH-2-rest.md): Two | b | 1 |")
MEMBER_RECORDS = {"PH-1": "/w/deliveries/PH-1/.orchestration/state", "PH-2": "/w/deliveries/PH-2/.orchestration/state"}
MEMBER_HEARD = {"PH-1": "2026-12-03T11:50:00Z", "PH-2": "2026-12-03T11:40:00Z"}
OTHER_PROGRAM = "docs/plans/other/plan.md"
MEMBERSHIP_CASES = ("linked", "unlinked", "removed", "stale", "archive", "card", "keyless", "foreign", "gone",
                    "unfetched")


def membership(case: str = "linked", previous: dict | None = None) -> dict:
    """The hub's document for the shared membership case `case`, one of MEMBERSHIP_CASES: `linked` as the program
    stands; `unlinked`, row 2 naming PH-2 but linking its tracker page; `removed`, row 2 gone; `stale`, PH-2's record
    last heard two hours ago; `archive` and `card`, a further member claiming the program from an archive or a card with
    no row naming it; `keyless`, a claim with no key whose plan row 1 links; `foreign`, PH-2's record claiming another
    program; `gone`, PH-2's record claiming a program plan that is no longer there; `unfetched`, a member repository whose cards couldn't be fetched."""
    if case not in MEMBERSHIP_CASES:
        raise ValueError(f"no membership case {case}")
    text = MEMBERS
    if case == "unlinked":
        text = text.replace("[PH-2](PH-2-rest.md)", "[PH-2](https://tracker.example/browse/PH-2)")
    elif case == "removed":
        text = text.replace("| 2 | [PH-2](PH-2-rest.md): Two | b | 1 |\n", "")
    repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                      {key: {"source": "record", "path": path} for key, path in MEMBER_RECORDS.items()})
    repo.records = {key: facts(live=True, listAt=heard, lastEntry=heard) for key, heard in MEMBER_HEARD.items()}
    claims = [{"key": key, "plan": f"{FOLDER}/{name}", "slug": key.lower(), "source": "record",
               "path": MEMBER_RECORDS[key]} for key, name in (("PH-1", "PH-1-lists.md"), ("PH-2", "PH-2-rest.md"))]
    problems = []
    if case == "stale":
        repo.records["PH-2"] = facts(live=True, listAt="2026-12-03T10:00:00Z", lastEntry="2026-12-03T10:00:00Z")
    elif case == "archive":
        repo.records["PH-3"] = facts(closed=True, stops=[2, 2])
        claims.append({"key": "PH-3", "plan": f"{FOLDER}/PH-3-old.md", "slug": "ph-3", "source": "archive",
                       "path": "/a/PH-3/latest/state"})
    elif case == "card":
        repo.records["PH-4"] = facts(stops=[1, 2])
        claims.append({"key": "PH-4", "plan": f"{FOLDER}/PH-4-new.md", "slug": "ph-4", "source": "card",
                       "phase": "running", "page": HOSTED, "path": "/hub/members/PH-4"})
    elif case == "keyless":
        claims.append({"key": None, "plan": f"{FOLDER}/PH-1-lists.md", "slug": "ph-1-lists", "source": "preview",
                       "path": "/w/plan-preview/ph-1-lists"})
    elif case == "foreign":
        claims[1] = {**claims[1], "foreign": True, "row": 2, "program": OTHER_PROGRAM}
    elif case == "gone":
        claims[1] = {**claims[1], "foreign": True, "gone": True, "row": 2, "program": OTHER_PROGRAM}
    elif case == "unfetched":
        problems.append({"plan": PLAN, "cause": "acme/billing's cards couldn't be fetched"})
    return repo.build(text, remote="origin", claims=claims, problems=problems, previous=previous)


class EpicsTableTests(unittest.TestCase):
    def test_the_admin_shaped_table_reads_each_row(self) -> None:
        rows = program.program_rows(PLAN, ADMIN)
        self.assertEqual(rows, [
            {"row": 1, "key": "PH-1", "title": "Lists show skeleton rows", "link": "PH-1-lists.md",
             "plan": f"{FOLDER}/PH-1-lists.md", "repository": None, "hosted": None, "planLink": True,
             "scope": "The list contract; Lookups un-gated", "dependsOn": [], "cutFrom": None, "group": None},
            {"row": 2, "key": "PH-2", "title": "Remaining lists onto the cache", "link": "PH-2-rest.md",
             "plan": f"{FOLDER}/PH-2-rest.md", "repository": None, "hosted": None, "planLink": True,
             "scope": "State loads and holidays",
             "dependsOn": [1], "cutFrom": None, "group": None},
            {"row": 3, "key": "PH-3", "title": "Infinite lists", "link": "PH-3-infinite.md",
             "plan": f"{FOLDER}/PH-3-infinite.md", "repository": None, "hosted": None, "planLink": True,
             "scope": "The `infiniteQuery$` adapter", "dependsOn": [1], "cutFrom": None, "group": None},
            {"row": 4, "key": None, "title": "Detail and form reads", "link": None, "plan": None, "repository": None,
             "hosted": None, "planLink": False, "scope": "Single-record pages", "dependsOn": [1, 3], "cutFrom": None, "group": None}])
        self.assertTrue(program.is_program(ADMIN))
        self.assertEqual(program.program_name(PLAN, ADMIN), "Data layer: one way to load server data")

    def test_cut_from_names_a_branch_and_an_empty_one_is_the_default_branch(self) -> None:
        rows = program.program_rows(PLAN, STACKED)
        self.assertEqual([row["cutFrom"] for row in rows], [None, "ship/PH-1-main", "integration-PH-2"])

    def test_code_span_pipes_and_separated_dependencies_and_the_section_end(self) -> None:
        text = table("| 1 | [PH-1](PH-1-lists.md): One | `a | b` stays one cell | none |",
                     "| 2 | Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | 1 and 2 |")
        rows = program.program_rows(PLAN, text)
        self.assertEqual(rows[0]["scope"], "`a | b` stays one cell")
        self.assertEqual(rows[2]["dependsOn"], [1, 2])
        # A table under a later level-2 heading is not the Epics table.
        later = "# P\n\n## Epics\n\nNot yet.\n\n## Stories\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n" \
                "| 1 | [PH-1](PH-1-lists.md): One | s | none |\n"
        self.assertEqual(program.epics_rows(later), [])
        self.assertFalse(program.is_program(later))
        # A deeper heading inside the section doesn't end it.
        deeper = "# P\n\n## Epics\n\n### The table\n\n| # | Epic | Scope | Depends on |\n| --- | --- | --- | --- |\n" \
                 "| 1 | [PH-1](PH-1-lists.md): One | s | none |\n"
        self.assertEqual(len(program.epics_rows(deeper)), 1)

    def test_the_program_is_named_by_its_front_matter_title_then_its_heading(self) -> None:
        self.assertEqual(program.program_name(PLAN, "---\ntitle: The titled one\n---\n\n# A heading\n"),
                         "The titled one")
        self.assertEqual(program.program_name(PLAN, "# Data layer - Plan\n"), "Data layer")
        self.assertEqual(program.program_name(PLAN, "No heading at all\n"), "data-layer")

    def test_a_plan_without_an_epics_table_is_no_program(self) -> None:
        for text in ("# A plan\n\n## Goal\n\nThings.\n", "# A plan\n\n## Epics\n\nNo table yet.\n"):
            self.assertFalse(program.is_program(text))
            with self.assertRaisesRegex(program.ProgramError, "no Epics table"):
                Repository().build(text)

    def test_a_table_it_cannot_read_is_refused_by_row_and_column(self) -> None:
        cases = {
            table("| 1 | PH-1 |", header="| # | Epic | Scope |"): "no Depends on column",
            table("| one | [PH-1](PH-1-lists.md): A | s | none |"): "row 1: # must be a positive whole number",
            table("| 1 | [PH-1](PH-1-lists.md): A | s | none |", "| 1 | B | s | none |"): "row 1 appears twice",
            table(f"| 1 | [PH-1](PH-1-lists.md): A | s | {SECRET} |"): "row 1: Depends on must be row numbers",
            table("| 1 | [PH-1](PH-1-lists.md): A | s | 7 |"): "row 1: Depends on names row 7",
        }
        for text, said in cases.items():
            with self.subTest(said=said), self.assertRaises(program.ProgramError) as caught:
                program.program_rows(PLAN, text)
            self.assertIn(said, str(caught.exception))
            self.assertNotIn(SECRET, str(caught.exception))


class MembershipTests(unittest.TestCase):
    def counts(self, doc: dict) -> dict:
        held = doc["program"]["membership"]
        return {name: held[name] for name in ("complete", "listed", "unlisted", "unfound", "stale")}

    def test_a_member_slug_is_its_review_slug_the_desk_can_pin_else_one_from_its_plan_path(self) -> None:
        fallback = "plan-1e4bdcc5acb15b30931c"  # the first 20 hex digits of sha256 of the JSON '"docs/hub/fx-1.md"'
        for review, slug in ((None, fallback), ("hub-one", "hub-one"), ("a" + "-" * 62, "a" + "-" * 62),
                             ("a" * 64, fallback), ("1-fix", fallback), ("Hub", fallback), ("", fallback),
                             ("hub one", fallback), ("hub-one\n", fallback)):
            with self.subTest(review=review):
                self.assertEqual(program.member_slug("docs/hub/fx-1.md", review), slug)
        # The released model_policy's digest of the path: JSON, quotes and ASCII escapes hashed with it.
        for plan, slug in (("docs/hub/fx-1.md", fallback), ("docs/plan.md", "plan-9a9695a3df4d8a19984d"),
                           ("docs/cr\u00e9dit.md", "plan-90c4e01912d1c2e1e049")):
            with self.subTest(plan=plan):
                self.assertEqual(program.member_slug(plan), slug)
        self.assertEqual(program.digest("docs/hub/fx-1.md")[:20], fallback[len("plan-"):])
        self.assertEqual(len(program.digest("")), 64)

    def test_both_rows_linked_and_claimed_make_a_complete_membership(self) -> None:
        doc = membership("linked")
        program.validate(copy.deepcopy(doc))
        self.assertEqual([(line["row"], line["key"], line["found"]["source"]) for line in doc["lines"]],
                         [(1, "PH-1", "record"), (2, "PH-2", "record")])
        self.assertEqual(doc["program"]["membership"], {"complete": True, "listed": 2, "unlisted": 0, "unfound": 0,
                                                        "stale": 0, "problems": [], "oldest": MEMBER_HEARD["PH-2"]})
        self.assertNotIn("listed", doc["lines"][0])

    def test_a_row_naming_its_key_but_linking_no_plan_is_proposed_and_unfound_naming_its_claim(self) -> None:
        doc = membership("unlinked")
        program.validate(copy.deepcopy(doc))
        self.assertEqual(len(doc["lines"]), 2)
        line = by_row(doc)[2]
        self.assertEqual((line["key"], line["plan"], line["member"], line["found"], line["state"], line["marks"]),
                         ("PH-2", None, True, {"source": "none"}, "Proposed", [{"kind": "unfound", "why": (
                             "row 2 names PH-2 but links no plan; PH-2's record claims it for this program")}]))
        self.assertIn("row 2 names PH-2 but links no plan", doc["warnings"])
        self.assertEqual(self.counts(doc), {"complete": False, "listed": 2, "unlisted": 0, "unfound": 1, "stale": 0})
        # The same once a hub has drawn the row from its record: the link's loss is drawn, never the last build's line.
        again = membership("unlinked", previous=membership("linked"))
        program.validate(copy.deepcopy(again))
        self.assertEqual((by_row(again)[2], self.counts(again)), (line, self.counts(doc)))

    def test_a_claim_no_row_names_is_an_unlisted_line_read_from_its_record(self) -> None:
        doc = membership("removed")
        program.validate(copy.deepcopy(doc))
        self.assertEqual(len(doc["lines"]), 2)
        line = by_row(doc)[2]
        self.assertEqual((line["key"], line["plan"], line["listed"], line["found"], line["state"], line["stops"]),
                         ("PH-2", f"{FOLDER}/PH-2-rest.md", False,
                          {"source": "record", "path": MEMBER_RECORDS["PH-2"]}, "Idle", [1, 3]))
        self.assertEqual(line["marks"], [{"kind": "unlisted", "why": (
            f"PH-2's record claims {PLAN} but no Epics row names PH-2")}])
        self.assertEqual(self.counts(doc), {"complete": False, "listed": 1, "unlisted": 1, "unfound": 0, "stale": 0})

    def test_a_running_line_read_from_evidence_over_an_hour_old_is_stale(self) -> None:
        doc = membership("stale")
        self.assertEqual(len(doc["lines"]), 2)
        self.assertEqual(by_row(doc)[2]["marks"], [{"kind": "stale", "since": "2026-12-03T10:00:00Z"}])
        self.assertEqual(self.counts(doc), {"complete": False, "listed": 2, "unlisted": 0, "unfound": 0, "stale": 1})
        self.assertEqual(doc["program"]["membership"]["oldest"], "2026-12-03T10:00:00Z")

    def test_an_archive_or_a_card_claiming_the_program_with_no_row_is_one_more_unlisted_line(self) -> None:
        for case, key, found, state in (
                ("archive", "PH-3", {"source": "archive", "path": "/a/PH-3/latest/state"}, "Closed"),
                ("card", "PH-4", {"source": "card", "phase": "running", "page": HOSTED, "path": "/hub/members/PH-4"},
                 "Idle")):
            with self.subTest(case=case):
                doc = membership(case)
                program.validate(copy.deepcopy(doc))
                self.assertEqual(len(doc["lines"]), 3)
                line = by_row(doc)[3]
                self.assertEqual((line["key"], line["listed"], line["found"], line["state"],
                                  [mark["kind"] for mark in line["marks"]]), (key, False, found, state, ["unlisted"]))
                self.assertEqual(self.counts(doc)["unlisted"], 1)
                self.assertFalse(doc["program"]["membership"]["complete"])

    def test_a_keyless_claim_whose_plan_a_row_links_is_that_row_s(self) -> None:
        doc = membership("keyless")
        self.assertEqual(len(doc["lines"]), 2)
        self.assertEqual(self.counts(doc), {"complete": True, "listed": 2, "unlisted": 0, "unfound": 0, "stale": 0})

    def test_the_program_plan_s_own_planning_card_is_no_member_and_another_plan_s_still_is(self) -> None:
        # The delivery-cost program's shape: six rows, two with no key, and the card its own plan's preview published.
        text = table(*(f"| {n} | [PH-{n}](PH-{n}.md): Epic {n} | s | none |" if n not in (2, 6) else
                       f"| {n} | Epic {n} | s | none |" for n in range(1, 7)))
        keys = ("PH-1", "PH-3", "PH-4", "PH-5")
        repo = Repository({PLAN: text, **{f"{FOLDER}/{key}.md": "# Epic\n" for key in keys}},
                          {key: {"source": "record", "path": f"/r/{key}/state"} for key in keys})
        own = {"key": None, "plan": PLAN, "slug": "data-layer", "source": "card", "phase": "planning", "page": HOSTED,
               "path": "/hub/members/data-layer"}
        other = {**own, "plan": f"{FOLDER}/later.md", "slug": "later", "path": "/hub/members/later"}
        plain = repo.build(text)
        self.assertEqual(self.counts(plain), {"complete": True, "listed": 4, "unlisted": 0, "unfound": 0, "stale": 0})
        # With its own card the program reads as it does without: its lines, its counts, its warnings, its membership.
        self.assertEqual(repo.build(text, claims=[own]), plain)
        # A plan or a delivery no row names is drawn and marked, its number unmoved by the program's own card.
        keyed = {"key": "PH-8", "plan": PLAN, "slug": "data-layer", "source": "record", "path": "/r/PH-8/state"}
        for claim, title, named in (
                (other, "later.md", f"the card of {FOLDER}/later.md claims {PLAN} but no Epics row names or links "
                                    f"{FOLDER}/later.md"),
                (keyed, "PH-8", f"PH-8's record claims {PLAN} but no Epics row names PH-8"),
                # Neither its card nor its file name is what leaves the program's own out: no key and its whole path are.
                ({**own, "key": "PH-8"}, "PH-8", f"PH-8's card claims {PLAN} but no Epics row names PH-8"),
                ({**own, "plan": f"{FOLDER}/part/plan.md"}, "plan.md",
                 f"the card of {FOLDER}/part/plan.md claims {PLAN} but no Epics row names or links "
                 f"{FOLDER}/part/plan.md")):
            with self.subTest(why=named):
                doc = repo.build(text, claims=[own, claim])
                self.assertEqual([(line["row"], line["title"], line["member"], line["marks"])
                                  for line in doc["lines"][6:]],
                                 [(7, title, True, [{"kind": "unlisted", "why": named}])])
                self.assertEqual(self.counts(doc),
                                 {"complete": False, "listed": 4, "unlisted": 1, "unfound": 0, "stale": 0})

    def test_a_claim_for_another_program_leaves_its_row_as_it_reads_and_is_a_problem_naming_both(self) -> None:
        doc, plain = membership("foreign"), membership("linked")
        program.validate(copy.deepcopy(doc))
        said = f"row 2 names PH-2, but PH-2's record claims it for {OTHER_PROGRAM}, not {PLAN}"
        self.assertEqual(doc["lines"], plain["lines"])
        self.assertEqual(doc["warnings"], [said])
        self.assertEqual(doc["program"]["membership"], {
            **plain["program"]["membership"], "complete": False,
            "problems": [{"key": "PH-2", "plan": f"{FOLDER}/PH-2-rest.md", "cause": said}]})

    def test_a_claim_on_a_program_plan_that_is_gone_is_a_problem_naming_that_plan(self) -> None:
        doc = membership("gone")
        program.validate(copy.deepcopy(doc))
        said = f"row 2 names PH-2, but PH-2's record claims {OTHER_PROGRAM}, a program plan that is no longer there"
        self.assertEqual((doc["warnings"], doc["program"]["membership"]["complete"],
                          doc["program"]["membership"]["problems"]),
                         ([said], False, [{"key": "PH-2", "plan": f"{FOLDER}/PH-2-rest.md", "cause": said}]))

    def test_a_read_that_failed_leaves_the_membership_incomplete_with_its_problem(self) -> None:
        doc = membership("unfetched")
        program.validate(copy.deepcopy(doc))
        self.assertEqual([line["marks"] for line in doc["lines"]], [[], []])
        self.assertEqual((doc["program"]["membership"]["complete"], doc["program"]["membership"]["problems"]),
                         (False, [{"plan": PLAN, "cause": "acme/billing's cards couldn't be fetched"}]))

    def test_a_document_read_again_keeps_its_unlisted_marks_and_counts_its_membership_again(self) -> None:
        stale = membership("stale")
        lines = copy.deepcopy(stale["lines"])
        lines[1]["marks"] = []  # PH-2's record heard from again
        program_again = program.recounted(stale["program"], lines)
        self.assertEqual(program_again["membership"], {**stale["program"]["membership"], "stale": 0, "complete": True})
        program.validate({**stale, "program": program_again, "lines": lines})
        removed = by_row(membership("removed"))[2]
        self.assertEqual(program.keep_unlisted(removed, [{"kind": "stale", "since": AT}]),
                         [{"kind": "stale", "since": AT}, *removed["marks"]])
        self.assertEqual(program.keep_unlisted(by_row(membership("linked"))[2], []), [])
        self.assertEqual(program.recounted({"name": "no membership"}, lines), {"name": "no membership"})

    def test_the_hub_read_again_and_its_hosted_cut_keep_a_line_no_row_names_unlisted(self) -> None:
        """The live page's reading of the hub's document, each record read again, and the hosted cut of it."""
        from jsonschema import Draft202012Validator
        from tests.delivery_views_fixtures import render
        import public_projection
        doc = membership("removed")
        with unittest.mock.patch.object(render, "program_facts", lambda found, now: facts(live=True)):
            again = render.refreshed_program(copy.deepcopy(doc), NOW)
        self.assertEqual(by_row(again)[2]["marks"][-1], by_row(doc)[2]["marks"][-1])
        self.assertEqual(by_row(again)[2]["marks"][-1]["kind"], "unlisted")
        self.assertEqual((again["program"]["membership"]["unlisted"], again["program"]["membership"]["listed"]), (1, 1))
        cut = public_projection.project_program(doc, render.program_lines(doc, {}), {}, source_fingerprint="a" * 64)
        self.assertEqual([line.get("listed") for line in cut["lines"]], [None, False])
        self.assertEqual(cut["program"]["membership"], doc["program"]["membership"])
        Draft202012Validator(public_projection.PROGRAM_SCHEMA).validate(cut)

    def test_a_line_no_row_names_is_read_from_its_claim_and_never_takes_the_line_a_last_build_drew(self) -> None:
        """Row 2 is gone, and PH-2's record, which claims the program, can't be read now: its line is read from the
        claim, plan-side and stale, not the line the last build drew for PH-2 under row 2."""
        before, read = membership("linked"), Repository.facts
        with unittest.mock.patch.object(Repository, "facts",
                                        lambda self, key, found: None if key == "PH-2" else read(self, key, found)):
            doc = membership("removed", previous=before)
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[2]
        self.assertEqual((line["listed"], line["found"], line["state"], [mark["kind"] for mark in line["marks"]]),
                         (False, {"source": "plan"}, "Planning", ["stale", "unlisted"]))

    def test_every_membership_case_builds_a_document_the_contract_accepts(self) -> None:
        for case in MEMBERSHIP_CASES:
            with self.subTest(case=case):
                program.validate(copy.deepcopy(membership(case)))
        with self.assertRaisesRegex(ValueError, "no membership case"):
            membership(SECRET)

    def test_a_plan_in_the_folder_the_table_does_not_name_is_no_member(self) -> None:
        repo = Repository({f"{FOLDER}/PH-9-stray.md": "# A stray plan\n", f"{FOLDER}/PH-1-lists.md": "# One\n"})
        doc = repo.build()
        self.assertNotIn("PH-9", [line["key"] for line in doc["lines"]])
        self.assertNotIn("PH-9", [key for key, _ in repo.asked])
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-9-stray.md", "PH-9", {PLAN: ADMIN}))
        self.assertEqual(program.program_of(f"{FOLDER}/PH-1-lists.md", "PH-1", {PLAN: ADMIN}), PLAN)

    def test_a_key_whose_plan_sits_outside_the_folder_and_that_names_no_repository_is_no_member_and_a_link_to_no_plan_is_unfound(self) -> None:
        text = table("| 1 | [PH-1](PH-1-lists.md): In | s | none |",
                     "| 2 | [PH-5](../elsewhere/PH-5.md): Outside | s | none |",
                     "| 3 | [PH-6](sub/PH-6.md): Below | s | none |",
                     "| 4 | [PH-7](https://example.com/PH-7.md): A link | s | none |")
        repo = Repository({"docs/plans/elsewhere/PH-5.md": "# Five\n", f"{FOLDER}/sub/PH-6.md": "# Six\n"})
        doc = repo.build(text)
        # A link that is no plan's makes a member not seen yet, asked for nowhere.
        self.assertEqual([line["key"] for line in doc["lines"]], ["PH-1", "PH-7"])
        self.assertEqual([key for key, _ in repo.asked], ["PH-1"])
        self.assertEqual(doc["warnings"], [
            f"row 2 names PH-5 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`",
            f"row 3 names PH-6 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`",
            "row 4 names PH-7 but links no plan"])
        self.assertIsNone(program.program_of("docs/plans/elsewhere/PH-5.md", "PH-5", {PLAN: text}))

    def test_a_row_depending_on_a_row_outside_the_folder_still_builds(self) -> None:
        text = table("| 1 | [PH-5](../elsewhere/PH-5.md): Outside | s | none |",
                     "| 2 | [PH-1](PH-1-lists.md): In | s | 1 |",
                     "| 3 | [PH-2](PH-2-rest.md): Also in | s | 1, 2 |",
                     "| 4 | Not yet named | s | 1, 3 |")
        doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(text)
        lines = by_row(doc)
        self.assertEqual((sorted(lines), lines[2]["dependsOn"], lines[3]["dependsOn"], lines[4]["dependsOn"]),
                         ([2, 3, 4], [], [2], [3]))
        self.assertEqual(doc["warnings"], [
            f"row 1 names PH-5 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`",
            "row 2 depends on row 1, which is no member, so its Depends on leaves it out",
            "row 3 depends on row 1, which is no member, so its Depends on leaves it out",
            "row 4 depends on row 1, which is no member, so its Depends on leaves it out"])

    def test_a_review_record_it_cannot_trust_is_not_aligned_and_an_unknown_source_is_refused(self) -> None:
        other = json.dumps({"schemaVersion": "plan-review-evidence/2", "outcome": "unanimous-alignment"})
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-1-lists.review.json": "{not json",
                           f"{FOLDER}/PH-2-rest.md": "# Two\n", f"{FOLDER}/PH-2-rest.review.json": other})
        doc = repo.build()
        lines = by_row(doc)
        self.assertEqual((lines[1]["state"], lines[1]["reviewAligned"]), ("Planning", False))
        self.assertEqual((lines[2]["state"], lines[2]["reviewAligned"]), ("Planning", False))
        self.assertEqual(doc["warnings"], [
            f"row 1: {FOLDER}/PH-1-lists.review.json isn't JSON, so its review counts as not aligned"])
        repo.found["PH-1"] = {"source": SECRET}
        with self.assertRaises(program.ProgramError) as caught:
            repo.build()
        self.assertEqual(str(caught.exception), "row 1: find returned an unknown source")

    def test_a_title_only_row_is_proposed_and_an_aligned_plan_with_nothing_delivered_is_ready(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-1-lists.review.json": ALIGNED,
                           f"{FOLDER}/PH-2-rest.md": "# Two\n", f"{FOLDER}/PH-2-rest.review.json": OPEN,
                           f"{FOLDER}/PH-3-infinite.review.json": ALIGNED})
        lines = by_row(repo.build())
        self.assertEqual(lines[4], {"row": 4, "key": None, "title": "Detail and form reads", "plan": None,
                                    "scope": "Single-record pages", "dependsOn": [1, 3], "cutFrom": None,
                                    "repository": None, "hosted": None, "group": None,
                                    "member": False, "found": {"source": "none"}, "state": "Proposed", "marks": [],
                                    "stops": None, "release": None, "waitingOn": None, "from": 3,
                                    "dashed": True})
        self.assertEqual((lines[1]["state"], lines[1]["found"], lines[1]["reviewAligned"]),
                         ("Ready", {"source": "plan"}, True))
        # A review record that ended without alignment leaves it Planning.
        self.assertEqual((lines[2]["state"], lines[2]["reviewAligned"]), ("Planning", False))
        # The plan file is absent from the tree: Proposed, whatever review record is left beside where it would be,
        # and not seen yet. Its plan path is still asked for, so a preview is found by it.
        self.assertEqual((lines[3]["state"], lines[3]["found"], lines[3]["planFile"], lines[3]["reviewAligned"]),
                         ("Proposed", {"source": "none"}, False, False))
        self.assertEqual(lines[3]["marks"], [{"kind": "unfound", "why": (
            f"not seen yet: no record, archive or preview here, no card on the remote, and no plan at "
            f"{FOLDER}/PH-3-infinite.md")}])
        self.assertIn(("PH-3", f"{FOLDER}/PH-3-infinite.md"), repo.asked)
        # A finder that says "plan" for a plan the tree doesn't hold is read as finding nothing.
        repo.found["PH-3"] = {"source": "plan"}
        self.assertEqual(by_row(repo.build())[3]["found"], {"source": "none"})

    def test_a_plan_absent_from_the_tree_reads_planning_by_its_preview_or_its_planning_card(self) -> None:
        """A plan written in a lead's worktree, not yet here: its preview, found by its plan path, or its planning card
        says it is being planned. A running card is the member's delivery, read as its facts say."""
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-2": {"source": "preview", "path": "/w/plan-preview/data-layer-rest"},
                           "PH-3": {"source": "card", "phase": "planning", "page": HOSTED}})
        doc = repo.build(remote="origin")
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual({n: (lines[n]["state"], lines[n]["found"], lines[n]["planFile"], lines[n]["marks"])
                          for n in (2, 3)}, {
            2: ("Planning", {"source": "preview", "path": "/w/plan-preview/data-layer-rest"}, False, []),
            3: ("Planning", {"source": "card", "phase": "planning", "page": HOSTED}, False, [])})
        self.assertIn(("PH-2", f"{FOLDER}/PH-2-rest.md"), repo.asked)
        repo.found["PH-3"] = {"source": "card", "phase": "running", "page": HOSTED}
        repo.records["PH-3"] = facts(stops=[1, 2], building=True)
        line = by_row(repo.build())[3]
        self.assertEqual((line["state"], line["stops"]), ("Building", [1, 2]))
        repo.found["PH-3"] = {"source": "card", "phase": SECRET, "page": None}
        with self.assertRaises(program.ProgramError) as caught:
            repo.build()
        self.assertEqual(str(caught.exception), "row 3: find returned an unknown source")

    def test_a_keyed_member_found_nowhere_reads_proposed_and_unfound_with_what_was_looked_for(self) -> None:
        line = by_row(Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(remote="origin"))[2]
        self.assertEqual((line["state"], line["found"], line["marks"]), ("Proposed", {"source": "none"}, [{
            "kind": "unfound", "why": "not seen yet: no record, archive or preview here, no card on origin, and no "
                                      f"plan at {FOLDER}/PH-2-rest.md"}]))

    def test_a_record_or_archive_decides_the_state_and_a_preview_does_not(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-2-rest.review.json": ALIGNED, f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {"PH-1": {"source": "record", "path": "/r/PH-1/state"},
                           "PH-2": {"source": "preview", "path": "/w/plan-preview/two"},
                           "PH-3": {"source": "archive", "path": "/a/PH-3/latest/state"}})
        lines = by_row(repo.build())
        self.assertEqual(lines[1]["found"], {"source": "record", "path": "/r/PH-1/state"})
        self.assertEqual((lines[1]["state"], lines[1]["stops"]), ("Idle", [0, 1]))
        self.assertEqual((lines[2]["found"]["source"], lines[2]["state"]), ("preview", "Ready"))
        self.assertEqual(lines[3]["found"], {"source": "archive", "path": "/a/PH-3/latest/state"})
        self.assertEqual(lines[3]["state"], "Idle")  # an archived copy that never closed
        self.assertIsNone(lines[2]["stops"])
        # A record found for a key whose plan file is gone still decides it.
        repo.files.pop(f"{FOLDER}/PH-1-lists.md")
        self.assertEqual(by_row(repo.build())[1]["found"]["source"], "record")

    def test_a_member_s_release_reaches_its_line(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                          {"PH-1": {"source": "archive", "path": "/a/PH-1/latest/state"},
                           "PH-2": {"source": "archive", "path": "/a/PH-2/latest/state"}})
        closed = facts(closed=True, stops=[3, 3])
        repo.records = {"PH-1": closed, "PH-2": dict(closed)}
        repo.releases = {"PH-1": {"state": "In QA", "branch": "dev-alt-8", "waiting": True},
                         "PH-2": {"state": "On main", "branch": None, "waiting": False}}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual((lines[1]["state"], lines[1]["release"], lines[1]["marks"], lines[1]["waitingOn"]),
                         ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": True}, [], None))
        self.assertEqual(doc["program"]["attention"]["needs"], [
            {"rows": [1], "text": "Merge its ship pull request", "kind": "shipPullRequest", "since": None,
             "waitingOn": "operator"}])
        self.assertEqual(doc["program"]["closed"], [2, 4])
        self.assertEqual((lines[2]["state"], lines[2]["release"]),
                         ("On main", {"state": "On main", "branch": None, "waiting": False}))
        self.assertEqual((doc["program"]["state"], doc["program"]["headline"]), ("Releasing", "2 lines closed; 1 in QA."))
        # A member with no release from its ship pull requests: no release, whatever its state.
        self.assertIsNone(lines[3]["release"])

    def test_a_keyed_member_on_the_default_branch_reads_so_beside_lines_with_no_key(self) -> None:
        # The hub's round: the document it wrote, the forge snapshot taken from it, and the document built again. A
        # planning card whose plan no row links is a member with no key, and ADMIN's row 4 a line with none.
        from tests import test_delivery_views_snapshots as forge
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "journal.jsonl").write_text(json.dumps({"at": "2026-12-01T08:00:00Z", "id": 1}) + "\n")
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}, {"PH-1": {"source": "archive", "path": str(folder)}})
        repo.records = {"PH-1": facts(closed=True, stops=[3, 3])}
        claims = [{"key": None, "plan": f"{FOLDER}/PH-9-later.md", "slug": "later", "source": "card",
                   "phase": "planning", "page": None, "path": "/hub/members/later"}]
        doc = repo.build(claims=claims)
        self.assertEqual([(line["key"], line["member"], line["state"]) for line in doc["lines"]][-2:],
                         [(None, False, "Proposed"), (None, True, "Planning")])
        self.assertEqual(by_row(doc)[1]["state"], "Closed")
        (folder / "program.json").write_text(json.dumps(doc))
        transport = forge.Transport(
            (forge.GH_REPO, 200, {"default_branch": "main"}),
            (forge.GH_REPO + "/pulls?", 200, [forge.gh_pull(1, "ship/PH-1-main", "main",
                                                            created="2026-12-02T09:00:00Z")]))
        with unittest.mock.patch.dict("os.environ", {"AGENT_SKILLS_MACHINE_DIR": str(folder / "machine")}):
            code, out, err = forge.snapshot.run(
                ["--kind", "github", "--owner", "example-org", "--repo", "example-repo", "--program",
                 str(folder / "program.json"), "--subject-pattern", "PH-[0-9]+", "--token-env", "GITHUB_TOKEN"],
                environ={"GITHUB_TOKEN": forge.TOKEN}, transport=transport)
        self.assertEqual((code, err, transport.mismatches), (0, "", []))
        repo.releases = forge.snapshot.releases_of(json.loads(out), ["PH-1", "PH-2", "PH-3"])
        line = by_row(repo.build(claims=claims))[1]
        self.assertEqual((line["state"], line["release"]),
                         ("On main", {"state": "On main", "branch": None, "waiting": False}))

    def test_a_closed_member_with_only_an_open_ship_pull_request_is_closed_and_asks_the_operator_to_merge(self):
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "archive", "path": "/a/PH-1/latest/state"}})
        repo.records = {"PH-1": facts(closed=True, stops=[3, 3])}
        repo.releases = {"PH-1": {"state": None, "branch": None, "waiting": True}}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["marks"], line["waitingOn"], line["release"]),
                         ("Closed", [], None, {"state": None, "branch": None, "waiting": True}))
        self.assertEqual(doc["program"]["attention"], {"needs": [
            {"rows": [1], "text": "Merge its ship pull request", "kind": "shipPullRequest", "since": None,
             "waitingOn": "operator"}],
            "waiting": []})

    def test_a_delivery_named_by_two_program_plans_belongs_to_neither(self) -> None:
        second = f"{FOLDER}/plan-next.md"
        text = table("| 1 | [PH-3](PH-3-infinite.md): Three again | s | none |",
                     "| 2 | [PH-8](PH-8.md): Eight | s | none |")
        for mine, theirs, other in ((PLAN, ADMIN, text), (second, text, ADMIN)):
            with self.subTest(plan=mine), self.assertRaises(program.ProgramError) as caught:
                Repository().build(theirs, plan=mine, others={(second if mine == PLAN else PLAN): other})
            said = str(caught.exception)
            self.assertIn(PLAN, said)
            self.assertIn(second, said)
            self.assertIn("PH-3", said)
        plans = {PLAN: ADMIN, second: text}
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-3-infinite.md", "PH-3", plans))
        self.assertEqual(program.program_of(f"{FOLDER}/PH-1-lists.md", "PH-1", plans), PLAN)
        self.assertEqual(program.program_of(f"{FOLDER}/PH-8.md", "PH-8", plans), second)
        # Two plans naming the key with different plan files: both builds refuse, and so it has no program either.
        apart = table("| 1 | [PH-1](PH-1-other.md): One, elsewhere in the folder | s | none |")
        with self.assertRaisesRegex(program.ProgramError, "PH-1 is also a member of"):
            Repository().build(others={second: apart})
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-1-lists.md", "PH-1", {PLAN: ADMIN, second: apart}))
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-1-other.md", "PH-1", {PLAN: ADMIN, second: apart}))
        # The one plan naming the key links another plan file: the delivery at this one has no program.
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-1-other.md", "PH-1", {PLAN: ADMIN}))
        # A plan beside it that names the key with a plan elsewhere doesn't claim it.
        elsewhere = table("| 1 | [PH-3](../other/PH-3-infinite.md): Three | s | none |")
        self.assertEqual(Repository().build(others={second: elsewhere})["program"]["plan"], PLAN)

    def test_a_record_or_archive_that_cannot_be_read_and_was_never_built_is_plan_side_and_stale(self) -> None:
        """A member whose record or archive gives no facts, with no earlier build to keep, is drawn plan-side as its
        plan file says, with the `stale` mark: never a delivery under way, never Running."""
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |")
        repository = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                                {"PH-1": {"source": "record", "path": ".orchestration/state"},
                                 "PH-2": {"source": "archive", "path": "archives/PH-2/state"}})
        repository.facts = lambda key, found: None
        doc = repository.build(text)
        lines = by_row(doc)
        self.assertEqual({n: (line["state"], line["found"], line["marks"], line["stops"]) for n, line in lines.items()}, {
            1: ("Planning", {"source": "plan"}, [{"kind": "stale"}], None),
            2: ("Proposed", {"source": "none"}, [{"kind": "stale"}], None)})
        self.assertEqual(doc["program"]["state"], "Drafting")
        self.assertEqual(doc["program"]["note"], "Lines 1 and 2 are out of date: nothing new from them for over an hour.")

    def built_then_gone(self) -> tuple[Repository, dict]:
        """A program built while PH-1's archive held a closed delivery and PH-2's record one waiting on Finance."""
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {"PH-1": {"source": "archive", "path": "/a/PH-1/state"},
                           "PH-2": {"source": "record", "path": "/r/PH-2/state"}})
        repo.records = {"PH-1": facts(closed=True, stops=[3, 3]),
                        "PH-2": facts(live=True, stops=[1, 4], waits=[{"party": "Finance", "since": "2026-12-03T08:00:00Z"}])}
        repo.releases = {"PH-1": {"state": "In QA", "branch": "dev-alt-8", "waiting": False}}
        first = repo.build(text)
        self.assertEqual([(line["state"], line["marks"]) for line in first["lines"]],
                         [("In QA", []), ("Waiting", []), ("Planning", [])])
        return repo, first

    def test_a_member_whose_folder_was_removed_keeps_its_built_line(self) -> None:
        repo, first = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        # Both folders are gone: find falls to the plan, and the forge no longer reports PH-1's release.
        repo.found, repo.records, repo.releases = {}, {}, {}
        doc = repo.build(text, previous=first, updated="2026-12-03T13:00:00Z")
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        # The closed line stays final: its state, stops and release as built, with no marks.
        self.assertEqual((lines[1]["state"], lines[1]["found"], lines[1]["stops"], lines[1]["release"], lines[1]["marks"]),
                         ("In QA", {"source": "archive", "path": "/a/PH-1/state"}, [3, 3],
                          {"state": "In QA", "branch": "dev-alt-8", "waiting": False}, []))
        # The running line keeps its state, stops and party, stale since it was built.
        self.assertEqual((lines[2]["state"], lines[2]["stops"], lines[2]["waitingOn"], lines[2]["marks"]),
                         ("Waiting", [1, 4], ["Finance"], [{"kind": "stale", "since": AT}]))
        self.assertEqual(doc["program"]["attention"]["waiting"],
                         [{"party": "Finance", "rows": [2], "since": "2026-12-03T08:00:00Z"}])
        self.assertEqual(doc["program"]["closed"], [1, 3])
        # A line kept from a record or an archive is no card's, so no card warning is given for it.
        self.assertEqual([said for said in doc["warnings"] if "card can't be read" in said], [])
        # Built again from that, it is kept the same way.
        again = repo.build(text, previous=doc, updated="2026-12-03T14:00:00Z")
        self.assertEqual(by_row(again)[2]["marks"], [{"kind": "stale", "since": "2026-12-03T13:00:00Z"}])
        self.assertEqual(by_row(again)[1]["state"], "In QA")

    ONE = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |")

    def landed(self, *targets: str, source: str = "archive", release: dict | None = None) -> tuple[Repository, dict]:
        """PH-1 closed with its landings, as its record says, and PH-2 closed and on main by its ship pull request."""
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                          {"PH-1": {"source": source, "path": "/a/PH-1/state",
                                    **({"phase": "closed", "page": HOSTED} if source == "card" else {})},
                           "PH-2": {"source": "archive", "path": "/a/PH-2/state"}})
        repo.records = {"PH-1": facts(closed=True, stops=[3, 3], landed=list(targets)), "PH-2": facts(closed=True)}
        repo.releases = {"PH-1": release or {"state": None, "branch": None, "waiting": False},
                         "PH-2": {"state": "On main", "branch": None, "waiting": False}}
        doc = repo.build(self.ONE)
        program.validate(copy.deepcopy(doc))
        return repo, doc

    def test_a_closed_member_landed_on_the_default_branch_reads_on_main_and_completes_the_program(self) -> None:
        on_main = {"state": "On main", "branch": None, "waiting": False}
        for source in ("record", "archive", "card"):  # a card's is the copy of its hosted page
            with self.subTest(source=source):
                _, doc = self.landed("main", source=source)
                self.assertEqual((by_row(doc)[1]["state"], by_row(doc)[1]["release"]), ("On main", on_main))
                self.assertEqual(doc["program"]["state"], "Complete")
        # Landed anywhere else, or nowhere, it stays Closed, and one line short of main doesn't complete the program.
        for targets in ((), ("dev-alt-3",), ("integrate/x",)):
            with self.subTest(targets=targets):
                _, doc = self.landed(*targets)
                self.assertEqual((by_row(doc)[1]["state"], doc["program"]["state"]), ("Closed", "Releasing"))

    def test_a_member_with_ship_pull_requests_reads_as_they_say_whatever_its_record_landed_on(self) -> None:
        for release, state in (({"state": "In QA", "branch": "dev-alt-8", "waiting": False}, "In QA"),
                               ({"state": "In QA", "branch": "dev-alt-8", "waiting": True}, "In QA"),
                               ({"state": None, "branch": None, "waiting": True}, "Closed")):
            with self.subTest(release=release):
                _, doc = self.landed("main", release=release)
                self.assertEqual((by_row(doc)[1]["state"], by_row(doc)[1]["release"]), (state, release))

    def test_a_line_on_main_by_its_record_stays_there_once_its_folder_goes(self) -> None:
        repo, first = self.landed("main")
        repo.found.pop("PH-1")
        repo.records.pop("PH-1")
        doc = repo.build(self.ONE, previous=first)
        self.assertEqual((by_row(doc)[1]["state"], doc["program"]["state"]), ("On main", "Complete"))
        # An open ship pull request says it isn't done.
        repo.releases["PH-1"] = {"state": None, "branch": None, "waiting": True}
        self.assertEqual(by_row(repo.build(self.ONE, previous=doc))[1]["state"], "Closed")
        # One merged into a QA branch says where it is, and a line built In QA is Closed once the forge reports neither.
        repo.releases["PH-1"] = {"state": "In QA", "branch": "dev-alt-8", "waiting": False}
        in_qa = repo.build(self.ONE, previous=doc)
        self.assertEqual(by_row(in_qa)[1]["state"], "In QA")
        repo.releases["PH-1"] = {"state": None, "branch": None, "waiting": False}
        self.assertEqual(by_row(repo.build(self.ONE, previous=in_qa))[1]["state"], "Closed")

    def test_a_member_of_another_repository_is_not_on_main_by_a_landing_on_a_branch_named_alike(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}, {"PH-1": {"source": "record", "path": "/r/PH-1/state"}})
        repo.copies = {"PH-12": {"source": "hosted", "path": "/hub/members/PH-12"}}
        repo.records = {"PH-12": facts(closed=True, landed=["main"], readAt=AT)}
        self.assertEqual(by_row(repo.build(CROSS, repository="admin"))[3]["state"], "Closed")
        # Nor is one no row names, found by its card on another repository's remote, beside one of this repository's.
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"})
        repo.records = {key: facts(closed=True, landed=["main"], readAt=AT) for key in ("PH-30", "PH-31", "PH-32")}
        claims = [{"key": key, "plan": f"{FOLDER}/{key}.md", "slug": key.lower(), "source": "card", "phase": "closed",
                   "page": HOSTED, "path": f"/hub/members/{key}", "peer": peer}
                  for key, peer in (("PH-30", False), ("PH-31", True), ("PH-32", False))]
        self.assertEqual({line["key"]: line["state"] for line in repo.build(self.ONE, claims=claims)["lines"]
                          if line["key"] in repo.records}, {"PH-30": "On main", "PH-31": "Closed", "PH-32": "On main"})

    def test_a_kept_closed_line_takes_its_release_from_the_forge_now(self) -> None:
        """PH-1 closed into QA with its ship pull request open; its archive goes, and the pull request is merged into
        main: the kept line reads On main, and asks nothing."""
        repo, first = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        repo.releases = {"PH-1": {"state": "In QA", "branch": "dev-alt-8", "waiting": True}}
        open_pr = repo.build(text, previous=first)
        self.assertIn({"rows": [1], "text": "Merge its ship pull request", "kind": "shipPullRequest", "since": None,
                       "waitingOn": "operator"},
                      open_pr["program"]["attention"]["needs"])
        repo.found, repo.records = {}, {}
        repo.releases = {"PH-1": {"state": "On main", "branch": None, "waiting": False}}
        doc = repo.build(text, previous=open_pr)
        program.validate(copy.deepcopy(doc))
        one = by_row(doc)[1]
        self.assertEqual((one["state"], one["release"], one["marks"]),
                         ("On main", {"state": "On main", "branch": None, "waiting": False}, []))
        self.assertEqual([need["kind"] for need in doc["program"]["attention"]["needs"]], [])
        # With no release from the forge now, it keeps the one it was built with.
        repo.releases = {}
        self.assertEqual(by_row(repo.build(text, previous=doc))[1]["state"], "On main")
        # A line built Ended stays Ended when the forge's release now says neither On main nor In QA.
        ended = copy.deepcopy(first)
        ended["lines"][0].update(state="Ended", release=None)
        ended["program"]["closed"] = [1, 3]
        program.validate(copy.deepcopy(ended))
        repo.releases = {"PH-1": {"state": None, "branch": None, "waiting": True}}
        kept = by_row(repo.build(text, previous=ended))[1]
        self.assertEqual((kept["state"], kept["release"], kept["marks"]),
                         ("Ended", {"state": None, "branch": None, "waiting": True}, []))

    def test_a_kept_line_keeps_its_needs_from_the_last_build_and_never_a_ship_pull_request_s(self) -> None:
        repo, first = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        repo.records["PH-2"] = facts(live=True, stops=[1, 4], needs=[{"text": "Answer.", "kind": "question",
                                                                     "since": "2026-12-03T09:00:00Z"}])
        built = repo.build(text)
        self.assertEqual(by_row(built)[2]["state"], "Needs you")
        # A ship pull request need for the row, as no build writes it for a running line, is never kept.
        built["program"]["attention"]["needs"].append({"rows": [2], "text": "Merge its ship pull request",
                                                       "kind": "shipPullRequest", "since": None})
        repo.found, repo.records, repo.releases = {}, {}, {}
        doc = repo.build(text, previous=built)
        self.assertEqual(by_row(doc)[2]["state"], "Needs you")
        self.assertEqual(doc["program"]["attention"]["needs"],
                         [{"rows": [2], "text": "Answer.", "kind": "question", "since": "2026-12-03T09:00:00Z",
                           "waitingOn": "operator"}])
        # A lead's item past the operator's limit stays the lead's on the kept line.
        escalated = {"text": "The lead hasn't acted on this since 2026-12-03T08:00:00Z: PH-2 was stopped",
                     "kind": "stopped", "since": "2026-12-03T08:00:00Z", "waitingOn": "lead"}
        repo, _ = self.built_then_gone()
        repo.records["PH-2"] = facts(live=True, stops=[1, 4], needs=[escalated])
        built = repo.build(text)
        repo.found, repo.records, repo.releases = {}, {}, {}
        doc = repo.build(text, previous=built)
        self.assertEqual(doc["program"]["attention"]["needs"], [{"rows": [2], **escalated}])

    def test_a_kept_closed_line_keeps_its_release_waits_until_on_main_and_reads_its_follow_up_again(self) -> None:
        repo, _ = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        repo.records["PH-1"] = facts(closed=True, stops=[3, 3],
                                     releaseWaits=[{"party": "Finance", "since": "2026-12-03T03:00:00Z"}])
        repo.follow_ups = {"PH-1": {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"}}
        built = repo.build(text)
        self.assertEqual((by_row(built)[1]["waitingOn"], by_row(built)[1]["followUp"]["merged"]), (["Finance"], 1))
        # Its archive goes: the kept line still waits on Finance in QA, and reads its follow-up afresh.
        repo.found, repo.records = {}, {}
        repo.follow_ups = {"PH-1": {"key": "PH-9", "merged": 2, "total": 2, "state": "merged"}}
        doc = repo.build(text, previous=built)
        program.validate(copy.deepcopy(doc))
        one = by_row(doc)[1]
        self.assertEqual((one["state"], one["waitingOn"], one["followUp"]),
                         ("In QA", ["Finance"], {"key": "PH-9", "merged": 2, "total": 2, "state": "merged"}))
        self.assertEqual(doc["program"]["attention"]["waiting"][0]["party"], "Finance")
        # On main, it waits on nobody.
        repo.releases = {"PH-1": {"state": "On main", "branch": None, "waiting": False}}
        repo.follow_ups = {}
        doc = repo.build(text, previous=doc)
        one = by_row(doc)[1]
        self.assertEqual((one["state"], one["waitingOn"], "followUp" in one), ("On main", None, False))

    def test_a_kept_need_keeps_its_journal_entry(self) -> None:
        repo, _ = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        repo.records["PH-2"] = facts(live=True, stops=[1, 4], needs=[{"text": "Answer.", "kind": "question",
                                                                     "since": "2026-12-03T09:00:00Z", "entry": 12}])
        built = repo.build(text)
        repo.found, repo.records, repo.releases = {}, {}, {}
        doc = repo.build(text, previous=built)
        self.assertEqual(doc["program"]["attention"]["needs"],
                         [{"rows": [2], "text": "Answer.", "kind": "question", "since": "2026-12-03T09:00:00Z",
                           "waitingOn": "operator", "entry": 12}])

    def test_a_kept_line_an_earlier_release_built_as_running_reads_idle_and_stale(self) -> None:
        repo, first = self.built_then_gone()
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        older = copy.deepcopy(first)
        older["lines"][1].update(state="Running", flags=["Waiting"], waitingOn=None)
        older["lines"][1].pop("marks")
        older["program"].pop("attention")
        program.validate(copy.deepcopy(older))
        repo.found, repo.records, repo.releases = {}, {}, {}
        doc = repo.build(text, previous=older)
        program.validate(copy.deepcopy(doc))
        self.assertEqual((by_row(doc)[2]["state"], by_row(doc)[2]["marks"], by_row(doc)[2]["stops"]),
                         ("Idle", [{"kind": "stale", "since": AT}], [1, 4]))

    def test_a_record_that_can_no_longer_be_read_keeps_its_built_line(self) -> None:
        repo, first = self.built_then_gone()
        repo.facts = lambda key, found: None
        lines = by_row(repo.build(previous=first, text=table("| 1 | [PH-1](PH-1-lists.md): One | s | none |",
                                                              "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                                                              "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")))
        self.assertEqual([(lines[n]["state"], lines[n]["marks"]) for n in (1, 2)],
                         [("In QA", []), ("Waiting", [{"kind": "stale", "since": AT}])])

    def test_only_a_line_once_found_in_a_record_or_archive_is_kept(self) -> None:
        """PH-3 was plan-side, Planning; its plan's review now aligns, still with no record or archive: Ready, with no
        marks, as its plan says now."""
        repo, first = self.built_then_gone()
        repo.files[f"{FOLDER}/PH-3-infinite.review.json"] = ALIGNED
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |",
                     "| 3 | [PH-3](PH-3-infinite.md): Three | s | none |")
        three = by_row(repo.build(text, previous=first))[3]
        self.assertEqual((three["state"], three["found"], three["marks"]), ("Ready", {"source": "plan"}, []))
        # A member still found where it was is read afresh, never kept: PH-2 now builds.
        repo.records["PH-2"] = facts(live=True, stops=[2, 4], building=True)
        self.assertEqual(by_row(repo.build(text, previous=first))[2]["state"], "Building")

    def test_a_previous_document_that_is_no_document_keeps_nothing(self) -> None:
        repo, first = self.built_then_gone()
        repo.found, repo.records = {}, {}
        for previous in (None, {}, {"program": [], "lines": []}, {"program": {}, "lines": [5, {"key": "PH-1"}]}):
            with self.subTest(previous=previous):
                self.assertEqual(by_row(repo.build(table("| 1 | [PH-1](PH-1-lists.md): One | s | none |"),
                                                   previous=previous))[1]["state"], "Planning")

    def test_readiness_reads_ready_failing_stale_or_unchecked_from_the_record_and_the_remote_heads(self) -> None:
        record = {"spec": "program-ready/1", "base": "integration-X", "default": "main", "baseHead": "b1",
                  "defaultHead": "d1", "behind": 2, "conflicts": [], "resolved": ["docs/plans/x.md"],
                  "builds": [{"id": "web", "exit": 0, "seconds": 1.0}], "suite": {"exit": 0, "seconds": 2.0},
                  "at": "2026-12-23T10:00:00Z"}
        heads = {"integration-X": "b1", "main": "d1"}
        sheet = program.program_state
        ready = sheet.readiness(record, heads.get)
        self.assertEqual(ready, {"state": "ready", "base": "integration-X", "default": "main", "behind": 2,
                                 "at": "2026-12-23T10:00:00Z", "items": [], "resolved": ["docs/plans/x.md"]})
        failing = {**record, "builds": [{"id": "web", "exit": 1, "tail": ["x", "error: no"]}],
                   "suite": {"exit": 2, "tail": ["2 failed"]}}
        self.assertEqual(sheet.readiness(failing, heads.get)["items"],
                         [{"kind": "build", "name": "web", "why": "error: no"},
                          {"kind": "suite", "name": "fullHealth", "why": "2 failed"}])
        for moved in ({**heads, "main": "d2"}, {**heads, "integration-X": "b2"}, {"main": "d1"}):
            self.assertEqual(sheet.readiness(failing, moved.get)["state"], "stale")
        for record_read in (None, [], {"spec": "other"}, {**record, "baseHead": None}):
            self.assertEqual(sheet.readiness(record_read, heads.get)["state"], "unchecked")

    def test_a_ready_reading_that_contradicts_itself_is_refused(self) -> None:
        doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(STACKED)
        good = {"state": "failing", "base": "b", "default": "main", "behind": 0, "at": "2026-12-23T10:00:00Z",
                "items": [{"kind": "conflict", "name": "src/a.py", "why": None}], "resolved": []}
        program.validate({**doc, "program": {**doc["program"], "ready": good}})
        for bad in ({**good, "state": "ready"}, {**good, "items": []}, {**good, "state": "unchecked"},
                    {**good, "items": [{"kind": "lint", "name": "x", "why": None}]}, {**good, "base": None},
                    {**good, "extra": 1}, {**good, "behind": -1}, {**good, "at": "3 Dec"},
                    {**good, "state": "unchecked", "base": None, "default": None, "behind": None, "at": None},
                    {"state": "unchecked", "base": None, "default": None, "behind": None, "at": None, "items": [],
                     "resolved": ["docs/plans/x.md"]}):
            with self.subTest(bad=bad), self.assertRaises(program.ProgramError):
                program.validate({**doc, "program": {**doc["program"], "ready": bad}})

    def test_the_document_is_what_the_contract_and_the_schema_name(self) -> None:
        doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(STACKED)
        self.assertEqual(program.validate(copy.deepcopy(doc)), doc)
        self.assertEqual(doc["program"], {"name": "Stacked program", "plan": PLAN, "folder": "data-layer",
                                          "default": "main", "repository": None, "state": "Drafting",
                                          "headline": "Planning line 1.", "note": None, "closed": [0, 3],
                                          "attention": {"needs": [], "waiting": []},
                                          "membership": {"complete": False, "listed": 3, "unlisted": 0, "unfound": 2,
                                                         "stale": 0, "problems": [], "oldest": None},
                                          "ready": {"state": "unchecked", "base": None, "default": None, "behind": None,
                                                    "at": None, "items": [], "resolved": []}})
        schema = json.loads(SCHEMA.read_text())
        self.assertEqual(schema["properties"]["schemaVersion"]["const"], program.SCHEMA_VERSION)
        self.assertEqual(set(schema["properties"]["program"]["properties"]), set(doc["program"]))
        line = schema["properties"]["lines"]["items"]
        # Every member a line holds, what an earlier build wrote beside its state, which no new document writes,
        # `listed`, which only a line no Epics row names holds, and `followUp`, which only a closed line with a follow-up
        # record holds.
        self.assertEqual(set(line["required"]) | set(line["properties"]),
                         {key for entry in doc["lines"] for key in entry} | {"flags", "asks", "listed", "followUp"})
        self.assertFalse({"flags", "asks"} & {key for entry in doc["lines"] for key in entry})
        self.assertEqual(line["properties"]["found"]["properties"]["source"]["enum"], list(program.SOURCES))
        self.assertEqual(line["properties"]["state"]["enum"],
                         list(program.program_state.STATES + program.program_state.LEGACY_STATES))
        self.assertEqual(line["properties"]["marks"]["items"]["properties"]["kind"]["enum"],
                         list(program.program_state.MARKS))
        self.assertEqual(line["properties"]["flags"]["items"]["enum"], list(program.program_state.LEGACY_FLAGS))
        self.assertEqual(schema["properties"]["program"]["properties"]["state"]["enum"],
                         list(program.program_state.PROGRAM_STATES))


    def test_a_member_closed_on_another_machine_reads_closed_from_its_card_with_no_stale_mark(self) -> None:
        for phase, finish_met, state in (("closed", True, "Closed"), ("ended", False, "Ended")):
            with self.subTest(phase=phase):
                repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                                  {"PH-1": {"source": "card", "phase": phase, "page": None, "path": "/hub/members/PH-1"}})
                repo.records = {"PH-1": facts(closed=True, finishMet=finish_met, stops=[3, 3])}
                doc = repo.build(table("| 1 | [PH-1](PH-1-lists.md): One | s | none |"))
                program.validate(copy.deepcopy(doc))
                line = by_row(doc)[1]
                self.assertEqual((line["state"], line["marks"], line["stops"]), (state, [], [3, 3]))

    def test_a_line_built_from_a_card_is_kept_when_nothing_reads_and_names_where_it_closed(self) -> None:
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |")
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "card", "phase": "closed", "page": None, "path": "/hub/members/PH-1"}})
        repo.records = {"PH-1": facts(closed=True, stops=[3, 3])}
        first = repo.build(text)
        self.assertEqual(first["warnings"], [])
        # The card is gone from the remote: find falls to the plan, and the card the hub kept says where it closed.
        repo.found, repo.records = {}, {}
        repo.kept_cards = {"PH-1": closed_card("PH-1", "docs/plans/data-layer/PH-1-lists.md")}
        doc = repo.build(text, previous=first, updated="2026-12-03T13:00:00Z")
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["found"], line["marks"], line["stops"]),
                         ("Closed", first["lines"][0]["found"], [], [3, 3]))
        self.assertEqual(doc["warnings"], [
            "row 1: PH-1's card can't be read now, so its line is kept as last built; its archive is locator "
            "0f1e2d3c4b5a6978, which the machine it closed on maps to its folder"])
        # A kept card that isn't one, none at all, or one whose close recorded no locator still keeps the line, and the
        # warning names no archive.
        unlocated = {name: value for name, value in closed_card("PH-1", "docs/plans/data-layer/PH-1-lists.md").items()
                     if name != "archive"}
        for kept in ({}, {"PH-1": {"spec": "member-card/1"}}, {"PH-1": unlocated}):
            with self.subTest(kept=kept):
                repo.kept_cards = kept
                again = repo.build(text, previous=doc)
                self.assertEqual(by_row(again)[1]["state"], "Closed")
                self.assertEqual(again["warnings"], [
                    "row 1: PH-1's card can't be read now, so its line is kept as last built"])

class ReleaseContractTests(unittest.TestCase):
    """A line's `release` as program.schema.json and program.validate both read it: the same keys, the same states,
    and an In QA release naming its dev-alt branch."""

    def setUp(self) -> None:
        self.doc = Repository({f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                              {"PH-2": {"source": "record", "path": "/r/PH-2/state"}}).build()
        self.release = json.loads(SCHEMA.read_text())["properties"]["lines"]["items"]["properties"]["release"]["anyOf"][1]

    def accepted(self, release: object, state: str = "Closed") -> bool:
        """Whether program.validate takes `release` on line 2, a delivered line whose state is `state`."""
        doc = copy.deepcopy(self.doc)
        doc["lines"][1].update(state=state, release=release, waitingOn=None, marks=[])
        doc["program"]["closed"] = [1, len(doc["lines"])]
        try:
            program.validate(doc)
        except program.ProgramError:
            return False
        return True

    def test_the_schema_and_the_validator_agree_on_a_release_s_keys_and_states(self) -> None:
        from jsonschema import Draft202012Validator
        schema = Draft202012Validator(self.release)
        self.assertEqual(sorted(self.release["required"]), ["branch", "state", "waiting"])
        self.assertIn(None, self.release["properties"]["state"]["enum"])
        candidates = ["On main", "In QA", None, "Closed", "Ended", "Running", "", "in qa", 5]
        for state in candidates:
            release = {"state": state, "branch": "dev-alt-8" if state == "In QA" else None, "waiting": False}
            line_state = state if state in ("On main", "In QA") else "Closed"
            with self.subTest(state=state):
                self.assertEqual(self.accepted(release, line_state), schema.is_valid(release))
        # The states both take are the schema's enum, null among them.
        taken = [state for state in candidates if schema.is_valid({"state": state, "branch": "dev-alt-8" if state == "In QA"
                                                                    else None, "waiting": False})]
        self.assertEqual(taken, list(self.release["properties"]["state"]["enum"]))
        # Each required key, left out, is refused by both; an unknown key is refused by both.
        whole = {"state": None, "branch": None, "waiting": True}
        for key in self.release["required"]:
            partial = {name: value for name, value in whole.items() if name != key}
            with self.subTest(missing=key):
                self.assertEqual((self.accepted(partial), schema.is_valid(partial)), (False, False))
        self.assertEqual((self.accepted({**whole, "extra": 1}), schema.is_valid({**whole, "extra": 1})), (False, False))
        self.assertEqual((self.accepted(whole), schema.is_valid(whole)), (True, True))
        # A branch belongs to an In QA release alone, one of 1 to 255 characters: both say so for every pairing.
        for state, branch in [("In QA", branch) for branch in ("dev-alt-8", None, "", "d" * 255, "d" * 256, 5)] + [
                (state, branch) for state in ("On main", None) for branch in (None, "dev-alt-8", "")]:
            release = {"state": state, "branch": branch, "waiting": False}
            line_state = state if state in ("On main", "In QA") else "Closed"
            with self.subTest(state=state, branch=branch):
                self.assertEqual(self.accepted(release, line_state), schema.is_valid(release))
        for waiting in ("yes", None, 1):
            with self.subTest(waiting=waiting):
                self.assertEqual((self.accepted({**whole, "waiting": waiting}), schema.is_valid({**whole, "waiting": waiting})),
                                 (False, False))

    def test_an_in_qa_release_names_its_branch_and_no_other_release_does(self) -> None:
        for branch in (None, "", 5):
            with self.subTest(branch=branch):
                self.assertFalse(self.accepted({"state": "In QA", "branch": branch, "waiting": False}, "In QA"))
        self.assertTrue(self.accepted({"state": "In QA", "branch": "dev-alt-8", "waiting": False}, "In QA"))
        self.assertFalse(self.accepted({"state": "In QA", "branch": "d" * 256, "waiting": False}, "In QA"))
        for state, line_state in (("On main", "On main"), (None, "Closed")):
            with self.subTest(state=state):
                self.assertFalse(self.accepted({"state": state, "branch": "dev-alt-8", "waiting": False}, line_state))
        doc = copy.deepcopy(self.doc)
        doc["lines"][1].update(state="In QA", release={"state": "In QA", "branch": None, "waiting": False}, waitingOn=None,
                               marks=[])
        doc["program"]["closed"] = [1, len(doc["lines"])]
        with self.assertRaisesRegex(program.ProgramError, r"\$\.lines\[1\]\.release\.branch: names the dev-alt branch"):
            program.validate(doc)


def facts(**given) -> dict:
    """A record's facts as the sheet reads them: an idle delivery under way, heard from now, unless `given` says
    otherwise."""
    return {"live": False, "closed": False, "finishMet": True, "needs": [], "listener": False, "lastEntry": AT,
            "listAt": AT, "readAt": None, "stops": [1, 3], "queued": False, "review": False, "building": False,
            "waits": [], "integration": None, **given}


def closed_card(key: str | None, plan: str, phase: str = "closed") -> dict:
    """A card written by the close of `key` on another machine, whose archive is there under its locator."""
    return {"spec": "member-card/1", "key": key, "plan": plan, "program": None, "slug": "x", "phase": phase,
            "page": None, "at": AT, "closedAt": AT, "finishMet": phase == "closed", "stops": [3, 3],
            "integration": None, "archive": {"locator": "0f1e2d3c4b5a6978"}}


class CrossRepositoryTests(unittest.TestCase):
    def repository(self) -> Repository:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "record", "path": "/r/PH-1/state"}})
        repo.copies = {"PH-12": {"source": "hosted", "path": "/hub/members/PH-12"}}
        repo.records = {"PH-1": facts(live=True), "PH-12": facts(stops=[2, 5],
                                                                 waits=[{"party": "Payroll", "since": AT}])}
        return repo

    def test_a_row_names_its_repository_by_its_title_a_forge_link_or_its_hosted_page(self) -> None:
        rows = {row["row"]: row for row in program.program_rows(PLAN, CROSS)}
        said = {n: (row["key"], row["title"], row["plan"], row["repository"], row["hosted"], row["group"])
                for n, row in rows.items()}
        self.assertEqual(said, {
            1: ("PH-1", "Lists show skeleton rows", f"{FOLDER}/PH-1-lists.md", None, None, "Foundations"),
            2: ("PH-11", "Invoices on the cache", None, "billing", None, "Foundations"),
            3: ("PH-12", "Payroll export", None, "payroll", HOSTED, "Money"),
            4: ("PH-13", "Tax tables", None, "payroll", HOSTED_TWO, "Money"),
            5: ("PH-14", "Refunds", None, "acme/billing", None, "Money"),
            6: (None, "Reports", None, "analytics", None, None)})
        self.assertEqual({n: row["group"] for n, row in enumerate(program.program_rows(PLAN, CROSS_FLAT), 1)},
                         dict.fromkeys(range(1, 7)))

    def test_a_parenthesis_that_names_no_repository_stays_in_the_title_and_a_member_here_keeps_its_own(self) -> None:
        text = table("| 1 | [PH-1](PH-1-lists.md): Lists (v2) | s | none |",
                     "| 2 | [PH-5](../elsewhere/PH-5.md): Close and wait (and keep it heard) | s | none |",
                     "| 3 | [PH-6](https://example.com/docs/PH-6.md): A plain link | s | none |",
                     "| 4 | [PH-7](https://gitlab.example/acme/payroll/-/blob/main/plan.md): Forged | s | none |",
                     "| 5 | [ACME-2](https://acme.atlassian.net/browse/ACME-2): A tracker's page | s | none |",
                     "| 6 | [PH-8](https://www.notion.so/team/Plan-abc123): A document's page | s | none |",
                     "| 7 | [PH-9](https://github.com/acme/billing): A repository's own page | s | none |",
                     "| 8 | [PH-10](https://acme.atlassian.net/projects/ACME/issues/ACME-2): An issue's page | s | none |",
                     "| 9 | [PH-11](https://gitlab.example/acme/pay/-/issues/7): A forge's issue | s | none |",
                     "| 10 | [PH-12](https://github.com/acme/billing/pull/3): A pull request | s | none |")
        rows = program.program_rows(PLAN, text)
        self.assertEqual([(row["title"], row["repository"]) for row in rows],
                         [("Lists (v2)", None), ("Close and wait (and keep it heard)", None), ("A plain link", None),
                          ("Forged", "payroll"), ("A tracker's page", None), ("A document's page", None),
                          ("A repository's own page", None), ("An issue's page", None), ("A forge's issue", None),
                          ("A pull request", None)])
        doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(text)
        # Only a link to a file in a forge's repository names it: a plan outside the folder is no member, and any other
        # link is a member that links no plan, not seen yet.
        self.assertEqual([line["key"] for line in doc["lines"]],
                         ["PH-1", "PH-6", "PH-7", "ACME-2", "PH-8", "PH-9", "PH-10", "PH-11", "PH-12"])
        self.assertEqual([warning.split(" with ")[0] for warning in doc["warnings"]], [
            "row 2 names PH-5", "row 3 names PH-6 but links no plan", "row 5 names ACME-2 but links no plan",
            "row 6 names PH-8 but links no plan", "row 7 names PH-9 but links no plan",
            "row 8 names PH-10 but links no plan", "row 9 names PH-11 but links no plan",
            "row 10 names PH-12 but links no plan"])

    def test_members_from_other_repositories_are_lines_read_from_their_hosted_page_or_plan_side(self) -> None:
        repo = self.repository()
        doc = repo.build(CROSS, repository="admin")
        program.validate(copy.deepcopy(doc))
        self.assertEqual(doc["warnings"], [])
        self.assertEqual(doc["program"]["repository"], "admin")
        lines = by_row(doc)
        self.assertEqual({n: (line["member"], line["found"], line["state"], line["repository"], line["hosted"])
                          for n, line in lines.items()}, {
            1: (True, {"source": "record", "path": "/r/PH-1/state"}, "Idle", None, None),
            2: (True, {"source": "plan"}, "Planning", "billing", None),
            3: (True, {"source": "hosted", "path": "/hub/members/PH-12"}, "Waiting", "payroll", HOSTED),
            4: (True, {"source": "plan"}, "Planning", "payroll", HOSTED_TWO),
            5: (True, {"source": "plan"}, "Planning", "acme/billing", None),
            6: (False, {"source": "none"}, "Proposed", "analytics", None)})
        # Only a row linking a hosted page is read from it, and none is asked for through find.
        self.assertEqual([asked for asked in repo.asked if asked[0] != "PH-1"], [("PH-12", HOSTED),
                                                                                  ("PH-13", HOSTED_TWO)])
        self.assertEqual((lines[3]["stops"], lines[3]["planFile"], lines[3]["reviewAligned"]), ([2, 5], False, False))
        self.assertEqual((lines[2]["planFile"], lines[4]["planFile"]), (True, True))
        # Dependencies across repositories still draw.
        self.assertEqual({n: line["dependsOn"] for n, line in lines.items()},
                         {1: [], 2: [1], 3: [1], 4: [3], 5: [2, 4], 6: [5]})
        self.assertEqual({n: line["group"] for n, line in lines.items()},
                         {1: "Foundations", 2: "Foundations", 3: "Money", 4: "Money", 5: "Money", 6: None})
        self.assertEqual(sorted(program.members_of(PLAN, CROSS)), ["PH-1"])

    def test_a_hosted_member_that_closed_reads_closed_and_one_without_a_hosted_page_or_plan_link_is_proposed(self):
        repo = self.repository()
        repo.records["PH-12"] = facts(closed=True, stops=[5, 5])
        text = CROSS.replace("[PH-11](https://github.com/acme/billing/blob/main/docs/plans/invoices.md)",
                             "[PH-11](https://github.com/acme/billing/issues/7)").replace(
                                 "Invoices on the cache |", "Invoices on the cache (billing) |")
        lines = by_row(repo.build(text))
        self.assertEqual((lines[3]["state"], lines[3]["stops"]), ("Closed", [5, 5]))
        # A row naming its repository whose key links an issue rather than its plan is a member with no plan yet.
        self.assertEqual((lines[2]["state"], lines[2]["found"], lines[2]["planFile"]),
                         ("Proposed", {"source": "none"}, False))

    def test_a_finder_must_answer_with_a_hosted_copy_and_find_never_answers_hosted(self) -> None:
        repo = self.repository()
        repo.copies["PH-12"] = {"source": "record", "path": "/r/elsewhere"}
        with self.assertRaisesRegex(program.ProgramError, "row 3: hosted returned something other than a hosted copy"):
            repo.build(CROSS)
        repo = self.repository()
        repo.found["PH-1"] = {"source": "hosted", "path": "/h"}
        with self.assertRaisesRegex(program.ProgramError, "row 1: find returned an unknown source"):
            repo.build(CROSS)

    def test_the_contract_refuses_a_cross_repository_line_it_cannot_trust(self) -> None:
        doc = self.repository().build(CROSS, repository="admin")
        def refused(change, said):
            changed = copy.deepcopy(doc)
            change(changed)
            with self.subTest(said=said), self.assertRaises(program.ProgramError) as caught:
                program.validate(changed)
            self.assertIn(said, str(caught.exception))
        line = lambda d, n: d["lines"][n - 1]
        refused(lambda d: line(d, 2).update(repository=None), "$.lines[1]: a row naming its key but linking no plan")
        refused(lambda d: line(d, 2).update(repository="not a name"), "$.lines[1].repository")
        refused(lambda d: line(d, 1).update(hosted=HOSTED), "$.lines[0].hosted: only a member from another")
        refused(lambda d: line(d, 3).update(hosted="https://views.example/p/" + "a" * 64), "$.lines[2].hosted")
        refused(lambda d: line(d, 3).update(hosted=None), "$.lines[2].found: a hosted copy needs")
        refused(lambda d: line(d, 2).update(found={"source": "record", "path": "/r"}), "$.lines[1].found")
        refused(lambda d: line(d, 2).update(reviewAligned=True), "$.lines[1].reviewAligned")
        refused(lambda d: line(d, 1).update(found={"source": "hosted", "path": "/h"}), "$.lines[0].found")
        refused(lambda d: line(d, 6).update(hosted=HOSTED), "$.lines[5]: a row without a key")
        refused(lambda d: line(d, 1).update(group=" padded "), "$.lines[0].group")
        refused(lambda d: line(d, 3).update(waitingOn="lead"), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(waitingOn=["lead", "lead"]), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(waitingOn=[]), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(flags=5), "$.lines[2].flags")
        refused(lambda d: line(d, 1).update(asks=5), "$.lines[0].asks: must be null or what the line needs")
        refused(lambda d: d["program"].update(repository="two words"), "$.program.repository")
        # A document an earlier build wrote, without the members added since, still reads.
        earlier = copy.deepcopy(Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                                           {"PH-1": {"source": "record", "path": "/r/PH-1/state"}}).build())
        earlier["program"].pop("repository")
        for name in ("closed", "attention", "membership"):
            earlier["program"].pop(name)
        for entry in earlier["lines"]:
            for name in ("repository", "hosted", "group", "waitingOn", "marks"):
                entry.pop(name)
        program.validate(earlier)
        # Its Running state, and the flags and asks it wrote beside a state, still read.
        earlier["lines"][0].update(state="Running", flags=["Needs you", "Waiting", "Quiet"], asks="Approve")
        program.validate(earlier)


    def test_a_cross_repository_line_built_from_a_closed_card_is_kept_and_one_from_its_row_alone_is_not(self) -> None:
        repo = self.repository()
        card = closed_card("PH-11", "docs/plans/invoices.md")
        repo.cards = [card]
        repo.records["PH-11"] = facts(closed=True, stops=[3, 3])
        first = repo.build(CROSS, repository="admin")
        self.assertEqual((by_row(first)[2]["state"], by_row(first)[2]["found"]["source"]), ("Closed", "card"))
        self.assertEqual(by_row(first)[3]["found"]["source"], "hosted")
        # Nothing reads now: no card on billing's remote, and payroll's hosted page is gone.
        repo.cards, repo.copies, repo.kept_cards = [], {}, {"PH-11": card}
        doc = repo.build(CROSS, repository="admin", previous=first, updated="2026-12-03T13:00:00Z")
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual((lines[2]["state"], lines[2]["found"], lines[2]["marks"]),
                         ("Closed", by_row(first)[2]["found"], []))
        self.assertIn("row 2: PH-11's card can't be read now, so its line is kept as last built; its archive is "
                      "locator 0f1e2d3c4b5a6978, which the machine it closed on maps to its folder", doc["warnings"])
        # PH-12 was drawn from its row's hosted page alone: it is not kept, as before.
        self.assertEqual((lines[3]["found"], lines[3]["state"]), ({"source": "none"}, "Proposed"))

class MemberCardTests(unittest.TestCase):
    """A member from another repository found by its card: by key, else, while planning, by the plan path its row's
    forge link names. Its card is read before its row's own hosted link, and the link moves by itself."""

    PREVIEW = "https://views.example/d/" + "c" * 64
    PAGE = "https://views.example/d/" + "e" * 64

    def card(self, key: str | None, plan: str, phase: str, page: str | None) -> dict:
        return {"spec": "member-card/1", "key": key, "plan": plan, "program": None, "slug": "x", "phase": phase,
                "page": page, "at": AT}

    def repository(self) -> Repository:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "record", "path": "/r/PH-1/state"}})
        repo.records = {"PH-1": facts(live=True), "PH-12": facts(stops=[2, 5], building=True)}
        return repo

    def test_a_keyless_planning_card_is_found_by_the_plan_its_rows_forge_link_names_and_never_read_as_a_cut(self):
        repo = self.repository()
        repo.cards = [self.card(None, "docs/plans/invoices.md", "planning", self.PREVIEW)]
        doc = repo.build(CROSS, repository="admin")
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[2]
        self.assertEqual((line["state"], line["found"], line["hosted"], line["marks"]),
                         ("Planning", {"source": "card", "phase": "planning", "page": self.PREVIEW}, None, []))
        self.assertIn(("PH-11", "https://github.com/acme/billing/blob/main/docs/plans/invoices.md"), repo.carded)
        self.assertNotIn("PH-11", [asked[0] for asked in repo.asked])
        self.assertEqual(doc["warnings"], [])

    def test_a_card_naming_a_delivery_page_is_read_before_the_rows_own_link_with_a_warning(self) -> None:
        repo = self.repository()
        repo.cards = [self.card("PH-12", "docs/plans/payroll.md", "running", self.PAGE)]
        doc = repo.build(CROSS, repository="admin")
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[3]
        self.assertEqual((line["state"], line["found"], line["hosted"], line["stops"]),
                         ("Building", {"source": "card", "phase": "running", "page": self.PAGE}, HOSTED, [2, 5]))
        # The row's own link is never read: the card is newer.
        self.assertNotIn(("PH-12", HOSTED), repo.asked)
        self.assertEqual(doc["warnings"], [f"row 3 links {HOSTED}, but PH-12's card names a newer page, {self.PAGE}, "
                                           "so its line is drawn from the card"])

    def test_a_planning_card_never_outranks_the_delivery_page_its_row_links(self) -> None:
        repo = self.repository()
        repo.copies = {"PH-12": {"source": "hosted", "path": "/hub/members/PH-12"}}
        repo.cards = [self.card(None, "docs/plans/payroll.md", "planning", self.PREVIEW)]
        text = table(f"| 1 | [PH-12](https://github.com/acme/payroll/blob/main/docs/plans/payroll.md): Payroll "
                     f"([payroll]({HOSTED})) | s | none |")
        doc = repo.build(text, repository="admin")
        self.assertEqual((by_row(doc)[1]["found"], by_row(doc)[1]["state"]),
                         ({"source": "hosted", "path": "/hub/members/PH-12"}, "Building"))
        self.assertIn(("PH-12", HOSTED), repo.asked)
        self.assertEqual(doc["warnings"], [])

    def test_both_views_open_the_page_a_card_names_over_the_rows_own_link(self) -> None:
        """The local hub's lines and the hosted cut each open a card line's page: the delivery's, over the row's older
        link, and a planning card's preview where the row links none."""
        from tests.delivery_views_fixtures import render
        import public_projection
        repo = self.repository()
        repo.cards = [self.card("PH-12", "docs/plans/payroll.md", "running", self.PAGE),
                      self.card(None, "docs/plans/invoices.md", "planning", self.PREVIEW)]
        doc = repo.build(CROSS, repository="admin")
        drawn = render.program_lines(doc, {})
        self.assertEqual({row: (drawn[row]["live"], drawn[row]["opens"]) for row in ("2", "3")},
                         {"2": (self.PREVIEW, "hosted"), "3": (self.PAGE, "hosted")})
        cut = public_projection.project_program(doc, drawn, {}, source_fingerprint="a" * 64)
        self.assertEqual({line["row"]: line["href"] for line in cut["lines"] if line["row"] in (2, 3)},
                         {2: self.PREVIEW, 3: self.PAGE})

    def test_a_card_the_hub_cannot_trust_is_refused_without_echoing_a_value(self) -> None:
        good = {**self.card("PH-1", "docs/plans/x.md", "running", self.PAGE), "slug": "hub-one"}
        self.assertEqual(program.validate_card(good), good)
        for change, said in ((dict(key=None), "$.key: only a planning card has no key"),
                             (dict(phase=SECRET), "$.phase"), (dict(page="https://evil.example/x"), "$.page"),
                             (dict(phase="closed"), "$: a closed or ended card says when it closed"),
                             (dict(phase="ended", closedAt=AT, finishMet=True), "$.finishMet"),
                             (dict(stops=[3, 1]), "$.stops"), (dict(extra=SECRET), "$: has unknown member extra"),
                             (dict(plan="/Users/" + SECRET), "$.plan: must be repository-relative"),
                             (dict(plan="~/" + SECRET), "$.plan"), (dict(plan="C:\\" + SECRET), "$.plan"),
                             (dict(program="/home/" + SECRET), "$.program"),
                             (dict(phase="closed", closedAt=AT, finishMet=True,
                                   archive={"machine": SECRET, "path": "/Users/" + SECRET}), "$.archive"),
                             (dict(phase="closed", closedAt=AT, finishMet=True, archive={"locator": "/Users/" + SECRET}),
                              "$.archive.locator: must be 16 lowercase hex digits")):
            with self.subTest(said=said), self.assertRaises(program.ProgramError) as caught:
                program.validate_card({**good, **change})
            self.assertIn(said, str(caught.exception))
            self.assertNotIn(SECRET, str(caught.exception))

    def test_a_forge_link_names_the_owner_and_name_its_cards_are_read_from(self) -> None:
        for link, named in (("https://github.com/partner/billing/blob/main/docs/plans/x.md", "partner/billing"),
                            ("https://gitlab.example/acme/pay.git/-/blob/main/x.md", "acme/pay"),
                            ("https://acme.atlassian.net/browse/PH-1", None), (None, None)):
            with self.subTest(link=link):
                self.assertEqual(program.forge_repository(link), named)

    def test_a_row_whose_key_links_a_tracker_page_matches_no_planning_card_and_is_unfound(self) -> None:
        repo = self.repository()
        repo.cards = [self.card(None, "docs/plans/tracked.md", "planning", self.PREVIEW)]
        text = table("| 1 | [PH-20](https://acme.atlassian.net/browse/PH-20): Tracked (billing) | s | none |")
        doc = repo.build(text, repository="admin")
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["found"], line["marks"]), ("Proposed", {"source": "none"}, [{
            "kind": "unfound", "why": "not seen yet: no card on billing's remote, and its row links no hosted page "
                                      "or plan that reads"}]))
        # Once a card with its key exists, it is found by it.
        repo.cards.append(self.card("PH-20", "docs/plans/tracked.md", "running", self.PAGE))
        self.assertEqual(by_row(repo.build(text, repository="admin"))[1]["found"],
                         {"source": "card", "phase": "running", "page": self.PAGE})

    def test_a_forge_links_file_route_names_the_plan_a_card_is_matched_by(self) -> None:
        card = self.card(None, "docs/plans/x.md", "planning", None)
        for link in ("https://github.com/acme/billing/blob/main/docs/plans/x.md",
                     "https://gitlab.example/acme/billing/-/blob/main/docs/plans/x.md",
                     "https://bitbucket.org/acme/billing/src/main/docs/plans/x.md",
                     "https://github.com/acme/billing/raw/main/docs/plans/x.md",
                     "https://gitlab.example/acme/billing/-/raw/main/docs/plans/x.md",
                     "https://stash.example/acme/billing/browse/docs/plans/x.md",
                     "https://github.com/acme/billing/blob/integrate/x/docs/plans/x.md"):
            with self.subTest(link=link):
                self.assertEqual(program.card_for([card], "PH-1", link), card)
        for link in ("https://github.com/acme/billing/tree/main/docs/plans", "https://acme.atlassian.net/browse/PH-1",
                     "../billing/docs/plans/x.md", None):
            with self.subTest(link=link):
                self.assertIsNone(program.forge_plan_path(link))
                self.assertIsNone(program.card_for([card], "PH-1", link))
        # A match ends on a path segment boundary, and the longest matching plan wins.
        self.assertIsNone(program.card_for([self.card(None, "plans/x.md", "planning", None)], "PH-1",
                                           "https://github.com/acme/billing/blob/main/docs/myplans/x.md"))
        short, long = self.card(None, "x.md", "planning", None), card
        self.assertEqual(program.card_for([short, long], "PH-1",
                                          "https://github.com/acme/billing/blob/main/docs/plans/x.md"), long)
        # A card with a key is found by it alone, never by a plan path.
        keyed = self.card("PH-9", "docs/plans/x.md", "running", None)
        self.assertIsNone(program.card_for([keyed], "PH-1", "https://github.com/acme/billing/blob/main/docs/plans/x.md"))
        self.assertEqual(program.card_for([keyed], "PH-9", None), keyed)


class WaitsAndNeedsTests(unittest.TestCase):
    def repository(self) -> Repository:
        return Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {key: {"source": "record", "path": f"/r/{key}"} for key in ("PH-1", "PH-2", "PH-3")})

    def test_a_held_party_makes_its_line_waiting_and_an_operator_item_is_a_need(self) -> None:
        repo = self.repository()
        finance = {"party": "Finance", "since": "2026-12-03T09:00:00Z"}
        repo.records = {"PH-1": facts(waits=[finance]),
                        "PH-2": facts(needs=[{"text": "Approve the base merge", "kind": "question", "since": None}]),
                        "PH-3": facts(queued=True, waits=[{"party": "Legal", "since": "2026-12-03T10:00:00Z"},
                                                          {"party": "Finance", "since": "2026-12-03T11:00:00Z"}])}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual({n: (line["state"], line["waitingOn"]) for n, line in lines.items() if n < 4}, {
            1: ("Waiting", ["Finance"]), 2: ("Needs you", None), 3: ("Merging", ["Legal", "Finance"])})
        self.assertEqual(doc["program"]["attention"], {
            "needs": [{"rows": [2], "text": "Approve the base merge", "kind": "question", "since": None,
                       "waitingOn": "operator"}],
            "waiting": [{"party": "Finance", "rows": [1, 3], "since": "2026-12-03T09:00:00Z"},
                        {"party": "Legal", "rows": [3], "since": "2026-12-03T10:00:00Z"}]})
        self.assertEqual(doc["program"]["state"], "Needs you")

    def test_a_running_member_whose_work_is_all_held_waits_on_its_party(self) -> None:
        """Stories handed off and merged or held, a lane waiting on Finance: Waiting, under Finance."""
        state = {"planned": [{"subject": "PH-7", "stage": "planned"}],
                 "queue": [{"subject": "PH-5", "stage": "merged"}, {"subject": "PH-6", "stage": "merged"}],
                 "lanes": [{"id": "lane-1", "state": "handed"},
                           {"id": "lane-2", "state": "waiting", "waitingOn": "Finance", "since": AT}]}
        repo = self.repository()
        repo.records = {"PH-1": program.program_state.record_facts(state, [], None, live=True)}
        doc = repo.build()
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["waitingOn"]), ("Waiting", ["Finance"]))
        self.assertEqual(doc["program"]["attention"]["waiting"], [{"party": "Finance", "rows": [1], "since": AT}])

    def test_a_listener_item_is_a_health_mark_and_never_a_need(self) -> None:
        needs = {"spec": "delivery-needs-you/1", "running": True, "at": AT,
                 "items": [{"text": "The lead isn't listening.", "kind": "listener", "who": "lead"}]}
        repo = self.repository()
        repo.records = {"PH-1": program.program_state.record_facts({}, [], needs, live=True)}
        doc = repo.build()
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["marks"]), ("Idle", [{"kind": "listener"}]))
        self.assertEqual(doc["program"]["attention"]["needs"], [])

    def test_a_closed_member_carries_nothing_from_its_last_cut(self) -> None:
        state = {"lanes": [{"id": "lane-1", "state": "waiting", "waitingOn": "Finance", "since": AT}]}
        needs = {"spec": "delivery-needs-you/1", "running": True, "at": "2026-12-03T09:00:00Z",
                 "items": [{"text": "Answer.", "kind": "question", "who": "operator"},
                           {"text": "Not listening.", "kind": "listener", "who": "lead"}]}
        repo = self.repository()
        repo.records = {"PH-1": program.program_state.record_facts(
            state, [{"kind": "delivery.closed", "at": "2026-12-03T02:00:00Z"}], needs, live=True)}
        doc = repo.build()
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["marks"], line["waitingOn"]), ("Closed", [], None))
        self.assertEqual(doc["program"]["attention"], {"needs": [], "waiting": []})

    def test_a_closed_member_keeps_its_release_wait_until_it_reads_on_main(self) -> None:
        journal = [{"id": 4, "kind": "wait.named", "at": "2026-12-03T03:00:00Z",
                    "data": {"on": "Finance", "text": "Finance signs off the release", "holds": "release"}},
                   {"id": 9, "kind": "delivery.closed", "at": "2026-12-03T05:00:00Z"}]
        repo = self.repository()
        repo.records = {"PH-1": program.program_state.record_facts({}, journal, None, live=True)}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["waitingOn"]), ("Closed", ["Finance"]))
        self.assertEqual(doc["program"]["attention"]["waiting"],
                         [{"party": "Finance", "rows": [1], "since": "2026-12-03T03:00:00Z"}])
        repo.releases = {"PH-1": {"state": "On main", "branch": None, "waiting": False}}
        doc = repo.build()
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["waitingOn"]), ("On main", None))
        self.assertEqual(doc["program"]["attention"]["waiting"], [])

    def test_a_closed_member_names_its_follow_up_s_progress(self) -> None:
        repo = self.repository()
        repo.records = {"PH-1": facts(closed=True), "PH-2": facts()}
        repo.follow_ups = {"PH-1": {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"},
                           "PH-2": {"key": "PH-8", "merged": 0, "total": 1, "state": "waiting"}}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual(lines[1]["followUp"], {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"})
        # A line still running draws none: its follow-up comes after its close.
        self.assertNotIn("followUp", lines[2])
        self.assertNotIn("followUp", lines[3])

    def test_the_hosted_cut_carries_a_closed_line_s_follow_up_and_a_need_s_entry(self) -> None:
        from tests.delivery_views_fixtures import render
        spec = importlib.util.spec_from_file_location("program_view_projection",
                                                      render.__file__.replace("render.py", "public_projection.py"))
        public = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(public)
        repo = self.repository()
        repo.records = {"PH-1": facts(closed=True), "PH-2": facts(needs=[{"text": "Answer.", "kind": "question",
                                                                          "since": None, "entry": 12}])}
        repo.follow_ups = {"PH-1": {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"}}
        cut = public.project_program(repo.build(), {}, {}, source_fingerprint="a" * 64)
        lines = {line["row"]: line for line in cut["lines"]}
        self.assertEqual(lines[1]["followUp"], {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"})
        self.assertNotIn("followUp", lines[2])
        self.assertEqual([need.get("entry") for need in cut["program"]["attention"]["needs"]], [12])


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                              {"PH-2": {"source": "record", "path": "/r/PH-2/state"}}).build()

    def refused(self, change, said: str, doc: dict | None = None) -> None:
        doc = copy.deepcopy(doc or self.doc)
        change(doc)
        with self.assertRaises(program.ProgramError) as caught:
            program.validate(doc)
        self.assertIn(said, str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))

    def test_it_refuses_what_the_hub_cannot_trust_without_echoing_a_value(self) -> None:
        def line(n):
            return lambda doc: doc["lines"][n - 1]
        cases = [
            # Only a page mark says why, and a need waits on the lead or the operator alone.
            (lambda d: line(2)(d).update(marks=[{"kind": "stale", "why": SECRET}]), "$.lines[1].marks"),
            (lambda d: d["program"]["attention"]["needs"].append({"rows": [2], "text": "Answer.", "kind": "question",
                                                                  "since": None, "waitingOn": SECRET}),
             "$.program.attention.needs[0].waitingOn"),
            (lambda d: d.update(schemaVersion=SECRET), "$.schemaVersion"),
            (lambda d: d.update(updated=SECRET), "$.updated"),
            (lambda d: d["program"].update(extra=SECRET), "$.program: has unknown member extra"),
            (lambda d: line(1)(d).update(row=2), "$.lines[1].row"),
            (lambda d: line(2)(d).update(key="PH-1"), "$.lines[1].key"),
            (lambda d: line(1)(d).update(key=SECRET), "$.lines[0].key"),
            (lambda d: line(1)(d).update(plan="docs/plans/other/PH-1.md"), "$.lines[0].plan"),
            (lambda d: line(1)(d).update(found={"source": SECRET}), "$.lines[0].found.source"),
            (lambda d: line(1)(d).update(state="Running"), "$.lines[0].state"),
            (lambda d: line(1)(d).update(state="Proposed"), "$.lines[0].state: must follow"),
            (lambda d: line(2)(d).update(state="Ready"), "$.lines[1].state: a record, an archive, a hosted copy or a card decides"),
            (lambda d: line(1)(d).update(state="Running"), "$.lines[0].state: a record, an archive, a hosted copy or a card decides"),
            (lambda d: line(1)(d).update(stops=[0, 1]), "$.lines[0].state: a record, an archive, a hosted copy or a card decides"),
            (lambda d: line(2)(d).update(stops=[2, 1]), "$.lines[1].stops"),
            (lambda d: line(1)(d).pop("state"), "$.lines[0]: is missing state"),
            (lambda d: line(2)(d).update(flags=["Waiting", "Waiting"]), "$.lines[1].flags: must list"),
            (lambda d: line(2)(d).update(flags=[SECRET]), "$.lines[1].flags"),
            (lambda d: line(2)(d).update(marks=[{"kind": SECRET}]), "$.lines[1].marks: must list"),
            (lambda d: line(2)(d).update(marks=[{"kind": "quiet"}, {"kind": "stale"}]), "$.lines[1].marks: must list"),
            (lambda d: line(2)(d).update(marks=[{"kind": "stale", "since": None}]), "$.lines[1].marks: must list"),
            (lambda d: line(1)(d).update(marks=[{"kind": "quiet"}]), "$.lines[0].marks: only a running line"),
            (lambda d: line(1)(d).update(marks=[{"kind": "listener"}, {"kind": "stale"}]), "$.lines[0].marks: only a running line"),
            (lambda d: line(2)(d).update(state="Closed", marks=[{"kind": "stale"}]), "$.lines[1].marks: only a running line"),
            (lambda d: d["program"].update(closed=[1, 4]), "$.program.closed"),
            (lambda d: d["program"].update(attention={"needs": []}), "$.program.attention: is missing waiting"),
            (lambda d: d["program"]["attention"]["needs"].append({"rows": [9], "text": "x", "kind": None,
                                                                  "since": None}), "$.program.attention.needs[0].rows"),
            (lambda d: d["program"]["attention"]["waiting"].extend([{"party": "A", "rows": [2], "since": None}] * 2),
             "$.program.attention.waiting[1].party: names a party once"),
            (lambda d: line(2)(d).update({"from": 2}), "$.lines[1].from"),
            (lambda d: line(2)(d).update({"from": 9}), "$.lines[1].from: must name a row"),
            (lambda d: line(2)(d).update(dashed=SECRET), "$.lines[1].dashed"),
            (lambda d: line(2)(d).update(release={"state": "On main", "branch": None}), "$.lines[1].release"),
            (lambda d: line(2)(d).update(state="In QA", release=None), "$.lines[1].release"),
            (lambda d: line(2)(d).update(state="In QA", release={"state": "On main", "branch": None, "waiting": False}),
             "$.lines[1].release.state"),
            (lambda d: line(2)(d).update(release={"state": SECRET, "branch": None, "waiting": False}),
             "$.lines[1].release.state"),
            (lambda d: line(2)(d).update(release={"state": None, "branch": "dev-alt-8", "waiting": False}),
             "$.lines[1].release.branch"),
            (lambda d: line(2)(d).update(release={"state": None, "branch": None, "waiting": SECRET}),
             "$.lines[1].release.waiting"),
            (lambda d: line(4)(d).update(release={"state": None, "branch": None, "waiting": False}),
             "$.lines[3]: a row without a key"),
            (lambda d: d["program"].update(state=SECRET), "$.program.state"),
            (lambda d: d["program"].update(note=""), "$.program.note"),
            (lambda d: line(4)(d).update(member=True), "$.lines[3]: a row without a key"),
            (lambda d: line(1)(d).update(dependsOn=[9]), "$.lines[0].dependsOn"),
            # A preview without the plan file reads Planning, never Proposed; only a member found nowhere is unfound,
            # and says why.
            (lambda d: line(3)(d).update(found={"source": "preview", "path": "/p"}, marks=[]),
             "$.lines[2].state: must follow"),
            (lambda d: line(3)(d).update(found={"source": "plan"}, marks=[]), "$.lines[2].found: a plan source needs"),
            (lambda d: line(3)(d).update(found={"source": "preview", "path": "/p"}, state="Planning"),
             "$.lines[2].marks: only a member found nowhere is unfound"),
            (lambda d: line(3)(d).update(marks=[{"kind": "unfound"}]), "$.lines[2].marks: must list"),
            (lambda d: line(2)(d).update(marks=[{"kind": "unfound", "why": "x"}]), "$.lines[1].marks: only a running line"),
            (lambda d: d["warnings"].append(""), "$.warnings[0]"),
        ]
        for change, said in cases:
            with self.subTest(said=said):
                self.refused(change, said)

    def test_it_refuses_a_line_listed_otherwise_than_its_marks_say_and_a_membership_its_lines_do_not_count(self):
        removed, linked = membership("removed"), membership("linked")
        cases = [
            # Only a line no Epics row names holds `listed`, always false, and it alone carries the unlisted mark.
            (self.doc, lambda d: d["lines"][0].update(listed=True), "$.lines[0].listed"),
            (self.doc, lambda d: d["lines"][1].update(marks=[{"kind": "unlisted", "why": "x"}]),
             "$.lines[1].marks: a line no Epics row names is unlisted"),
            (removed, lambda d: d["lines"][1].update(marks=[]), "$.lines[1].marks: a line no Epics row names is unlisted"),
            # The membership counts its lines, and is complete only with nothing to settle.
            (removed, lambda d: d["program"]["membership"].update(unfound=1),
             "$.program.membership.unfound: must count the member lines"),
            (linked, lambda d: d["program"]["membership"]["problems"].append({"cause": "a read failed"}),
             "$.program.membership.complete"),
            (removed, lambda d: d["program"]["membership"]["problems"].append({"cause": "x", "row": 2}),
             "$.program.membership.problems[0]: has unknown member row"),
        ]
        for doc, change, said in cases:
            with self.subTest(said=said):
                self.refused(change, said, doc)

    def test_a_closed_line_waits_on_its_release_s_parties_until_it_reads_on_main(self) -> None:
        for state, release in (("Closed", None), ("Ended", None),
                               ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": False})):
            with self.subTest(state=state):
                doc = copy.deepcopy(self.doc)
                doc["lines"][1].update(state=state, release=release, waitingOn=["Finance"])
                doc["program"]["closed"] = [1, 4]
                program.validate(doc)
        self.refused(lambda d: (d["lines"][1].update(state="On main", waitingOn=["Finance"],
                                                     release={"state": "On main", "branch": None, "waiting": False}),
                                d["program"].update(closed=[1, 4])),
                     "$.lines[1].waitingOn: a line on main waits on nobody")
        doc = copy.deepcopy(self.doc)
        doc["lines"][1].update(state="Building", waitingOn=["Finance"])
        program.validate(doc)

    def test_only_a_closed_line_names_its_follow_up_as_the_contract_holds_it(self) -> None:
        follow = {"key": "PH-9", "merged": 1, "total": 2, "state": "waiting"}
        doc = copy.deepcopy(self.doc)
        doc["lines"][1].update(state="Closed", followUp=dict(follow))
        doc["program"]["closed"] = [1, 4]
        program.validate(doc)
        closed = lambda d: (d["lines"][1].update(state="Closed"), d["program"].update(closed=[1, 4]))
        for change, said in (
                (lambda d: d["lines"][1].update(followUp=dict(follow)), "$.lines[1].followUp: only a closed line"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "key": SECRET})),
                 "$.lines[1].followUp.key"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "merged": 3})),
                 "$.lines[1].followUp.merged"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "total": True})),
                 "$.lines[1].followUp.total"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "merged": 0, "total": 0})),
                 "$.lines[1].followUp.total"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "state": "merged"})),
                 "$.lines[1].followUp.state"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "merged": 2})),
                 "$.lines[1].followUp.state"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "state": SECRET})),
                 "$.lines[1].followUp.state"),
                (lambda d: (closed(d), d["lines"][1].update(followUp={**follow, "extra": 1})),
                 "$.lines[1].followUp: has unknown member extra")):
            with self.subTest(said=said):
                self.refused(change, said)

    def test_an_attention_need_names_its_journal_entry_as_a_whole_number(self) -> None:
        need = {"rows": [2], "text": "Answer.", "kind": "question", "since": None, "waitingOn": "operator"}
        doc = copy.deepcopy(self.doc)
        doc["program"]["attention"]["needs"].append({**need, "entry": 12})
        program.validate(doc)
        for entry in ("12", True, 0, -1):
            with self.subTest(entry=entry):
                self.refused(lambda d: d["program"]["attention"]["needs"].append({**need, "entry": entry}),
                             "$.program.attention.needs[0].entry")


class ProgramCoverageTests(unittest.TestCase):
    def test_the_committed_table_does_not_grant_coverage_or_override_record_identity(self):
        import tempfile
        from unittest.mock import patch
        with patch.object(sys, "path", [str(PRODUCT_ROOT / "skills/run-delivery/scripts"), *sys.path]):
            import program_controls as pc
            import rehearse
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / FOLDER).mkdir(parents=True)
                (root / PLAN).write_text(STACKED)
                grant = dict(plan=PLAN, members=program.members_of(PLAN, STACKED))
                rows = [dict(key=k, plan=p, slug=k, revision="v", source="record", marks=[], stage="running")
                        for k, p in grant["members"].items()]
                for row in rows:
                    (root / row["plan"]).write_text("# Approved")
                with patch.object(pc.writer.model, "store", return_value=root / ".git/model-selection"), \
                     patch.object(pc.writer.model, "git", return_value=b"trusted"), \
                     patch.object(rehearse, "committed", return_value=STACKED), \
                     patch.dict(sys.modules, program=program):
                    self.assertTrue(pc.coverage(grant)[1])
                    with patch.object(program, "current_members", return_value=dict(complete=True, members=rows, problems=[]), create=True):
                        self.assertFalse(pc.coverage(grant)[1])
                        original = rows[0]
                        rows[0] = dict(original, key=None, stage="planning", source="plan")
                        self.assertFalse(pc.coverage(grant)[1])
                        renamed = dict(grant["members"])
                        renamed["another"] = renamed.pop(original["key"])
                        self.assertTrue(pc.coverage(dict(grant, members=renamed))[1])
                        rows[0] = original
                        rows[0]["plan"], rows[1]["plan"] = rows[1]["plan"], rows[0]["plan"]
                        self.assertTrue(pc.coverage(grant)[1])
                        rows[0]["plan"], rows[1]["plan"] = rows[1]["plan"], rows[0]["plan"]
                        rows.pop()
                        self.assertTrue(pc.coverage(grant)[1])

class InstalledProgramWriterTests(unittest.TestCase):
    run_quietly = True

    def test_the_installed_writer_refuses_incomplete_coverage_even_after_terminal_enrollment(self):
        from tests.test_run_delivery import StrategyDelivery, commit, sh
        shop = StrategyDelivery(self)
        root = shop.root
        (root / FOLDER).mkdir(parents=True, exist_ok=True)
        (root / PLAN).write_text(STACKED)
        members = program.members_of(PLAN, STACKED)
        for path in members.values():
            (root / path).write_text("# Delivery")
        command = ("program_controls.py", "shop")
        identity = shop.terminal(*command, "identify").split("writerId ")[1].strip()
        self.assertRegex(identity, "^[a-f0-9]{64}$")
        rule = dict(plan=PLAN, members=members, actions=["pause", "inspect"], writerId=identity)
        (root / ".agents/program-controls.json").write_text(json.dumps({"shop": rule}))
        commit(root, "Register independent roster")
        head = sh("git", "rev-parse", "HEAD", cwd=root).stdout.strip()
        shop.registration.write_text(json.dumps(dict(commit=head)))
        self.assertIn("registered program", shop.terminal(*command, "pause", ok=False))
        shop.terminal(*command, "enroll")
        from copy import copy as clone
        import shutil
        peer = clone(shop)
        peer.root = root.parent / "peer-writer"
        sh("git", "clone", "-q", "--no-local", root, peer.root)
        quieten(peer.root)
        peer.scripts = peer.root / ".agent-skills/current/skills/run-delivery/scripts"
        (peer.root / ".git/model-selection").mkdir(mode=0o700)
        shutil.copy2(shop.registration, peer.root / ".git/model-selection/source.json")
        self.assertEqual(head, sh("git", "rev-parse", "HEAD", cwd=peer.root).stdout.strip())
        other = peer.terminal(*command, "identify").split("writerId ")[1].strip()
        self.assertNotEqual(identity, other)
        self.assertIn("registered program", peer.terminal(*command, "enroll", ok=False))
        grant, = (root / ".git/program-controls").glob("*.grant")
        permit = json.loads(grant.read_bytes())
        grant.write_text(json.dumps(dict(permit, expires=1)))
        self.assertIn("registered program", shop.terminal(*command, "inspect", ok=False))
        shop.terminal(*command, "enroll")
        self.assertEqual(permit["epoch"], json.loads(grant.read_bytes())["epoch"])
        self.assertIn("0 of 3 reports available", shop.terminal(*command, "inspect"))
        # The installed reader verifies membership now: one member's plan file gone leaves that member not seen yet,
        # so coverage is incomplete.
        (root / members["PH-3"]).unlink()
        preview = shop.terminal(*command, "pause")
        self.assertIn("0 selected of 3 listed", preview)
        self.assertIn("Membership unverified", preview)
        self.assertIn("Membership unverified", shop.terminal(*command, "pause", "--confirm", ok=False))
        self.assertFalse(list((root / ".git/program-controls").glob("*.json")))
        shop.terminal(*command, "revoke")
        self.assertIn("registered program", shop.terminal(*command, "pause", ok=False))
        shop.terminal(*command, "enroll")
        self.assertNotEqual(permit["epoch"], json.loads(grant.read_bytes())["epoch"])


class PrivateProgramDeskTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self.enterContext(patch.object(sys, "path", [str(PRODUCT_ROOT / "skills/run-delivery/scripts"), *sys.path]))
        import program_desk
        self.desk = program_desk
        self.key = "PH-12"
        self.state = {"lanes": [{"id": "one", "state": "waiting", "waitingOn": "Finance"}], "queue": []}
        self.questions = [dict(kind="question.asked", at=AT, subject="PH-13", id=n,
                               data=dict(private=True, text="Private marker")) for n in (12, 19)]
        self.report = dict(at=AT, items=[dict(kind="question", who="operator", fields=dict(entry=12)),
                                        dict(kind="suiteRunning", who="lead", text="pid 123 /home/secret")])

    def test_a_replayed_feed_cannot_add_back_a_settled_question(self):
        events = [*self.questions, self.questions[0], dict(kind="integration.requested", data={}, at=AT)]
        def read():
            return self.desk.agenda(self.key, events, self.state, self.report, NOW)
        view = read()
        first, second = view["questions"]
        # Same member and timestamp can produce the same wake token. Use the original journal entries.
        self.assertEqual(first["since"], second["since"])
        self.assertNotEqual(first["reference"], second["reference"])
        start = self.desk.decisions.messaging.tracker_publisher.init_id(events)
        for item, question in zip(view["questions"], self.questions):
            self.assertEqual(item["reference"], self.desk.decisions.question_reference(self.key, start, question))
        other = self.desk.agenda("PH-14", events, self.state, self.report, NOW)
        self.assertNotEqual(first["reference"], other["questions"][0]["reference"])
        self.assertEqual([12, 19], [q["number"] for q in view["questions"]])
        self.assertEqual(["Check the integration request · Merge status unknown", "Suite running at last report"], view["lead"])
        self.assertEqual([dict(party="Finance", since=None)], view["waiting"])
        self.assertNotIn("Private marker", json.dumps(view))
        self.assertNotIn("secret", json.dumps(view))
        events.append(dict(kind="question.answered", data=dict(question=12)))
        self.assertEqual([second], read()["questions"])
        self.report["at"] = "2025-01-01T00:00:00Z"
        self.assertIn("Lead report missing or stale", read()["lead"])
        self.assertNotIn("Suite running at last report", read()["lead"])

    def test_escalation_changes_the_order_without_reopening_a_settled_question(self):
        from unittest.mock import patch
        from contextlib import redirect_stdout
        import io
        import program_controls as pc

        report = dict(at=AT, items=[dict(kind="trackerLag", who="lead", holding=False, text="secret")])
        self.questions[0]["data"]["holding"] = False
        self.state["lanes"][0]["since"] = AT
        older = "2026-12-03T09:30:00Z"
        self.questions[1]["at"] = older
        earlier = copy.deepcopy(self.state)
        earlier["lanes"][0]["since"] = older
        self.state["lanes"].append(dict(id="two", state="waiting", waitingOn="Purchasing",
                                        since="2026-12-03T11:00:00Z"))
        def member(program, row):
            key = row["key"]
            events = [self.questions[0 if key == "A" else 1]]
            view = self.desk.agenda(key, events, self.state if key == "A" else earlier,
                                    report if key == "A" else self.report, NOW)
            return key, Path.cwd(), view
        rows = {k: dict(key=k, source="record") for k in ("A", "B")}
        grant = dict(members={"A": "a.md", "B": "b.md"})
        with patch.object(self.desk.Desk, "scope", return_value=(grant, rows, [])), \
             patch.object(self.desk, "authorized_member", side_effect=member), \
             patch.object(sys, "argv", ["program_controls.py", "shop", "inspect"]):
            desk = self.desk.Desk("shop")
            before = desk.read()
            self.assertEqual([19, 12], [q["number"] for q in before["attention"]])
            self.assertEqual([], before["members"][0]["lead"])
            self.assertEqual(["Finance", "Purchasing"], list(before["parties"]))
            self.assertEqual(["A", "B"], before["parties"]["Finance"])
            self.assertEqual(older, before["waitSince"]["Finance"])
            report["items"][0].update(who="operator", kind="drafts", subject="PH-16",
                                      holding=True, since=AT)
            after = desk.read()
            self.assertEqual(["PH-13", "PH-16", "PH-13"], [q["subject"] for q in after["attention"]])
            self.assertEqual([True, True, False], [q["holding"] for q in after["attention"]])
            self.assertNotIn("secret", json.dumps(after))
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(0, pc.main())
            lines = output.getvalue()
            self.assertLess(lines.index("Question 19"), lines.index("Check draft changes"))
            self.assertLess(lines.index("Check draft changes"), lines.index("Question 12"))
            self.assertLess(lines.index("Finance"), lines.index("Purchasing"))
            self.assertIn("Since " + older, lines)
            report["running"] = False
            self.assertEqual(before["attention"], desk.read()["attention"])

    def test_paired_refresh_keeps_display_changes_but_rejects_scope_changes(self):
        from unittest.mock import patch
        import program_controls as pc
        for drift in ("program", "permission", "revision", "coverage", "additional"):
            with self.subTest(drift=drift):
                journal = self.questions.copy()
                state = copy.deepcopy(self.state)
                rows = {"A": dict(key="A", source="record", revision="v1")}
                grant = dict(members={"A": "a.md", "B": "b.md"}, owner="one")
                bindings = {"A": "permission"}
                gaps = ["1 member unverified"]
                def member(program, row):
                    return (bindings[row["key"]], Path.cwd(),
                            self.desk.agenda(row["key"], journal, state, self.report, NOW))
                with patch.object(pc.decisions, "terminal_identity", return_value="terminal"), \
                     patch.object(self.desk.Desk, "scope", return_value=(grant, rows, gaps)), \
                     patch.object(self.desk, "authorized_member", side_effect=member), \
                     pc.decisions.QuestionDashboard(self.desk.Desk("shop"), 1) as panel:
                    code, request = panel.begin()
                    self.assertTrue(panel.authorize(code))
                    issued = panel.complete(code, request)
                    body = {k: issued[k] for k in ("scope", "grant", "proof")}
                    def read(serial):
                        return panel.request("/read", dict(body, serial=serial, edit=None))
                    first = read(1)[1]["view"]
                    self.assertEqual([12, 19], [q["number"] for q in first["attention"]])
                    journal.append(dict(kind="question.answered", data=dict(question=12)))
                    status, response = read(2)
                    self.assertEqual(200, status)
                    second = response["view"]
                    self.assertEqual([19], [q["number"] for q in second["attention"]])
                    self.assertEqual(first["sourceRevision"], second["sourceRevision"])
                    self.assertNotEqual(first["revision"], second["revision"])
                    state["lanes"][0]["waitingOn"] = "Supplier"
                    status, response = read(3)
                    self.assertEqual(200, status)
                    self.assertNotEqual(second["revision"], response["view"]["revision"])
                    self.assertEqual({"Supplier": ["A"]}, response["view"]["parties"])
                    if drift == "program":
                        grant["owner"] = "two"
                    elif drift == "permission":
                        bindings["A"] = "renewed"
                    elif drift == "revision":
                        rows["A"]["revision"] = "v2"
                    elif drift == "coverage":
                        gaps.clear()
                    else:
                        rows["B"] = dict(key="B", source="record", revision="v1")
                        bindings["B"] = "other"
                        gaps.clear()
                    self.assertEqual(409, read(4)[0])
                    self.assertEqual(403, read(5)[0])

    def test_disabled_failed_and_posted_routes_use_the_original_question_receipt(self):
        from unittest.mock import patch
        desk = self.desk
        event = self.questions[0]
        route = dict(adapter=["test"], conversation="room")
        start = desk.decisions.messaging.tracker_publisher.init_id(self.questions)
        receipt = dict(action="post", journal=event["id"], route=desk.digest(route),
                       marker=desk.decisions.question_marker(self.key, start, event), messageRef="hidden")
        def status():
            return desk.route_status(self.key, Path("unused"), self.questions, event)
        with patch.object(desk.writer.model, "registered_document", return_value={}), \
             patch.object(desk.writer.model, "registered_commit", return_value="r"), \
             patch.object(desk.decisions, "ledger", return_value=[dict(receipt, outcome="failed")]) as ledger:
            self.assertEqual("absent", status())
            with patch.object(desk.decisions.messaging, "settings", return_value=dict(problems=[], conf=route)):
                self.assertEqual("failed", status())
                ledger.return_value = [dict(receipt, outcome="post")]
                self.assertEqual("sent", status())
                ledger.return_value *= 2
                self.assertEqual("unconfirmed", status())

    def test_inspection_reports_coverage_before_decisions_in_the_terminal_and_paired_tab(self):
        from contextlib import redirect_stdout
        import io
        from unittest.mock import patch
        import program_controls as pc

        members = {"A": "a.md", "B": "b.md"}
        grant = dict(plan=PLAN, members=members, actions=["inspect"])
        rows = [dict(key=k, plan=v, marks=[], stage="running", revision="1", slug=k, source="record")
                for k, v in members.items()]
        allowed = set()
        evidence = dict(complete=True, problems=[], members=rows)

        def member(program, row):
            if row["key"] not in allowed:
                raise pc.writer.Held("unavailable")
            journal = self.questions[:1] if row["key"] == "A" else []
            return row["key"], Path.cwd(), self.desk.agenda(row["key"], journal, self.state, self.report, NOW)

        def compare(expected, mismatch=False):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(0, pc.main())
            self.assertEqual(out.getvalue().splitlines()[0], expected)
            with pc.decisions.QuestionDashboard(self.desk.Desk("shop"), 1) as panel:
                code, request = panel.begin()
                self.assertTrue(panel.authorize(code))
                issued = panel.complete(code, request)
                body = {k: issued[k] for k in ("scope", "grant", "proof")}
                status, result = panel.request("/read", dict(body, serial=1, edit=None))
                self.assertEqual(status, 200)
                view = result["view"]
                self.assertEqual(view["current"], expected)
                self.assertIn(view["effect"], out.getvalue())
                self.assertFalse(view["controls"])
                self.assertEqual(view["membershipIncomplete"], mismatch)
                self.assertNotIn("UNLISTED", json.dumps(view))
                if not allowed:
                    self.assertNotIn("answer", view["effect"])
                    self.assertIn("inspect", view["effect"])
                    self.assertNotIn("0 open", out.getvalue())

        with patch.object(self.desk.decisions, "terminal_identity", return_value="terminal"), \
             patch.object(pc, "authority", return_value=grant), patch.object(pc, "observe", return_value=evidence), \
             patch.object(self.desk, "authorized_member", side_effect=member), \
             patch.object(sys, "argv", ["program_controls.py", "shop", "inspect"]):
            compare("0 of 2 reports available · Open question count unknown")
            allowed.add("A")
            compare("1 of 2 reports available · 1 open question in available reports · Program total unknown")
            allowed.add("B")
            compare("2 of 2 reports available · 1 open question")
            evidence["complete"] = False
            compare("Membership unverified · 2 of 2 reports available · 1 open question in available reports · Program total unknown", True)
            evidence["complete"] = True
            rows.append(dict(rows[0], key="UNLISTED", slug="peer"))
            compare("1 unlisted row · 2 of 2 reports available · 1 open question in available reports · Program total unknown", True)
            rows.pop()
            rows.pop()
            compare("1 member unverified · 1 of 2 reports available · 1 open question in available reports · Program total unknown", True)
            members.pop("B")
            compare("1 of 1 report available · 1 open question")

    def test_history_needs_both_grants_and_the_original_live_program_tab(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import contextlib
        desk = self.desk
        grant = dict(members={self.key: "work.md"})
        member = dict(key=self.key, plan="work.md")
        history = desk.History.__new__(desk.History)
        history.grant, history.key = grant, self.key
        gaps = []
        history.desk = SimpleNamespace(scope=lambda: (grant, {self.key: member}, gaps), program="shop")
        history.directory = Path.cwd()
        history.binding = "approved"
        history.reader = SimpleNamespace(record=Path.cwd, read=lambda: "private-history")
        history.tab = dict(serial=1)
        history.parent = SimpleNamespace(lock=contextlib.nullcontext(), prune=lambda: None, grants={"a": history.tab})
        with patch.object(desk, "authorized_member", return_value=("approved", Path.cwd(), {})) as read:
            self.assertEqual("private-history", history.read())
            gaps.append("1 unlisted row")
            with self.assertRaises(desk.writer.Held):
                history.read()
            gaps.clear()
            read.return_value = ("revoked", Path.cwd(), {})
            with self.assertRaises(desk.writer.Held):
                history.read()
            read.return_value = ("approved", Path.cwd(), {})
            history.grant = dict(grant, program="other")
            with self.assertRaises(desk.writer.Held):
                history.read()
            history.grant = grant
            history.parent.grants.clear()
            with self.assertRaises(desk.writer.Held):
                history.read()


_FLOW: list = []


def flow():
    """run-delivery's own run_delivery.py, loaded once without writing bytecode beside it: program-wait's home."""
    if not _FLOW:
        spec = importlib.util.spec_from_file_location("run_delivery_program_wait",
                                                      PRODUCT_ROOT / "skills/run-delivery/scripts/run_delivery.py")
        module = importlib.util.module_from_spec(spec)
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = previous
        _FLOW.append(module)
    return _FLOW[0]


class ProgramWaitTests(unittest.TestCase):
    """`program-wait`: it reads the hub as program-view builds it, each poll, and wakes once for each item of its
    attention that it hasn't seen (an operator's item, a lead's item overdue at the operator's level, a `listener` or
    `page` mark), logging each wake beside the hub and running the configured notifier once with the new items. The
    refresh, the clock and the sleep are stood in for: each poll reads the next document the Repository builds."""

    QUESTION = {"text": "Approve the base merge", "kind": "question", "since": "2026-12-03T09:00:00Z",
                "waitingOn": "operator"}
    ESCALATED = {"text": "The lead hasn't acted on this since 2026-12-03T08:00:00Z: PH-3 was stopped", "kind": "stopped",
                 "since": "2026-12-03T08:00:00Z", "waitingOn": "lead"}

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.c = types.SimpleNamespace(main=self.root, root=self.root, work=".work", flow_raw={}, release=PRODUCT_ROOT)
        self.hub = self.root / ".work" / "program" / "data-layer"
        self.hub.mkdir(parents=True)

    def doc(self, **records: dict) -> dict:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {key: {"source": "record", "path": f"/r/{key}"} for key in ("PH-1", "PH-2", "PH-3")})
        repo.records = {key: facts(live=True, **given) for key, given in records.items()}
        return repo.build()

    def wait(self, docs: list[dict], *, follow: bool = False, timeout: float = 600) -> tuple[int | None, list[str]]:
        """program_wait over `docs`, one a poll; a follow wait ends when the documents run out."""
        said: list[str] = []
        polls = iter(docs)
        clock = [1_800_000_000.0]

        def refresh() -> dict:
            try:
                return next(polls)
            except StopIteration:
                raise KeyboardInterrupt from None

        def sleep(seconds: float) -> None:
            clock[0] += seconds
        try:
            code = flow().program_wait(self.c, PLAN, poll=60, timeout=timeout, follow=follow, refresh=refresh,
                                       clock=lambda: clock[0], sleep=sleep, say=said.append)
        except KeyboardInterrupt:
            code = None
        return code, said

    def logged(self) -> list[dict]:
        path = self.hub / "program-wakes.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_the_attention_tokens_of_a_hub(self) -> None:
        # PH-2's list is three hours old and its journal eleven: stale and quiet, which wake nothing.
        doc = self.doc(**{"PH-1": {"listener": True, "page": {"kind": "page", "since": AT, "why": "failed"}},
                          "PH-2": {"needs": [self.QUESTION], "listAt": "2026-12-03T09:00:00Z",
                                   "lastEntry": "2026-12-03T01:00:00Z"},
                          "PH-3": {"needs": [self.ESCALATED]}})
        self.assertEqual([mark["kind"] for mark in by_row(doc)[2]["marks"]], ["stale", "quiet"])
        tokens = flow().attention_tokens(doc)
        self.assertEqual(sorted(tokens), sorted([
            "2@question@2026-12-03T09:00:00Z@operator", "3@stopped@2026-12-03T08:00:00Z@lead",
            "1@listener@@mark", f"1@page@{AT}@mark"]))
        self.assertEqual(tokens["3@stopped@2026-12-03T08:00:00Z@lead"],
                         [{"row": 3, "key": "PH-3", "what": self.ESCALATED["text"], "since": "2026-12-03T08:00:00Z",
                           "waitingOn": "lead", "token": "3@stopped@2026-12-03T08:00:00Z@lead"}])
        # A mark item is its whole dict, its token included.
        self.assertEqual(tokens[f"1@page@{AT}@mark"],
                         [{"row": 1, "key": "PH-1", "what": "Its hosted page is out of date (failed)", "since": AT,
                           "waitingOn": "lead", "token": f"1@page@{AT}@mark"}])

    def test_a_page_that_could_not_be_read_wakes_once_its_facts_are_an_hour_old(self) -> None:
        # The hour a copy's items stand for, from the state sheet: the two can't drift apart.
        written, hour = NOW.timestamp(), program.program_state.STALE_SECONDS
        token = f"1@page@{AT}@mark"
        for standing in ("copy", "card"):
            with self.subTest(standing=standing):
                doc = self.doc(**{"PH-1": {"page": {"kind": "page", "since": AT, "why": f"unread-{standing}: answered 403"}}})
                self.assertEqual(flow().attention_tokens(doc, written + hour, hour), {})
                self.assertEqual(flow().attention_tokens(doc, written + hour + 1, hour), {token: [{
                    "row": 1, "key": "PH-1", "what": "Its hosted page couldn't be read (answered 403)", "since": AT,
                    "waitingOn": "lead", "token": token}]})
        # Its publisher's own trouble wakes at once, as before.
        failed = self.doc(**{"PH-1": {"page": {"kind": "page", "since": AT, "why": "failed"}}})
        self.assertIn(token, flow().attention_tokens(failed, written, hour))
        # The wait asks by its own clock, against that hour, and wakes for the page once.
        recent = self.doc(**{"PH-1": {"page": {"kind": "page", "why": "unread-card: answered 403",
                                               "since": flow().utc_stamp(1_800_000_000 - hour + 90)}}})
        self.assertEqual(self.wait([recent] * 2, follow=True), (None, []))
        code, said = self.wait([recent] * 4)
        self.assertEqual((code, len(said)), (0, 1))
        code, said = self.wait([doc] * 3)
        self.assertEqual([item["token"] for item in json.loads(said[0])["items"]], [token])
        self.assertEqual(self.wait([doc] * 20, timeout=300)[0], 3)

    def test_two_needs_under_one_token_are_two_items_told_apart_by_their_entry(self) -> None:
        twice = [{**self.QUESTION, "entry": 12}, {**self.QUESTION, "text": "Approve the second merge", "entry": 19}]
        tokens = flow().attention_tokens(self.doc(**{"PH-2": {"needs": twice}}))
        token = "2@question@2026-12-03T09:00:00Z@operator"
        self.assertEqual(sorted(tokens), [token])
        self.assertEqual([(item["what"], item["token"], item["entry"]) for item in tokens[token]],
                         [("Approve the base merge", token, 12), ("Approve the second merge", token, 19)])
        received = self.notifier(0)
        code, said = self.wait([self.doc(**{"PH-2": {"needs": twice}})] * 3)
        [wake] = self.logged()
        self.assertEqual((code, [item["entry"] for item in wake["items"]]), (0, [12, 19]))
        digest = json.loads(received.read_text())
        self.assertEqual([(item["token"], item["entry"]) for item in digest["items"]], [(token, 12), (token, 19)])
        # What the wait has seen is still the set of tokens.
        self.assertEqual(json.loads((self.hub / "program-attention.json").read_text())["seen"], [token])

    def test_an_item_from_no_journal_entry_names_none(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {key: {"source": "record", "path": f"/r/{key}"} for key in ("PH-1", "PH-2", "PH-3")})
        repo.records = {"PH-1": facts(live=True, closed=True)}
        repo.releases = {"PH-1": {"state": None, "branch": None, "waiting": True}}
        [items] = flow().attention_tokens(repo.build()).values()
        self.assertEqual([item["what"] for item in items], ["Merge its ship pull request"])
        self.assertNotIn("entry", items[0])

    def test_a_member_not_seen_yet_and_a_line_no_row_names_are_mark_items_on_the_lead_with_their_why(self) -> None:
        unlinked, removed = flow().attention_tokens(membership("unlinked")), flow().attention_tokens(membership("removed"))
        self.assertEqual(unlinked["2@unfound@@mark"], [{
            "row": 2, "key": "PH-2", "waitingOn": "lead", "since": None, "token": "2@unfound@@mark",
            "what": "Not seen yet (row 2 names PH-2 but links no plan; PH-2's record claims it for this program)"}])
        self.assertEqual(removed["2@unlisted@@mark"][0]["what"],
                         f"Not in the program's Epics table (PH-2's record claims {PLAN} but no Epics row names PH-2)")
        self.assertEqual(flow().MARK_WORDS, {
            "listener": "The lead isn't listening", "page": "Its hosted page is out of date",
            "unfound": "Not seen yet", "unlisted": "Not in the program's Epics table"})
        self.assertFalse([token for token in flow().attention_tokens(membership("linked")) if "@mark" in token])

    def test_a_new_item_wakes_once_logged_and_printed_under_follow(self) -> None:
        quiet, asking = self.doc(), self.doc(**{"PH-2": {"needs": [self.QUESTION]}})
        code, said = self.wait([quiet, asking, asking, asking], follow=True)
        self.assertIsNone(code)
        [wake] = self.logged()
        self.assertEqual([json.loads(line) for line in said], [wake])
        self.assertEqual((wake["spec"], wake["items"]), ("program-wake/1", [{
            "row": 2, "key": "PH-2", "what": "Approve the base merge", "since": "2026-12-03T09:00:00Z",
            "waitingOn": "operator", "token": "2@question@2026-12-03T09:00:00Z@operator"}]))
        self.assertNotIn("notify", wake)
        # Cleared, it is forgotten; back, it wakes again.
        code, said = self.wait([quiet, asking], follow=True)
        self.assertEqual(len(self.logged()), 2)

    def test_a_wait_stopped_before_its_wake_is_logged_wakes_for_the_item_next_time(self) -> None:
        asking = self.doc(**{"PH-2": {"needs": [self.QUESTION]}})

        def stopped(*args, **kwargs):
            raise KeyboardInterrupt
        with unittest.mock.patch.object(flow(), "notify_digest", stopped):
            self.assertEqual(self.wait([asking]), (None, []))
        self.assertEqual(self.logged(), [])
        code, said = self.wait([asking])
        self.assertEqual((code, [item["row"] for item in json.loads(said[0])["items"]]), (0, [2]))

    def test_a_one_shot_wait_ends_with_its_wake_or_when_its_time_runs_out(self) -> None:
        asking = self.doc(**{"PH-2": {"needs": [self.QUESTION]}})
        code, said = self.wait([asking])
        self.assertEqual((code, json.loads(said[0])["items"][0]["row"]), (0, 2))
        # The next one-shot wait has seen it: the same item wakes nothing, and the wait ends when its time runs out.
        code, said = self.wait([asking] * 20, timeout=300)
        self.assertEqual((code, len(self.logged())), (3, 1))
        self.assertIn("nothing new", said[-1])

    def test_program_wake_prints_each_unread_wake_and_marks_it_read(self) -> None:
        self.wait([self.doc(**{"PH-3": {"needs": [self.ESCALATED]}})])
        said: list[str] = []
        flow().program_wake(self.c, PLAN, say=said.append)
        self.assertIn("line 3 (PH-3): " + self.ESCALATED["text"], "\n".join(said))
        self.assertIn("waiting on the lead", "\n".join(said))
        said.clear()
        flow().program_wake(self.c, PLAN, say=said.append)
        self.assertEqual(said, ["program-wake: no unread wake"])

    def notifier(self, exit_code: int) -> Path:
        received = self.root / "digest.json"
        script = self.root / "notify.py"
        script.write_text("import os, sys, pathlib\n"
                          f"pathlib.Path({str(received)!r}).write_text(sys.stdin.read())\n"
                          f"pathlib.Path({str(self.root / 'cwd.txt')!r}).write_text(os.getcwd())\n"
                          "print('first line')\nprint('sent to the operator')\n"
                          f"sys.exit({exit_code})\n")
        self.c.flow_raw = {"program": {"notify": [sys.executable, "-I", str(script)]}}
        return received

    def test_the_notifier_gets_one_digest_of_the_new_items(self) -> None:
        received = self.notifier(0)
        self.wait([self.doc(**{"PH-2": {"needs": [self.QUESTION]}, "PH-3": {"needs": [self.ESCALATED]}})])
        digest = json.loads(received.read_text())
        self.assertEqual((digest["spec"], digest["program"], digest["hub"]), ("program-digest/1", "Data layer: one way to load server data", None))
        # It runs from the main checkout, whatever folder the wait runs in.
        self.assertEqual(Path((self.root / "cwd.txt").read_text()).resolve(), self.root.resolve())
        # With the hub's hosted identity beside it, the digest names the hosted hub.
        (self.hub / "hosted-identity.json").write_text(json.dumps({"origin": "https://views.example/",
                                                                   "publicId": "c" * 64}))
        self.wait([self.doc(**{"PH-1": {"needs": [self.QUESTION]}})])
        self.assertEqual(json.loads(received.read_text())["hub"], "https://views.example/p/" + "c" * 64)
        self.assertEqual([(item["row"], item["key"], item["waitingOn"]) for item in digest["items"]],
                         [(2, "PH-2", "operator"), (3, "PH-3", "lead")])
        self.assertEqual(set(digest["items"][1]), {"row", "key", "what", "since", "waitingOn", "token"})
        # A mark item reaches the digest with its token.
        self.wait([self.doc(**{"PH-3": {"listener": True, "page": {"kind": "page", "since": AT, "why": "failed"}}})])
        marks = json.loads(received.read_text())["items"]
        self.assertEqual([item["token"] for item in marks], ["3@listener@@mark", f"3@page@{AT}@mark"])
        # Each row carries the token the wait compares, so a notice matches its item across wakes.
        self.assertEqual([item["token"] for item in digest["items"]],
                         ["2@question@2026-12-03T09:00:00Z@operator", "3@stopped@2026-12-03T08:00:00Z@lead"])
        self.assertEqual(self.logged()[0]["notify"], {"exit": 0, "said": "sent to the operator"})

    def test_a_notifier_that_cant_run_or_runs_too_long_is_said_in_the_wake(self) -> None:
        self.c.flow_raw = {"program": {"notify": [str(self.root / "no-such-notifier")]}}
        self.wait([self.doc(**{"PH-2": {"needs": [self.QUESTION]}})])
        said = self.logged()[0]["notify"]
        self.assertEqual(said["exit"], None)
        self.assertTrue(said["said"].startswith("couldn't run: "), said)
        script = self.root / "slow.py"
        script.write_text("import time\ntime.sleep(30)\n")
        self.c.flow_raw = {"program": {"notify": [sys.executable, "-I", str(script)]}}
        with unittest.mock.patch.object(flow(), "NOTIFY_SECONDS", 0.5):
            self.wait([self.doc(**{"PH-3": {"needs": [self.ESCALATED]}})])
        self.assertEqual(self.logged()[-1]["notify"], {"exit": None, "said": "timed out after 0.5 seconds"})

    def test_a_notifier_that_fails_is_said_in_the_wake_and_none_runs_without_one(self) -> None:
        self.notifier(1)
        self.wait([self.doc(**{"PH-2": {"needs": [self.QUESTION]}})])
        self.assertEqual(self.logged()[0]["notify"], {"exit": 1, "said": "sent to the operator"})
        said: list[str] = []
        flow().program_wake(self.c, PLAN, say=said.append)
        self.assertIn("the notifier exited 1: sent to the operator", "\n".join(said))


class RefusedPageTests(unittest.TestCase):
    """A member's hosted page, read from a server on this machine that refuses Python's default client name, as the
    service in front of a hosted page does; and what a row says while its page can't be read."""

    @classmethod
    def setUpClass(cls) -> None:
        state = {"planned": [{"subject": f"PH-{n}", "stage": "settled" if n <= 45 else "building" if n == 46 else "planned"}
                             for n in range(41, 59)]}
        cls.cut = json.dumps({"schemaVersion": "hosted-delivery-snapshot/3", "document": {"state": state, "journal": [
            {"kind": "lane.assigned", "at": "2026-12-03T12:00:00Z"}]}}).encode()
        cls.digest = hashlib.sha256(cls.cut).hexdigest()
        cls.asked, cls.refusing = [], []

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                client = self.headers.get("User-Agent") or ""
                cls.asked.append(client)
                status = cls.refusing[0] if cls.refusing else 403 if not client or client.startswith("Python-urllib") else 200
                body = b"error code: 1010" if status != 200 else cls.cut if "/snapshots/" in self.path else json.dumps(
                    {"digest": cls.digest, "sourceConfirmedAt": int(time.time() * 1000) - 300_000}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.page = f"http://127.0.0.1:{cls.server.server_address[1]}/d/" + "a" * 64

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.hub = Path(temporary.name)
        self.folder = self.hub / "members/PH-12"
        self.asked.clear()
        self.refusing.clear()
        self.model = flow().program_model(types.SimpleNamespace(release=PRODUCT_ROOT))

    def read(self, **given) -> tuple[dict | None, str | None]:
        return flow().program_hosted(self.hub, "PH-12", self.page, **given)

    def card(self, **given) -> dict:
        """The member's card, kept beside the hub as program_card keeps it, and the line's found that names it."""
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "card.json").write_text(json.dumps({
            "spec": "member-card/1", "key": "PH-12", "plan": "docs/plans/payroll.md", "program": None, "slug": "payroll",
            "phase": "running", "page": self.page, "at": "2026-12-01T09:30:00Z", "stops": [0, 18], **given}))
        return {"source": "card", "phase": "running", "page": HOSTED, "path": str(self.folder)}

    def row(self, found: dict) -> dict:
        """The member's row in a hub built from `found`, its facts read as program-view reads them."""
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}, {"PH-1": {"source": "record", "path": "/r/PH-1/state"}})
        repo.facts = lambda key, held: facts(live=True) if key == "PH-1" else flow().program_facts(self.model, held)
        repo.hosted = lambda key, page: found if found["source"] == "hosted" else None
        repo.card = lambda key, link, repository: found if key == "PH-12" and found["source"] == "card" else None
        doc = repo.build(CROSS, repository="admin", updated=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        program.validate(copy.deepcopy(doc))
        return by_row(doc)[3]

    def test_a_page_that_refuses_pythons_client_name_is_read_and_the_row_shows_its_count_and_state(self) -> None:
        found, warning = self.read()
        self.assertIsNone(warning)
        row = self.row(found)
        self.assertEqual((row["state"], row["stops"], [mark for mark in row["marks"] if mark["kind"] == "page"]),
                         ("Building", [5, 18], []))
        # A card from the start stands aside for the page's own count.
        self.assertEqual(self.row(self.card())["stops"], [5, 18])

    def test_the_client_name_is_one_fixed_name_that_says_nothing_of_who_or_where(self) -> None:
        self.read()
        self.assertEqual(set(self.asked), {"delivery-hub/1"})
        self.assertEqual(flow().HOSTED_CLIENT, "delivery-hub/1")

    def test_each_way_a_page_is_not_read_is_named_in_the_warning(self) -> None:
        for status in (403, 404, 302, 503):
            self.refusing[:] = [status]
            with self.subTest(status=status):
                self.assertEqual(self.read(), (None, f"PH-12's hosted page couldn't be read (answered {status}), so its "
                                                     "line stays plan-side"))
        self.assertFalse(self.folder.exists(), "a page never read left a folder")
        timed = f"no answer in {flow().HOSTED_SECONDS} seconds"
        for error, said in ((TimeoutError(), timed), (urllib.error.URLError(TimeoutError()), timed),
                            (urllib.error.URLError(ConnectionRefusedError()), "it couldn't be reached"),
                            (ConnectionResetError(), "it couldn't be reached"),
                            (http.client.IncompleteRead(b""), "it couldn't be reached")):
            def failing(url: str, limit: int, error=error) -> bytes:
                raise error
            with self.subTest(error=repr(error)), unittest.mock.patch.object(flow(), "hosted_read", failing):
                self.assertIn(f"couldn't be read ({said}), so", self.read()[1])
        # An error's own text never reaches the warning or the row: both are published with the hub.
        secret = f"{SECRET} https://someone@host.example/home/someone"
        for error in (OSError(secret), ValueError(secret), urllib.error.URLError(secret), http.client.InvalidURL(secret),
                      UnicodeDecodeError("utf-8", b"x", 0, 1, secret),
                      urllib.error.HTTPError(secret, 403, secret, None, None)):
            def telling(url: str, limit: int, error=error) -> bytes:
                raise error
            found = self.card()
            with self.subTest(error=type(error).__name__), unittest.mock.patch.object(flow(), "hosted_read", telling):
                warning = self.read(standing="stands on its card")[1]
                [why] = [mark["why"] for mark in self.row(found)["marks"] if mark["kind"] == "page"]
                self.assertRegex(why, r"\Aunread-card: (answered 403|answered with no JSON|it couldn't be (reached|read))\Z")
                self.assertNotIn("host.example", warning + why)
                self.assertNotIn(SECRET, warning + why)
        with unittest.mock.patch.object(flow(), "hosted_read", lambda url, limit: b"<html>"):
            self.assertIn("(answered with no JSON)", self.read()[1])

    def test_a_row_standing_on_its_card_says_the_page_was_refused_and_the_cards_time_until_it_is_read(self) -> None:
        found = self.card()
        self.refusing[:] = [403]
        said = self.read(standing="stands on its card")
        self.assertEqual(said, (None, "PH-12's hosted page couldn't be read (answered 403), so its line stands on its card"))
        row = self.row(found)
        self.assertEqual((row["state"], row["stops"]), ("Idle", [0, 18]))
        self.assertIn({"kind": "page", "since": "2026-12-01T09:30:00Z", "why": "unread-card: answered 403"}, row["marks"])
        # Without a read it says what the last one said; read, it is the page's row and says nothing.
        self.assertEqual(self.read(fetch=False), (None, None))
        self.assertIn("page", [mark["kind"] for mark in self.row(found)["marks"]])
        self.refusing.clear()
        self.read()
        row = self.row(found)
        self.assertEqual((row["stops"], [mark for mark in row["marks"] if mark["kind"] == "page"]), ([5, 18], []))

    def test_a_row_standing_on_an_earlier_copy_says_so_with_when_the_page_last_confirmed_it(self) -> None:
        found, _ = self.read()
        confirmed = json.loads((self.folder / "hosted-current.json").read_text())["sourceConfirmedAt"]
        self.refusing[:] = [403]
        again, warning = self.read()
        self.assertEqual((again, warning), (found, "PH-12's hosted page couldn't be read (answered 403), so its line keeps "
                                                   "what it last read"))
        row = self.row(found)
        self.assertEqual((row["state"], row["stops"]), ("Building", [5, 18]))
        self.assertIn({"kind": "page", "why": "unread-copy: answered 403",
                       "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(confirmed / 1000))}, row["marks"])
        # The page answers again, further on: the mark goes and the row shows the page's own count.
        cut = json.loads(self.cut)
        for story in cut["document"]["state"]["planned"][:7]:
            story["stage"] = "settled"
        later = json.dumps(cut).encode()
        self.addCleanup(setattr, type(self), "cut", self.cut)
        self.addCleanup(setattr, type(self), "digest", self.digest)
        type(self).cut, type(self).digest = later, hashlib.sha256(later).hexdigest()
        self.refusing.clear()
        self.assertEqual(self.read(), (found, None))
        row = self.row(found)
        self.assertEqual((row["stops"], [mark for mark in row["marks"] if mark["kind"] == "page"]), ([7, 18], []))

    def test_a_member_run_on_another_machine_reads_on_main_from_its_pages_copy_once_that_holds_the_landing(self) -> None:
        """PH-1 delivers from this repository on another machine: here it is a card and the copy of its page."""
        self.addCleanup(setattr, type(self), "cut", self.cut)
        self.addCleanup(setattr, type(self), "digest", self.digest)
        found = {**self.card(phase="closed", closedAt=AT, finishMet=True), "phase": "closed"}
        states = []
        for landing in ([], [{"id": 3, "kind": "integration.landed", "at": AT, "data": {"target": "main", "head": "a" * 40}}]):
            cut = {"schemaVersion": "hosted-delivery-snapshot/3", "document": {"state": {"planned": []}, "journal": [
                {"id": 1, "kind": "candidate.merged", "at": AT}, {"id": 2, "kind": "delivery.closed", "at": AT}, *landing]}}
            type(self).cut = json.dumps(cut).encode()
            type(self).digest = hashlib.sha256(self.cut).hexdigest()
            self.assertIsNone(self.read()[1])
            repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}, {"PH-1": found})
            repo.facts = lambda key, held: flow().program_facts(self.model, held)
            states.append(by_row(repo.build(table("| 1 | [PH-1](PH-1-lists.md): One | s | none |")))[1]["state"])
        self.assertEqual(states, ["Closed", "On main"])

    def test_a_card_whose_page_is_refused_says_the_status_whoever_finds_it(self) -> None:
        """Through program_card, for a row's member, and program_claims, for a delivery no row names."""
        self.refusing[:] = [403]
        card = {"spec": "member-card/1", "key": "PH-12", "plan": f"{FOLDER}/PH-12-payroll.md", "program": PLAN,
                "slug": "payroll", "phase": "running", "page": HOSTED, "at": "2026-12-01T09:30:00Z", "stops": [0, 18]}
        c = types.SimpleNamespace(root=self.hub, main=self.hub, state_rel=str(self.hub / "none"), deliveries_rel="deliveries",
                                  flow_raw={"cleanup": {"archive": str(self.hub / "archive/{delivery}")}},
                                  release=PRODUCT_ROOT, delivery=None)
        real, warned = flow().program_hosted, []
        at_server = lambda hub, key, page, **given: real(hub, key, self.page, **given)
        said = "PH-12's hosted page couldn't be read (answered 403), so its line stands on its card"
        with unittest.mock.patch.object(flow(), "program_hosted", at_server), \
                unittest.mock.patch.object(flow(), "cards_at", lambda root, ref: [] if "peers" in ref else [card]):
            found, warning = flow().program_card(c, self.hub, "PH-12", card["plan"], None)
            self.assertEqual((found["source"], warning), ("card", said))
            claims = flow().program_claims(c, self.hub, PLAN, {}, warn=warned.append)
            other = {**card, "key": "PH-13", "slug": "ledger", "plan": f"{FOLDER}/PH-13-ledger.md"}
            with unittest.mock.patch.object(flow(), "cards_at", lambda root, ref: [other] if "peers" in ref else [card]):
                self.assertEqual({claim["key"]: claim["peer"] for claim in flow().program_claims(c, self.hub, PLAN, {})},
                                 {"PH-12": False, "PH-13": True})
        self.assertEqual(([claim["key"] for claim in claims], warned), (["PH-12"], [said]))


class FollowUpRecordTests(unittest.TestCase):
    """Where the hub finds a member's follow-up: a record under the work directory's deliveries/*/ whose
    meta.followUp.of names the member, the one still under way, else the last by key."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.c = types.SimpleNamespace(main=self.root, work=".work", state_rel=".orchestration/state",
                                       release=PRODUCT_ROOT)

    def follow(self, key: str, of: str, *states: str) -> None:
        folder = self.root / ".work" / "deliveries" / key / ".orchestration" / "state"
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(json.dumps({"meta": {"followUp": {"of": of, "base": "main", "prs": [
            {"url": f"https://example.test/pr/{n}", "order": n, "state": state} for n, state in enumerate(states, 1)]}}}))

    def test_the_member_s_follow_up_under_way_else_its_last(self) -> None:
        self.assertIsNone(flow().program_follow_up(self.c, "PH-1"))
        self.follow("PH-7", "PH-1", "merged")
        self.follow("PH-8", "PH-1", "merged", "waiting")
        self.follow("PH-9", "PH-2", "waiting")
        self.assertEqual(flow().program_follow_up(self.c, "PH-1"),
                         {"key": "PH-8", "merged": 1, "total": 2, "state": "waiting"})
        self.assertEqual(flow().program_follow_up(self.c, "PH-2")["key"], "PH-9")
        self.follow("PH-6", "PH-3", "merged")
        self.follow("PH-5", "PH-3", "merged", "merged")
        self.assertEqual(flow().program_follow_up(self.c, "PH-3"),
                         {"key": "PH-6", "merged": 1, "total": 1, "state": "merged"})
        # The last is by its number: PH-10 comes after PH-9; one under way is still preferred over a later one.
        self.follow("PH-10", "PH-3", "merged")
        self.assertEqual(flow().program_follow_up(self.c, "PH-3")["key"], "PH-10")
        self.follow("PH-11", "PH-5", "waiting")
        self.follow("PH-12", "PH-5", "merged")
        self.assertEqual(flow().program_follow_up(self.c, "PH-5")["key"], "PH-11")
        # A member's own record, unreadable, isn't one.
        (self.root / ".work/deliveries/PH-4/.orchestration/state").mkdir(parents=True)
        (self.root / ".work/deliveries/PH-4/.orchestration/state/state.json").write_text("{")
        self.assertIsNone(flow().program_follow_up(self.c, "PH-4"))

    def test_with_one_state_folder_for_every_delivery_there_is_none(self) -> None:
        self.c.state_rel = str(self.root / "state")
        self.assertIsNone(flow().program_follow_up(self.c, "PH-1"))


class HubFolderTests(unittest.TestCase):
    """`render.py program --folder NAME --binding B` reads the hub where the binding puts the work directory: under its
    workRoot's folder, or `.orchestration` without one. One repository holds both hubs, so each binding finds its own
    and not the other's."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.main = self.root / "main"
        subprocess.run(["git", "init", "-q", str(self.main)], check=True)
        quieten(self.main)
        for work, name in ((".worktrees", "wide"), (".orchestration", "plain")):
            hub = self.main / work / "program" / name
            hub.mkdir(parents=True)
            doc = {"schemaVersion": "delivery-program/1", "updated": AT,
                   "program": {"name": f"The {name} hub", "plan": f"docs/plans/{name}/plan.md", "folder": name,
                               "default": "main", "state": "Underway", "headline": "Nothing has started.", "note": None},
                   "lines": [], "warnings": []}
            (hub / "program.json").write_text(json.dumps(doc), encoding="utf-8")

    def draw(self, name: str, binding: dict) -> subprocess.CompletedProcess:
        path = self.root / f"binding-{len(binding)}.json"
        path.write_text(json.dumps(binding), encoding="utf-8")
        return subprocess.run([sys.executable, "-B", str(MODEL.parent / "render.py"), "program", "--folder", name,
                               "--binding", str(path)], cwd=self.main, capture_output=True, text=True, timeout=60)

    def test_the_hub_is_read_from_the_bindings_work_directory(self) -> None:
        for binding, found, other, folder in (({"workRoot": ".worktrees/x"}, "wide", "plain", ".worktrees"),
                                              ({}, "plain", "wide", ".orchestration")):
            with self.subTest(binding=binding):
                drawn = self.draw(found, binding)
                self.assertEqual(drawn.returncode, 0, drawn.stderr)
                self.assertIn(f"The {found} hub", drawn.stdout)
                missing = self.draw(other, binding)
                self.assertEqual(missing.returncode, 1)
                self.assertIn(f"no program document at {self.main / folder / 'program' / other / 'program.json'}",
                              missing.stderr)


if __name__ == "__main__":
    unittest.main()
