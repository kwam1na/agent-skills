"""The program model, delivery-views' program.py: a program plan's Epics table, membership, and the hub's document.

The model is pure: what a repository holds (records, archives, previews, review records) reaches it through `find` and
`read`, so each case here hands it exactly the repository it describes. `run-delivery program-view`, which finds those
in a real repository, is tested end to end in tests/test_run_delivery_plan_preview.py.
"""

from __future__ import annotations

import copy
import datetime
import importlib.util
import json
import sys
import unittest
from pathlib import Path

import agent_skills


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

    def facts(self, key: str, found: dict) -> dict:
        return self.records.get(key) or {
            "live": found["source"] == "record", "closed": False, "finishMet": True, "needsYou": [],
            "lastEntry": AT, "lastHeard": AT, "stops": [0, 1], "queued": False, "integration": None}

    def read(self, path: str) -> str | None:
        return self.files.get(path)

    def find(self, key: str, plan: str | None) -> dict:
        self.asked.append((key, plan))
        return self.found.get(key, {"source": "plan" if plan else "none"})

    def hosted(self, key: str, page: str) -> dict | None:
        self.asked.append((key, page))
        return self.copies.get(key)

    def build(self, text: str = ADMIN, plan: str = PLAN, others: dict[str, str] | None = None,
              repository: str | None = None) -> dict:
        return program.build(plan, text, others=others or {}, updated=AT, find=self.find, read=self.read,
                             facts=self.facts, releases=self.releases, now=NOW, default="main",
                             check=lambda cut, branch: True, hosted=self.hosted, repository=repository)


def by_row(doc: dict) -> dict[int, dict]:
    return {line["row"]: line for line in doc["lines"]}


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
    def test_a_plan_in_the_folder_the_table_does_not_name_is_no_member(self) -> None:
        repo = Repository({f"{FOLDER}/PH-9-stray.md": "# A stray plan\n", f"{FOLDER}/PH-1-lists.md": "# One\n"})
        doc = repo.build()
        self.assertNotIn("PH-9", [line["key"] for line in doc["lines"]])
        self.assertNotIn("PH-9", [key for key, _ in repo.asked])
        self.assertIsNone(program.program_of(f"{FOLDER}/PH-9-stray.md", "PH-9", {PLAN: ADMIN}))
        self.assertEqual(program.program_of(f"{FOLDER}/PH-1-lists.md", "PH-1", {PLAN: ADMIN}), PLAN)

    def test_a_key_whose_plan_sits_outside_the_folder_and_that_names_no_repository_is_no_member(self) -> None:
        text = table("| 1 | [PH-1](PH-1-lists.md): In | s | none |",
                     "| 2 | [PH-5](../elsewhere/PH-5.md): Outside | s | none |",
                     "| 3 | [PH-6](sub/PH-6.md): Below | s | none |",
                     "| 4 | [PH-7](https://example.com/PH-7.md): A link | s | none |")
        repo = Repository({"docs/plans/elsewhere/PH-5.md": "# Five\n", f"{FOLDER}/sub/PH-6.md": "# Six\n"})
        doc = repo.build(text)
        self.assertEqual([line["key"] for line in doc["lines"]], ["PH-1"])
        self.assertEqual([key for key, _ in repo.asked], ["PH-1"])
        self.assertEqual(doc["warnings"], [
            f"row 2 names PH-5 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`",
            f"row 3 names PH-6 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`",
            f"row 4 names PH-7 with a plan outside {FOLDER}/ and names no repository, so it is no member of this program: give its repository after its title, as `Title (repository)`"])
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
                                    "member": False, "found": {"source": "none"}, "state": "Proposed", "flags": [],
                                    "stops": None, "release": None, "waitingOn": None, "asks": None, "from": 3,
                                    "dashed": True})
        self.assertEqual((lines[1]["state"], lines[1]["found"], lines[1]["reviewAligned"]),
                         ("Ready", {"source": "plan"}, True))
        # A review record that ended without alignment leaves it Planning.
        self.assertEqual((lines[2]["state"], lines[2]["reviewAligned"]), ("Planning", False))
        # The plan file is absent from the tree: Proposed, whatever review record is left beside where it would be.
        self.assertEqual((lines[3]["state"], lines[3]["found"], lines[3]["planFile"], lines[3]["reviewAligned"]),
                         ("Proposed", {"source": "none"}, False, False))
        self.assertIn(("PH-3", None), repo.asked)
        # A finder that says "plan" for a plan the tree doesn't hold is read as finding nothing.
        repo.found["PH-3"] = {"source": "plan"}
        self.assertEqual(by_row(repo.build())[3]["found"], {"source": "none"})

    def test_a_record_or_archive_decides_the_state_and_a_preview_does_not(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-2-rest.review.json": ALIGNED, f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {"PH-1": {"source": "record", "path": "/r/PH-1/state"},
                           "PH-2": {"source": "preview", "path": "/w/plan-preview/two"},
                           "PH-3": {"source": "archive", "path": "/a/PH-3/latest/state"}})
        lines = by_row(repo.build())
        self.assertEqual(lines[1]["found"], {"source": "record", "path": "/r/PH-1/state"})
        self.assertEqual((lines[1]["state"], lines[1]["stops"]), ("Running", [0, 1]))
        self.assertEqual((lines[2]["found"]["source"], lines[2]["state"]), ("preview", "Ready"))
        self.assertEqual(lines[3]["found"], {"source": "archive", "path": "/a/PH-3/latest/state"})
        self.assertEqual(lines[3]["state"], "Running")  # an archived copy that never closed
        self.assertIsNone(lines[2]["stops"])
        # A record found for a key whose plan file is gone still decides it.
        repo.files.pop(f"{FOLDER}/PH-1-lists.md")
        self.assertEqual(by_row(repo.build())[1]["found"]["source"], "record")

    def test_a_member_s_release_reaches_its_line(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                          {"PH-1": {"source": "archive", "path": "/a/PH-1/latest/state"},
                           "PH-2": {"source": "archive", "path": "/a/PH-2/latest/state"}})
        closed = {"live": False, "closed": True, "finishMet": True, "needsYou": [], "lastEntry": AT,
                  "lastHeard": AT, "stops": [3, 3], "queued": False, "integration": None}
        repo.records = {"PH-1": closed, "PH-2": dict(closed)}
        repo.releases = {"PH-1": {"state": "In QA", "branch": "dev-alt-8", "waiting": True},
                         "PH-2": {"state": "On main", "branch": None, "waiting": False}}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual((lines[1]["state"], lines[1]["release"], lines[1]["flags"]),
                         ("In QA", {"state": "In QA", "branch": "dev-alt-8", "waiting": True}, ["Waiting"]))
        self.assertEqual((lines[2]["state"], lines[2]["release"]),
                         ("On main", {"state": "On main", "branch": None, "waiting": False}))
        self.assertEqual((doc["program"]["state"], doc["program"]["headline"]), ("Releasing", "2 lines closed; 1 in QA."))
        # A member with no release from its ship pull requests: no release, whatever its state.
        self.assertIsNone(lines[3]["release"])

    def test_a_closed_member_with_only_an_open_ship_pull_request_is_closed_and_waiting(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "archive", "path": "/a/PH-1/latest/state"}})
        repo.records = {"PH-1": {"live": False, "closed": True, "finishMet": True, "needsYou": [], "lastEntry": AT,
                                 "lastHeard": AT, "stops": [3, 3], "queued": False, "integration": None}}
        repo.releases = {"PH-1": {"state": None, "branch": None, "waiting": True}}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        line = by_row(doc)[1]
        self.assertEqual((line["state"], line["flags"], line["release"]),
                         ("Closed", ["Waiting"], {"state": None, "branch": None, "waiting": True}))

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

    def test_a_record_or_archive_that_cannot_be_read_is_a_delivery_under_way_and_out_of_date(self) -> None:
        """A member whose record or archive gives no facts is still a delivery under way: Running, out of date, with
        no stops counted, and the program Underway with the out-of-date note. Never read as a closed delivery."""
        text = table("| 1 | [PH-1](PH-1-lists.md): One | s | none |", "| 2 | [PH-2](PH-2-rest.md): Two | s | none |")
        repository = Repository(found={"PH-1": {"source": "record", "path": ".orchestration/state"},
                                       "PH-2": {"source": "archive", "path": "archives/PH-2/state"}})
        repository.facts = lambda key, found: None
        doc = repository.build(text)
        for row in (1, 2):
            with self.subTest(row=row):
                line = by_row(doc)[row]
                self.assertEqual((line["state"], line["flags"], line["stops"]), ("Running", ["Out of date"], [0, 0]))
        self.assertEqual(doc["program"]["state"], "Underway")
        self.assertEqual(doc["program"]["note"], "Lines 1 and 2 are out of date: nothing new from them for over an hour.")

    def test_the_document_is_what_the_contract_and_the_schema_name(self) -> None:
        doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build(STACKED)
        self.assertEqual(program.validate(copy.deepcopy(doc)), doc)
        self.assertEqual(doc["program"], {"name": "Stacked program", "plan": PLAN, "folder": "data-layer",
                                          "default": "main", "repository": None, "state": "Drafting",
                                          "headline": "Planning line 1.", "note": None})
        schema = json.loads(SCHEMA.read_text())
        self.assertEqual(schema["properties"]["schemaVersion"]["const"], program.SCHEMA_VERSION)
        line = schema["properties"]["lines"]["items"]
        self.assertEqual(set(line["required"]) | set(line["properties"]),
                         {key for entry in doc["lines"] for key in entry})
        self.assertEqual(line["properties"]["found"]["properties"]["source"]["enum"], list(program.SOURCES))
        self.assertEqual(line["properties"]["state"]["enum"], list(program.program_state.STATES))
        self.assertEqual(line["properties"]["flags"]["items"]["enum"], list(program.program_state.FLAGS))
        self.assertEqual(schema["properties"]["program"]["properties"]["state"]["enum"],
                         list(program.program_state.PROGRAM_STATES))


def facts(**given) -> dict:
    """A record's facts as the sheet reads them: a delivery under way, heard from now, unless `given` says otherwise."""
    return {"live": False, "closed": False, "finishMet": True, "needsYou": [], "lastEntry": AT, "lastHeard": AT,
            "stops": [1, 3], "queued": False, "integration": None, "waitingOn": [], **given}


class CrossRepositoryTests(unittest.TestCase):
    def repository(self) -> Repository:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"},
                          {"PH-1": {"source": "record", "path": "/r/PH-1/state"}})
        repo.copies = {"PH-12": {"source": "hosted", "path": "/hub/members/PH-12"}}
        repo.records = {"PH-1": facts(live=True), "PH-12": facts(stops=[2, 5], waitingOn=["lead"])}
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
        self.assertEqual([line["key"] for line in doc["lines"]], ["PH-1", "PH-7"])
        # Only a link to a file in a forge's repository names it: every other link is a real problem.
        self.assertEqual([warning.split(" with ")[0] for warning in doc["warnings"]], [
            "row 2 names PH-5", "row 3 names PH-6", "row 5 names ACME-2", "row 6 names PH-8", "row 7 names PH-9",
            "row 8 names PH-10", "row 9 names PH-11", "row 10 names PH-12"])

    def test_members_from_other_repositories_are_lines_read_from_their_hosted_page_or_plan_side(self) -> None:
        repo = self.repository()
        doc = repo.build(CROSS, repository="admin")
        program.validate(copy.deepcopy(doc))
        self.assertEqual(doc["warnings"], [])
        self.assertEqual(doc["program"]["repository"], "admin")
        lines = by_row(doc)
        self.assertEqual({n: (line["member"], line["found"], line["state"], line["repository"], line["hosted"])
                          for n, line in lines.items()}, {
            1: (True, {"source": "record", "path": "/r/PH-1/state"}, "Running", None, None),
            2: (True, {"source": "plan"}, "Planning", "billing", None),
            3: (True, {"source": "hosted", "path": "/hub/members/PH-12"}, "Running", "payroll", HOSTED),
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
        refused(lambda d: line(d, 2).update(repository=None), "$.lines[1].plan")
        refused(lambda d: line(d, 2).update(repository="not a name"), "$.lines[1].repository")
        refused(lambda d: line(d, 1).update(hosted=HOSTED), "$.lines[0].hosted: only a member from another")
        refused(lambda d: line(d, 3).update(hosted="https://views.example/p/" + "a" * 64), "$.lines[2].hosted")
        refused(lambda d: line(d, 3).update(hosted=None), "$.lines[2].found: a hosted copy needs")
        refused(lambda d: line(d, 2).update(found={"source": "record", "path": "/r"}), "$.lines[1].found")
        refused(lambda d: line(d, 2).update(reviewAligned=True), "$.lines[1].reviewAligned")
        refused(lambda d: line(d, 1).update(found={"source": "hosted", "path": "/h"}), "$.lines[0].found")
        refused(lambda d: line(d, 6).update(hosted=HOSTED), "$.lines[5]: a row without a key")
        refused(lambda d: line(d, 1).update(group=" padded "), "$.lines[0].group")
        refused(lambda d: line(d, 1).update(waitingOn=["lead"]), "$.lines[0].waitingOn: names who a line flagged")
        refused(lambda d: line(d, 3).update(waitingOn="lead"), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(waitingOn=["lead", "lead"]), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(waitingOn=[]), "$.lines[2].waitingOn: must be null or whom")
        refused(lambda d: line(d, 3).update(flags=5), "$.lines[2].waitingOn: names who a line flagged")
        refused(lambda d: line(d, 1).update(asks="Approve", flags=5), "$.lines[0].asks: says what a line flagged")
        refused(lambda d: line(d, 1).update(asks="Approve"), "$.lines[0].asks: says what a line flagged")
        refused(lambda d: d["program"].update(repository="two words"), "$.program.repository")
        # A document an earlier build wrote, without the members added since, still reads.
        earlier = copy.deepcopy(Repository({f"{FOLDER}/PH-1-lists.md": "# One\n"}).build())
        earlier["program"].pop("repository")
        for entry in earlier["lines"]:
            for name in ("repository", "hosted", "group", "waitingOn", "asks"):
                entry.pop(name)
        program.validate(earlier)


class WaitsAndAsksTests(unittest.TestCase):
    def test_a_held_lane_flags_its_line_waiting_on_whom_and_a_needs_you_item_is_what_it_asks(self) -> None:
        repo = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n",
                           f"{FOLDER}/PH-3-infinite.md": "# Three\n"},
                          {key: {"source": "record", "path": f"/r/{key}"} for key in ("PH-1", "PH-2", "PH-3")})
        repo.records = {"PH-1": facts(waitingOn=["lead", "PH-77"]), "PH-2": facts(needsYou=["Approve the base merge"]),
                        "PH-3": facts(queued=True)}
        doc = repo.build()
        program.validate(copy.deepcopy(doc))
        lines = by_row(doc)
        self.assertEqual({n: (line["flags"], line["waitingOn"], line["asks"]) for n, line in lines.items() if n < 4}, {
            1: (["Waiting"], ["lead", "PH-77"], None), 2: (["Needs you"], None, "Approve the base merge"),
            3: (["Waiting"], None, None)})
        repo.records["PH-1"] = facts(closed=True, stops=[3, 3])
        repo.releases = {"PH-1": {"state": None, "branch": None, "waiting": True}}
        self.assertEqual(by_row(repo.build())[1]["waitingOn"], ["its ship pull request"])

    def test_a_record_holds_lanes_blocked_or_waiting_on_someone_not_a_story_of_its_own_each_named_once(self) -> None:
        def held(*lanes, closed=False):
            state = {"planned": [{"subject": "PH-9", "stage": "planned"}], "queue": [], "lanes": list(lanes)}
            journal = [{"kind": "delivery.closed", "at": AT}] if closed else []
            return program.program_state.record_facts(state, journal, None, live=True)["waitingOn"]
        self.assertEqual(held({"id": "l1", "state": "waiting", "waitingOn": "PH-9"}), [])
        self.assertEqual(held({"id": "l1", "state": "waiting", "waitingOn": "PH-9"},
                              {"id": "l2", "state": "blocked", "waitingOn": "lead"},
                              {"id": "l3", "state": "waiting", "waitingOn": " Reviewer  A "},
                              {"id": "l4", "state": "blocked", "waitingOn": "lead"}), ["lead", "Reviewer A"])
        self.assertEqual(held({"id": "l1", "state": "blocked", "waitingOn": None}), ["a blocker"])
        self.assertEqual(held({"id": "l1", "state": "working", "waitingOn": "lead"}), [])
        self.assertEqual(held({"id": "l1", "state": "blocked", "waitingOn": "lead"}, closed=True), [])


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = Repository({f"{FOLDER}/PH-1-lists.md": "# One\n", f"{FOLDER}/PH-2-rest.md": "# Two\n"},
                              {"PH-2": {"source": "record", "path": "/r/PH-2/state"}}).build()

    def refused(self, change, said: str) -> None:
        doc = copy.deepcopy(self.doc)
        change(doc)
        with self.assertRaises(program.ProgramError) as caught:
            program.validate(doc)
        self.assertIn(said, str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))

    def test_it_refuses_what_the_hub_cannot_trust_without_echoing_a_value(self) -> None:
        def line(n):
            return lambda doc: doc["lines"][n - 1]
        cases = [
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
            (lambda d: line(2)(d).update(state="Ready"), "$.lines[1].state: a record, an archive or a hosted copy decides"),
            (lambda d: line(1)(d).update(state="Running"), "$.lines[0].state: a record, an archive or a hosted copy decides"),
            (lambda d: line(1)(d).update(stops=[0, 1]), "$.lines[0].state: a record, an archive or a hosted copy decides"),
            (lambda d: line(2)(d).update(stops=[2, 1]), "$.lines[1].stops"),
            (lambda d: line(1)(d).pop("state"), "$.lines[0]: is missing state"),
            (lambda d: line(2)(d).update(flags=["Waiting", "Needs you"]), "$.lines[1].flags: must list"),
            (lambda d: line(1)(d).update(flags=["Quiet"]), "$.lines[0].flags: Quiet and Out of date"),
            (lambda d: line(2)(d).update(flags=[SECRET]), "$.lines[1].flags"),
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
            (lambda d: line(2)(d).update(release={"state": None, "branch": None, "waiting": True}),
             "$.lines[1].flags: an open ship pull request"),
            (lambda d: line(4)(d).update(release={"state": None, "branch": None, "waiting": False}),
             "$.lines[3]: a row without a key"),
            (lambda d: d["program"].update(state=SECRET), "$.program.state"),
            (lambda d: d["program"].update(note=""), "$.program.note"),
            (lambda d: line(4)(d).update(member=True), "$.lines[3]: a row without a key"),
            (lambda d: line(1)(d).update(dependsOn=[9]), "$.lines[0].dependsOn"),
            (lambda d: line(3)(d).update(found={"source": "preview", "path": "/p"}), "$.lines[2].found"),
            (lambda d: d["warnings"].append(""), "$.warnings[0]"),
        ]
        for change, said in cases:
            with self.subTest(said=said):
                self.refused(change, said)


if __name__ == "__main__":
    unittest.main()
