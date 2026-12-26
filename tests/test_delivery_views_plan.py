"""The plan chapter's input, `delivery-plan/1`: its schema, its validator and `check-plan`.

Any producer writes `<state directory>/plan.json`; the view reads nothing else about the plan. The validator refuses a
file it can't trust, naming the key path and never echoing a value from the file.
"""

from __future__ import annotations

import contextlib
import copy
import http.client
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_skills
from tests.quiet_git import quieten


# The product under test: this repository, or the extracted release candidate that qualification puts first.
PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
COMMON = PRODUCT_ROOT / "skills/delivery-views/scripts/views_common.py"
SCHEMA = PRODUCT_ROOT / "skills/delivery-views/references/delivery-plan.schema.json"

_spec = importlib.util.spec_from_file_location("views_common", COMMON)
views = importlib.util.module_from_spec(_spec)
sys.modules["views_common"] = views
_spec.loader.exec_module(views)

HEAD = "a" * 40
# A value no message may echo: each refusal case plants it where the file is wrong.
SECRET = "SENTINEL-not-to-be-echoed"


def plan() -> dict:
    """A valid plan: two units, one removed, one record kind and one producer kind, every optional part present."""
    units = [
        {"subject": "FX-2", "label": "S1", "title": "Show the greeting",
         "criteria": [{"id": "AC1", "text": "The page shows the greeting."},
                      {"id": "AC2", "text": "The greeting survives a reload."}],
         "proofs": ["review", "merged", "in-app"]},
        {"subject": "FX-3", "title": "Drop the banner", "removed": True,
         "criteria": [{"id": "AC3", "text": "No banner."}], "proofs": ["review"]},
    ]
    finish = [{"id": "acs", "label": "Criteria", "text": "Every criterion is proven", "at": "2026-10-30T10:00:00Z",
               "covers": {"criteria": "all", "proofs": ["review", "merged"]}},
              {"id": "evidence", "label": "Evidence", "text": "The in-app checks pass", "at": "2026-10-30T10:00:00Z",
               "covers": {"criteria": [], "proofs": ["in-app"]}}]
    return {
        "schemaVersion": "delivery-plan/1",
        "updated": "2026-10-30T12:00:00.123Z",
        "outcome": {"summary": "A greeting on the front page.", "text": "The front page greets every visitor."},
        "requiredLenses": ["lens.outcome-correctness", "lens.adversarial-testing"],
        "proofKinds": [{"id": "review", "label": "Review", "source": "record"},
                       {"id": "merged", "label": "Merged", "source": "record"},
                       {"id": "in-app", "label": "In-app", "source": "producer"}],
        "units": units,
        "finish": finish,
        "approved": {"at": "2026-10-30T09:00:00Z", "review": "docs/plans/fx.review.json",
                     "snapshot": {"units": copy.deepcopy(units[:1]), "finish": copy.deepcopy(finish[:1])}},
        "changes": [
            {"id": "c1", "at": "2026-10-30T11:00:00Z", "kind": "relaxed", "subjects": ["FX-2"], "criteria": ["AC2"],
             "by": "the operator", "why": "A reload is enough.", "before": "The greeting survives a restart.",
             "after": "The greeting survives a reload.", "ref": "https://tracker.test/FX-2"},
            {"id": "c2", "at": "2026-10-30T11:30:00Z", "kind": "finish", "subjects": [], "by": "unrecorded",
             "title": "Evidence line", "source": "plan-changes.jsonl",
             "before": {"criteria": "all", "proofs": []}, "after": {"criteria": [], "proofs": ["in-app"]}},
        ],
        "evidence": {"FX-2": {"in-app": {"state": "waived", "head": HEAD, "at": "2026-10-30T11:45:00Z",
                                         "reason": "No data in the fixture.", "items": ["needs-loaded"]}}},
        "approvals": [{"text": "The release", "state": "waiting", "who": "the operator"},
                      {"text": "The plan", "state": "done"}],
        "outOfScope": ["Editing the plan from the page."],
    }


def refusal(value: object) -> str:
    try:
        views.validate_plan(value)
    except views.ConfigError as error:
        return str(error)
    raise AssertionError("the plan was accepted")


class PlanContractTests(unittest.TestCase):
    def test_legacy_outcomes_can_be_read_without_weakening_the_written_plan_contract(self):
        from tests.delivery_views_fixtures import render

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            for prefix in ("", "approved.snapshot."):
                for key, limit in (("label", 200), ("text", 600)):
                    document = plan()
                    source = document["approved"]["snapshot"] if prefix else document
                    field = f"{prefix}finish[0].{key}"
                    del source["finish"][0][key]
                    old = json.dumps(document)
                    path.write_text(old)
                    self.assertEqual(refusal(document), field + ": is required")
                    self.assertEqual(render.read_plan_block(path.parent)["plan"], document)
                    self.assertEqual(path.read_text(), old)
                    for invalid in (7, "a" * (limit + 1)):
                        source["finish"][0][key] = invalid
                        path.write_text(json.dumps(document))
                        self.assertIn(field, render.read_plan_block(path.parent)["unreadable"])
            document = plan()
            document["finish"][0]["extra"] = SECRET
            path.write_text(json.dumps(document))
            self.assertIn("unreadable", render.read_plan_block(path.parent))

    def test_a_valid_plan_is_accepted_whole(self) -> None:
        document = plan()
        self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
        # The optional parts may be left out.
        for key in ("approvals", "outOfScope"):
            del document[key]
        del document["units"][0]["label"]
        self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)

    def test_each_refusal_names_its_key_path_and_echoes_no_value(self) -> None:
        def change(edit):
            document = plan()
            edit(document)
            return document

        def overlong(document):
            document["units"][0]["criteria"][1]["text"] = SECRET + "x" * 600

        def done_without_head(document):
            entry = document["evidence"]["FX-2"]["in-app"]
            entry["state"] = "done"
            del entry["head"], entry["reason"]

        def over_count(document):
            document["changes"] = [{**document["changes"][0], "id": f"c{i}", "why": SECRET} for i in range(501)]

        cases = {
            "an unknown key": (lambda d: d["units"][0].update({SECRET: 1}), "units[0]: holds an unknown key"),
            "an unknown top-level key": (lambda d: d.update({SECRET: 1}), "(top level): holds an unknown key"),
            "an overlong text": (overlong, "units[0].criteria[1].text"),
            "an overlong outcome": (lambda d: d["outcome"].update(text=SECRET * 100), "outcome.text"),
            "an over-count list": (over_count, "changes"),
            "a duplicate criterion id": (lambda d: d["units"][1]["criteria"][0].update(id="AC1"),
                                         "units[1].criteria[0].id"),
            "an unknown record kind": (lambda d: d["proofKinds"].append(
                {"id": "deployed", "label": SECRET, "source": "record"}), "proofKinds[3].id"),
            "an unknown source": (lambda d: d["proofKinds"][2].update(source=SECRET), "proofKinds[2].source"),
            "a covers naming an unknown criterion": (lambda d: d["finish"][1]["covers"].update(
                criteria=["AC1", "AC9"]), "finish[1].covers.criteria[1]"),
            "a done entry without head": (done_without_head, "evidence.FX-2.in-app.head"),
            "a waived entry without reason": (lambda d: d["evidence"]["FX-2"]["in-app"].pop("reason"),
                                              "evidence.FX-2.in-app.reason"),
            "an evidence kind no unit owes": (lambda d: d["evidence"]["FX-2"].update(
                {"review": {"state": "done", "head": HEAD}}), "evidence.FX-2: names a kind"),
            "a proof owed of an undeclared kind": (lambda d: d["units"][0]["proofs"].append("clip"),
                                                   "units[0].proofs[3]"),
            "an owed proof that isn't text": (lambda d: d["units"][0]["proofs"].append({SECRET: 1}),
                                              "units[0].proofs[3]"),
            "a covered proof that isn't text": (lambda d: d["finish"][0]["covers"]["proofs"].append([SECRET]),
                                                "finish[0].covers.proofs[2]"),
            "a snapshot proof that isn't text": (lambda d: d["approved"]["snapshot"]["units"][0]["proofs"].append(
                [SECRET]), "approved.snapshot.units[0].proofs[3]"),
            "a missing required key": (lambda d: d["units"][0].pop("proofs"), "units[0].proofs: is required"),
            "a waived entry without head": (lambda d: d["evidence"]["FX-2"]["in-app"].pop("head"),
                                            "evidence.FX-2.in-app.head"),
            "a producer kind the unit doesn't owe": (lambda d: d["evidence"].update(
                {"FX-3": {"in-app": {"state": "todo"}}}), "evidence.FX-3: names a kind"),
            "a covered proof of an undeclared kind": (lambda d: d["finish"][0]["covers"].update(proofs=["clip"]),
                                                      "finish[0].covers.proofs[0]"),
            "a duplicate unit subject": (lambda d: d["units"][1].update(subject="FX-2"), "units[1].subject"),
            "a duplicate proof kind": (lambda d: d["proofKinds"].append(dict(d["proofKinds"][2])), "proofKinds[3].id"),
            "a duplicate change id": (lambda d: d["changes"][1].update(id="c1"), "changes[1].id"),
            "a duplicate owed proof": (lambda d: d["units"][0]["proofs"].append("review"), "units[0].proofs:"),
            "a malformed id": (lambda d: d["units"][0]["criteria"][0].update(id="AC 1"), "units[0].criteria[0].id"),
            "an unknown change kind": (lambda d: d["changes"][0].update(kind=SECRET), "changes[0].kind"),
            "a malformed time": (lambda d: d.update(updated=SECRET), "updated"),
            "a head that isn't a commit": (lambda d: d["evidence"]["FX-2"]["in-app"].update(head=SECRET),
                                           "evidence.FX-2.in-app.head"),
            "a control character": (lambda d: d["outOfScope"].append(SECRET + "\u0007"), "outOfScope[1]"),
            "a duplicate finish line": (lambda d: d["finish"][1].update(id="acs"), "finish[1].id"),
            "an evidence subject that isn't a unit": (lambda d: d["evidence"].update(
                {SECRET: d["evidence"]["FX-2"]}), "evidence: names a subject"),
            "a wrong schema version": (lambda d: d.update(schemaVersion=SECRET), "schemaVersion"),
            "a snapshot covers naming an unknown criterion": (lambda d: d["approved"]["snapshot"]["finish"][0][
                "covers"].update(criteria=["AC3"]), "approved.snapshot.finish[0].covers.criteria[0]"),
        }
        for name, (edit, path) in cases.items():
            with self.subTest(case=name):
                message = refusal(change(edit))
                self.assertTrue(message.startswith(path), message)
                self.assertNotIn(SECRET, message)
                self.assertNotIn("SENTINEL", message)

    def test_a_file_over_one_mebibyte_is_refused_unread(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            path.write_text(json.dumps(plan()))
            self.assertEqual(views.read_plan(path), plan())
            exact = json.dumps(plan()).encode()
            path.write_bytes(exact + b" " * (views.PLAN_LIMIT_BYTES - len(exact)))
            self.assertEqual(path.stat().st_size, views.PLAN_LIMIT_BYTES)
            self.assertEqual(views.read_plan(path), plan())
            path.write_bytes(b"{" + b" " * views.PLAN_LIMIT_BYTES + b"}")
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(path)
            self.assertIn("over the 1 MiB", str(refused.exception))
            # Refused by its size, before anything is parsed.
            path.write_bytes(b"x" * (views.PLAN_LIMIT_BYTES + 1))
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(path)
            self.assertIn("over the 1 MiB", str(refused.exception))
            path.write_text("[" * 200_000)
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(path)
            self.assertIn("nests too deeply", str(refused.exception))
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(Path(folder))
            self.assertIn("couldn't be read", str(refused.exception))
            # A path under a regular file fails at stat, before anything is read. Windows calls it not found.
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(path / "plan.json")
            self.assertIn("doesn't exist" if os.name == "nt" else "couldn't be read", str(refused.exception))
            path.write_text("{not json " + SECRET)
            with self.assertRaises(views.ConfigError) as refused:
                views.read_plan(path)
            self.assertNotIn(SECRET, str(refused.exception))
        self.assertEqual(views.PLAN_LIMIT_BYTES, 1024 * 1024)

    def test_the_caps_are_the_contracts(self) -> None:
        self.assertEqual((views.PLAN_OUTCOME_TEXT, views.PLAN_TEXT, views.PLAN_LABEL), (2000, 600, 200))
        self.assertEqual((views.PLAN_UNITS, views.PLAN_CRITERIA, views.PLAN_CHANGES, views.PLAN_FINISH),
                         (200, 1000, 500, 30))
        self.assertEqual(views.PLAN_RECORD_KINDS, ("handed", "merged", "review"))
        # Each cap holds at its limit and refuses one past it.
        document = plan()
        document["outcome"]["text"] = "x" * 2000
        document["units"][0]["criteria"][0]["text"] = "x" * 600
        document["units"][0]["label"] = "x" * 200
        views.validate_plan(document)
        many = plan()
        many["units"] = [{"subject": f"S-{i}", "title": "t", "criteria": [{"id": f"C{i}-{j}", "text": "t"}
                                                                          for j in range(5)], "proofs": ["review"]}
                         for i in range(200)]
        many["evidence"] = {}
        views.validate_plan(many)
        many["units"].append({"subject": "S-x", "title": "t", "criteria": [], "proofs": []})
        self.assertTrue(refusal(many).startswith("units:"))
        for edit, path in (
                (lambda d: d.update(finish=[{**d["finish"][0], "id": f"f{i}"} for i in range(31)]), "finish:"),
                (lambda d: d["units"][0].update(label="x" * 201), "units[0].label"),
                (lambda d: d["units"][0]["criteria"][0].update(text="x" * 601), "units[0].criteria[0].text"),
                (lambda d: d["outcome"].update(text="x" * 2001), "outcome.text")):
            document = plan()
            edit(document)
            self.assertTrue(refusal(document).startswith(path), refusal(document))
        criteria = plan()
        criteria["units"] = [{"subject": f"S-{i}", "title": "t", "criteria": [{"id": f"C{i}-{j}", "text": "t"}
                                                                              for j in range(6)], "proofs": []}
                             for i in range(167)]
        criteria["evidence"] = {}
        self.assertIn("criteria", refusal(criteria))

    def test_a_skipped_close_out_is_optional_and_its_shape_is_held(self) -> None:
        import jsonschema

        skipped = {"fullHealth": "skipped", "posture": "focused", "source": "origin/main", "reason": "The gate is off."}
        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        document = {**plan(), "closeOut": skipped}
        self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
        self.assertEqual(list(validator.iter_errors(document)), [])
        refused = {
            "not an object": "skipped",
            "a pass": {**skipped, "fullHealth": "passed"},
            "a skip under gate": {**skipped, "posture": "gate"},
            "no source": {key: value for key, value in skipped.items() if key != "source"},
            "no reason": {key: value for key, value in skipped.items() if key != "reason"},
            "an empty reason": {**skipped, "reason": ""},
            "a long reason": {**skipped, "reason": "x" * 601},
            "a long source": {**skipped, "source": "x" * 201},
            "an extra member": {**skipped, "extra": 1},
        }
        for name, value in refused.items():
            with self.subTest(case=name):
                candidate = {**plan(), "closeOut": value}
                with self.assertRaisesRegex(views.ConfigError, r"^closeOut"):
                    views.validate_plan(candidate)
                self.assertTrue(list(validator.iter_errors(candidate)), name)

    def test_the_plans_decisions_and_superseded_parts_are_optional_and_their_shape_is_held(self) -> None:
        import jsonschema

        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        decisions = [{"n": 1, "head": "What counts as code"},
                     {"n": 7, "head": "The halving", "body": ["At least halved.", {"items": ["Or you accept it."]}], "kept": True,
                      "said": ["Halved.", {"items": ["No other way."]}], "was": 6, "keptSince": True},
                     {"n": 8, "head": "Added since", "added": "2026-12-25"}, {"n": 9, "head": "Undated", "added": True}]
        superseded = [{"heading": "Sensors"}, {"heading": "Approval handoffs", "text": "You decide these.", "decisions": [7]}]
        held = {**plan(), "decisions": decisions, "superseded": [*superseded, {"heading": "New", "added": True}],
                "removedDecisions": [{"n": 7, "head": "Dropped", "body": ["Gone."], "kept": False}], "wordsFrom": "current"}
        full = {**plan(), "decisions": [{"n": n, "head": "h" * 600} for n in range(1, 101)],
                "superseded": [{"heading": f"H{n}", "text": "t" * 600} for n in range(100)]}
        for document in (held, full, {**plan(), "decisions": [], "superseded": []}):
            self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
            self.assertEqual(list(validator.iter_errors(document)), [])
        one, part = decisions[0], superseded[1]
        # Each refusal, and whether the schema can say it too: that a number or heading comes once is the validator's.
        refused = {
            "decisions[0].n: must be a whole number from 1": ({"decisions": [{**one, "n": 0}]}, True),
            "decisions[0].n: must be a whole number from 1 ": ({"decisions": [{**one, "n": True}]}, True),
            "decisions[0].n: is required": ({"decisions": [{"head": "h"}]}, True),
            "decisions[0].head: is required": ({"decisions": [{"n": 1}]}, True),
            "decisions[1].n: repeats a decision's number": ({"decisions": [one, one]}, False),
            "decisions[0]: holds an unknown key": ({"decisions": [{**one, SECRET: 1}]}, True),
            "decisions[0].kept: must be true or false": ({"decisions": [{**one, "kept": "yes"}]}, True),
            "decisions[0].body: must hold at least one block": ({"decisions": [{**one, "body": []}]}, True),
            "decisions: holds 101 entries, over the cap of 100": (
                {"decisions": [{"n": n, "head": "h"} for n in range(1, 102)]}, True),
            "decisions[0].said[1].items: must hold at least one item": (
                {"decisions": [{**one, "said": ["Halved.", {"items": []}]}]}, True),
            "decisions[0].said: holds 21 entries, over the cap of 20": ({"decisions": [{**one, "said": ["p"] * 21}]}, True),
            "decisions[0].said: must hold at least one block": ({"decisions": [{**one, "said": []}]}, True),
            "decisions[0].was: must be a whole number from 1": ({"decisions": [{**one, "was": 0}]}, True),
            "decisions[0].added: must be true or a day such as 2026-12-25": ({"decisions": [{**one, "added": "soon"}]}, True),
            "superseded[0].added: must be true or a day such as 2026-12-25": ({"superseded": [{"heading": "S", "added": False}]}, True),
            "decisions[0].keptSince: must be true or false": ({"decisions": [{**one, "keptSince": 1}]}, True),
            "removedDecisions[0]: holds an unknown key": ({"removedDecisions": [{**one, "said": ["p"]}]}, True),
            "wordsFrom: must be current": ({"wordsFrom": "approved"}, True),
            "superseded[0].heading: is required": ({"superseded": [{"text": "t"}]}, True),
            "superseded[1].heading: repeats a heading": ({"superseded": [part, {"heading": part["heading"]}]}, False),
            "superseded[0].text: holds 601 characters, over the cap of 600": ({"superseded": [{**part, "text": "t" * 601}]}, True),
            "superseded[0].decisions[1]: repeats a decision's number": ({"superseded": [{**part, "decisions": [7, 7]}]}, True),
            "superseded[0].decisions[0]: must be a whole number from 1": ({"superseded": [{**part, "decisions": ["7"]}]}, True),
            "superseded[0]: holds an unknown key": ({"superseded": [{**part, SECRET: 1}]}, True),
        }
        for message, (members, said) in refused.items():
            with self.subTest(message=message):
                document = {**plan(), **members}
                self.assertEqual(refusal(document), message.strip())
                self.assertEqual(bool(list(validator.iter_errors(document))), said)

    def test_the_schema_names_the_validators_fields(self) -> None:
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(schema["$id"], "https://agent-skills.dev/schemas/delivery-plan/1")
        self.assertEqual(schema["properties"]["schemaVersion"], {"const": "delivery-plan/1"})
        self.assertEqual(set(schema["properties"]), set(views.PLAN_KEYS))
        self.assertEqual(set(schema["required"]), set(views.PLAN_REQUIRED))
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(schema["$defs"]["proofKind"]["properties"]["source"]["enum"], ["record", "producer"])
        self.assertEqual(schema["$defs"]["change"]["properties"]["kind"]["enum"],
                         ["added", "removed", "relaxed", "changed", "finish"])
        self.assertEqual(schema["$defs"]["evidenceEntry"]["properties"]["state"]["enum"], ["done", "todo", "waived"])

    def test_a_change_that_names_no_story_is_accepted_whole(self) -> None:
        """The move of a delivery onto its own integration base is a `changed` change of the plan naming no story, with
        its base before and after and the lead's reason: the contract and the schema take it as it is written."""
        import jsonschema

        document = plan()
        document["changes"].append({"id": "c3", "at": "2026-10-30T11:40:00Z", "kind": "changed", "subjects": [],
                                    "by": "lead", "why": "Another delivery's landings keep stopping ours.",
                                    "source": "lead-sync", "before": "lands on main",
                                    "after": "lands on integrate/one, its own integration base, reviewed into main at "
                                             "close-out"})
        self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        self.assertEqual(list(validator.iter_errors(document)), [])

    def test_the_schema_accepts_the_plan_and_refuses_what_it_can_express(self) -> None:
        import jsonschema

        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        jsonschema.Draft202012Validator.check_schema(validator.schema)
        self.assertEqual(list(validator.iter_errors(plan())), [])
        refused = {
            "an unknown nested key": lambda d: d["outcome"].update(extra=1),
            "an unknown top-level key": lambda d: d.update(extra=1),
            "an overlong summary": lambda d: d["outcome"].update(summary="x" * 601),
            "an overlong outcome": lambda d: d["outcome"].update(text="x" * 2001),
            "an overlong label": lambda d: d["units"][0].update(label="x" * 201),
            "31 finish lines": lambda d: d.update(finish=[{**d["finish"][0], "id": f"f{i}"} for i in range(31)]),
            "101 required lenses": lambda d: d.update(requiredLenses=[f"lens.{i}" for i in range(101)]),
            "an unknown change kind": lambda d: d["changes"][0].update(kind="moved"),
            "an unknown evidence state": lambda d: d["evidence"]["FX-2"]["in-app"].update(state="maybe"),
            "a malformed id": lambda d: d["units"][0]["criteria"][0].update(id="AC 1"),
        }
        for name, edit in refused.items():
            with self.subTest(case=name):
                document = plan()
                edit(document)
                self.assertTrue(list(validator.iter_errors(document)), name)
                self.assertRaises(views.ConfigError, views.validate_plan, document)

    def test_check_plan_passes_a_valid_file_and_fails_with_the_same_messages(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"
            path.write_text(json.dumps(plan()))
            done = subprocess.run([sys.executable, "-B", str(COMMON), "check-plan", str(path)], text=True,
                                  capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout), {"ok": True, "plan": str(path), "units": 2, "criteria": 3})
            broken = plan()
            broken["finish"][1]["covers"]["criteria"] = ["AC9"]
            path.write_text(json.dumps(broken))
            done = subprocess.run([sys.executable, "-B", str(COMMON), "check-plan", str(path)], text=True,
                                  capture_output=True)
            self.assertEqual(done.returncode, 2)
            self.assertEqual(done.stdout, "")
            self.assertEqual(done.stderr, f"delivery-views: {refusal(broken)}\n")
            done = subprocess.run([sys.executable, "-B", str(COMMON), "check-plan", str(Path(folder) / "none.json")],
                                  text=True, capture_output=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn("doesn't exist", done.stderr)
            # A file the validator can't even walk is still a message, never a traceback.
            for content in (json.dumps({**plan(), "units": [{**plan()["units"][0], "proofs": [{}]}]}), "[" * 200_000):
                path.write_text(content)
                done = subprocess.run([sys.executable, "-B", str(COMMON), "check-plan", str(path)], text=True,
                                      capture_output=True)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertNotIn("Traceback", done.stderr)


LENSES = ["lens.outcome-correctness", "lens.adversarial-testing"]
FIX = "b" * 40


def review_entry(number: int, verdicts: dict, *, raised: list | None = None, settled: list | None = None,
                 findings: dict | None = None, **extra) -> dict:
    """One `planReview.rounds` entry, as the projection writes it."""
    return {"round": number, "candidateRef": f"{number:040x}", "at": "2026-10-30T10:00:00Z",
            "outcome": "approve" if all(v == "approve" for v in verdicts.values()) else "changes",
            "verdicts": verdicts, "findings": findings or {"P0": 0, "P1": 0, "P2": 0, "P3": 0},
            "raised": raised or [], "settled": settled or [], **extra}


def plan_review() -> dict:
    """Three rounds to alignment: round 1 raises two findings, round 2 fixes one and raises one, round 3 closes both."""
    changes = {"lens.outcome-correctness": "changes", "lens.adversarial-testing": "approve"}
    approve = {lens: "approve" for lens in LENSES}
    return {
        "lenses": list(LENSES),
        "state": "aligned",
        "rounds": [
            review_entry(1, changes, findings={"P0": 0, "P1": 2, "P2": 0, "P3": 0}, raised=[
                {"id": "oc-r1-1", "lens": "lens.outcome-correctness", "severity": "P1",
                 "summary": "The fold has no shape.", "state": "resolved"},
                {"id": "oc-r1-2", "lens": "lens.outcome-correctness", "severity": "P1",
                 "summary": "The cap conflicts.", "state": "resolved"}]),
            review_entry(2, changes, findings={"P0": 0, "P1": 1, "P2": 0, "P3": 0}, raised=[
                {"id": "oc-r2-1", "lens": "lens.outcome-correctness", "severity": "P1",
                 "summary": "A round is off by one.", "state": "resolved"}], settled=[
                {"id": "oc-r1-1", "lens": "lens.outcome-correctness", "state": "fixed", "fixCommit": FIX,
                 "resolution": "C2 gives the fold its shape."},
                {"id": "oc-r1-2", "lens": "lens.outcome-correctness", "state": "dropped", "fixCommit": None,
                 "resolution": "Not a conflict after all."}]),
            review_entry(3, approve, settled=[
                {"id": "oc-r2-1", "lens": "lens.outcome-correctness", "state": "fixed", "fixCommit": "c" * 40,
                 "resolution": "Scenario 6 reads rounds 2 to 10."}],
                clipped={"findings": 0, "closures": 0, "texts": False}),
        ],
    }


def folded_review() -> dict:
    """Round 1, one fold over rounds 2 to 4, then round 5: the shape C4a's first step writes."""
    changes = {"lens.outcome-correctness": "changes", "lens.adversarial-testing": "approve"}
    review = plan_review()
    review["state"] = "open"
    review["rounds"] = [
        review_entry(1, changes, findings={"P0": 0, "P1": 1, "P2": 0, "P3": 0}),
        review_entry(4, changes, fromRound=2, findings={"P0": 0, "P1": 3, "P2": 1, "P3": 0},
                     clipped={"findings": 4, "closures": 3, "texts": False}),
        review_entry(5, changes, findings={"P0": 0, "P1": 1, "P2": 0, "P3": 0}),
    ]
    return review


def with_review(review: dict) -> dict:
    document = plan()
    document["planReview"] = review
    return document


class PlanReviewContractTests(unittest.TestCase):
    """C2 and C3: the optional `planReview`, and `id` and `blocking` on approvals."""

    def test_a_plan_review_and_marked_approvals_are_accepted_whole(self) -> None:
        for review in (plan_review(), folded_review()):
            document = with_review(review)
            document["approvals"] = [{"id": "approval-1", "text": "The release", "state": "waiting", "blocking": True},
                                     {"id": "approval-2", "text": "The plan", "state": "done", "blocking": False},
                                     {"id": "approval-3", "text": "The terms", "state": "waiting", "gates": "merge",
                                      "stories": ["WORK-1", "WORK-2"]},
                                     {"id": "approval-4", "text": "Every merge", "state": "waiting", "gates": "merge"},
                                     {"text": "By hand", "state": "waiting"}]
            self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
        ended = plan_review()
        ended["state"], ended["endedReason"] = "ended", "The operator stopped it: the findings stopped converging."
        views.validate_plan(with_review(ended))
        # A review still open after an amendment: the last round has a lens asking for changes.
        reopened = plan_review()
        reopened["state"] = "open"
        reopened["rounds"].pop()
        views.validate_plan(with_review(reopened))
        # An unavailable verdict keeps a review open; `at` and `outcome` may be null.
        unavailable = plan_review()
        unavailable["state"] = "open"
        unavailable["rounds"][-1].update(at=None, outcome=None)
        unavailable["rounds"][-1]["verdicts"]["lens.adversarial-testing"] = "unavailable"
        views.validate_plan(with_review(unavailable))

    def test_each_refusal_names_its_key_path_and_echoes_no_value(self) -> None:
        def change(edit):
            review = plan_review()
            edit(review)
            return with_review(review)

        def gap(review):
            review["rounds"][2]["round"] = 4

        def overlap(review):
            review["rounds"][1].update(round=3, fromRound=1)

        def fold_with_entries(review):
            review["rounds"][1]["fromRound"] = 2
            review["rounds"][1]["round"] = 3
            review["rounds"][2]["round"] = 4

        def fold_last(review):
            review["rounds"][2]["fromRound"] = 3
            review["rounds"][2]["round"] = 4

        def only_fold(review):
            review["rounds"] = [review_entry(3, {lens: "approve" for lens in LENSES}, fromRound=1)]

        cases = {
            "an unknown key": (lambda r: r.update({SECRET: 1}), "planReview: holds an unknown key"),
            "an unknown entry key": (lambda r: r["rounds"][0].update({SECRET: 1}), "planReview.rounds[0]: holds an unknown"),
            "an unknown state": (lambda r: r.update(state=SECRET), "planReview.state"),
            "aligned with a lens asking for changes": (lambda r: r["rounds"][2]["verdicts"].update(
                {"lens.adversarial-testing": "changes"}), "planReview.state"),
            "open with every lens approving": (lambda r: r.update(state="open"), "planReview.state"),
            "ended without a reason": (lambda r: r.update(state="ended"), "planReview.endedReason"),
            "a reason on an aligned review": (lambda r: r.update(endedReason="Stopped."), "planReview.endedReason"),
            "an overlong reason": (lambda r: r.update(state="ended", endedReason=SECRET + "x" * 600),
                                   "planReview.endedReason"),
            "no lens": (lambda r: r.update(lenses=[]), "planReview.lenses"),
            "thirteen lenses": (lambda r: r.update(lenses=[f"lens.{i}" for i in range(13)]), "planReview.lenses"),
            "a repeated lens": (lambda r: r.update(lenses=LENSES + LENSES[:1]), "planReview.lenses[2]"),
            "a malformed lens id": (lambda r: r["lenses"].append(SECRET + " x"), "planReview.lenses[2]"),
            "no round": (lambda r: r.update(rounds=[]), "planReview.rounds"),
            "a verdict for no lens": (lambda r: r["rounds"][0]["verdicts"].update({SECRET: "approve"}),
                                      "planReview.rounds[0].verdicts"),
            "a missing verdict": (lambda r: r["rounds"][0]["verdicts"].pop("lens.adversarial-testing"),
                                  "planReview.rounds[0].verdicts"),
            "an unknown verdict": (lambda r: r["rounds"][0]["verdicts"].update({"lens.adversarial-testing": SECRET}),
                                   "planReview.rounds[0].verdicts.lens.adversarial-testing"),
            "an unknown outcome": (lambda r: r["rounds"][0].update(outcome=SECRET), "planReview.rounds[0].outcome"),
            "a malformed time": (lambda r: r["rounds"][0].update(at=SECRET), "planReview.rounds[0].at"),
            "an overlong candidate": (lambda r: r["rounds"][0].update(candidateRef="x" * 2049),
                                      "planReview.rounds[0].candidateRef"),
            "a negative count": (lambda r: r["rounds"][0]["findings"].update(P1=-1), "planReview.rounds[0].findings"),
            "a count that isn't whole": (lambda r: r["rounds"][0]["findings"].update(P1=True),
                                         "planReview.rounds[0].findings"),
            "a missing severity": (lambda r: r["rounds"][0]["findings"].pop("P3"), "planReview.rounds[0].findings"),
            "a deferred finding": (lambda r: r["rounds"][0]["raised"][0].update(state="deferred"),
                                   "planReview.rounds[0].raised[0].state"),
            "a deferred issue": (lambda r: r["rounds"][0]["raised"][0].update(deferredIssue=SECRET),
                                 "planReview.rounds[0].raised[0]: holds an unknown"),
            "an unknown severity": (lambda r: r["rounds"][0]["raised"][0].update(severity=SECRET),
                                    "planReview.rounds[0].raised[0].severity"),
            "an overlong summary": (lambda r: r["rounds"][0]["raised"][0].update(summary=SECRET + "x" * 280),
                                    "planReview.rounds[0].raised[0].summary"),
            "a finding of no lens": (lambda r: r["rounds"][0]["raised"][0].update(lens="lens.other"),
                                     "planReview.rounds[0].raised[0].lens"),
            "a malformed finding id": (lambda r: r["rounds"][0]["raised"][0].update(id=SECRET + "/1"),
                                       "planReview.rounds[0].raised[0].id"),
            "a fixed closure without its commit": (lambda r: r["rounds"][1]["settled"][0].update(fixCommit=None),
                                                   "planReview.rounds[1].settled[0].fixCommit"),
            "a short fix commit": (lambda r: r["rounds"][1]["settled"][0].update(fixCommit=SECRET),
                                   "planReview.rounds[1].settled[0].fixCommit"),
            "a fix commit on a dropped closure": (lambda r: r["rounds"][1]["settled"][1].update(fixCommit=FIX),
                                                  "planReview.rounds[1].settled[1].fixCommit"),
            "a deferred closure": (lambda r: r["rounds"][1]["settled"][1].update(state="deferred"),
                                   "planReview.rounds[1].settled[1].state"),
            "an overlong resolution": (lambda r: r["rounds"][1]["settled"][1].update(resolution=SECRET + "x" * 600),
                                       "planReview.rounds[1].settled[1].resolution"),
            "a malformed clipped note": (lambda r: r["rounds"][2]["clipped"].update(findings=-1),
                                         "planReview.rounds[2].clipped"),
            "a gap": (gap, "planReview.rounds[2].round"),
            "an overlap": (overlap, "planReview.rounds[1]"),
            "a fold with listed entries": (fold_with_entries, "planReview.rounds[1]"),
            "a fold over one round": (lambda r: r["rounds"][1].update(fromRound=2), "planReview.rounds[1].fromRound"),
            "a fold as the last entry": (fold_last, "planReview.rounds[2]"),
            "a review that is one fold": (only_fold, "planReview.rounds[0]"),
            "a first entry past round 1": (lambda r: [e.update(round=e["round"] + 1) for e in r["rounds"]],
                                           "planReview.rounds[0].round"),
        }
        for name, (edit, path) in cases.items():
            with self.subTest(case=name):
                message = refusal(change(edit))
                self.assertTrue(message.startswith(path), message)
                self.assertNotIn(SECRET, message)

    def test_approval_ids_are_ids_and_unique_and_blocking_is_a_boolean(self) -> None:
        for edit, path in (
                (lambda a: a[0].update(id=SECRET + " x"), "approvals[0].id"),
                (lambda a: (a[0].update(id="approval-1"), a[1].update(id="approval-1")), "approvals[1].id"),
                (lambda a: a[0].update(blocking=SECRET), "approvals[0].blocking"),
                (lambda a: a[0].update(gates=SECRET), "approvals[0].gates"),
                (lambda a: a[0].update(gates=True), "approvals[0].gates"),
                (lambda a: a[0].update(gates="merge", stories=SECRET), "approvals[0].stories"),
                (lambda a: a[0].update(gates="merge", stories=[SECRET + " x"]), "approvals[0].stories[0]"),
                (lambda a: a[0].update(gates="merge", stories=["WORK-1", "WORK-1"]), "approvals[0].stories[1]"),
                (lambda a: a[0].update(stories=["WORK-1"]), "approvals[0].stories"),
                (lambda a: a[0].update({SECRET: True}), "approvals[0]: holds an unknown key")):
            document = plan()
            edit(document["approvals"])
            message = refusal(document)
            self.assertTrue(message.startswith(path), message)
            self.assertNotIn(SECRET, message)

    def test_each_cap_holds_at_its_limit_and_refuses_one_past_it(self) -> None:
        self.assertEqual((views.PLAN_REVIEW_LENSES, views.PLAN_REVIEW_ROUNDS, views.PLAN_REVIEW_NOTES,
                          views.PLAN_REVIEW_SUMMARY, views.PLAN_REVIEW_CANDIDATE, views.PLAN_REVIEW_BYTES),
                         (12, 32, 30, 280, 2048, 256 * 1024))
        lens = "lens.outcome-correctness"
        changes = {lens: "changes", "lens.adversarial-testing": "approve"}

        def full(count: int) -> dict:
            review = plan_review()
            review["state"] = "open"
            review["rounds"] = [review_entry(n, changes) for n in range(1, count + 1)]
            return review

        views.validate_plan(with_review(full(32)))
        self.assertTrue(refusal(with_review(full(33))).startswith("planReview.rounds:"))
        twelve = plan_review()
        twelve["lenses"] = [f"lens.{i}" for i in range(12)]
        for entry in twelve["rounds"]:
            entry["verdicts"] = {name: "approve" for name in twelve["lenses"]}
            entry["raised"], entry["settled"] = [], []
        views.validate_plan(with_review(twelve))
        for key, make in (("raised", lambda i: {"id": f"f{i}", "lens": lens, "severity": "P1", "summary": "s",
                                                "state": "unresolved"}),
                          ("settled", lambda i: {"id": f"f{i}", "lens": lens, "state": "open", "fixCommit": None,
                                                 "resolution": "r"})):
            review = full(2)
            review["rounds"][0][key] = [make(i) for i in range(30)]
            views.validate_plan(with_review(review))
            review["rounds"][0][key].append(make(30))
            self.assertTrue(refusal(with_review(review)).startswith(f"planReview.rounds[0].{key}:"))
        texts = plan_review()
        texts["rounds"][0]["raised"][0]["summary"] = "x" * 280
        texts["rounds"][1]["settled"][0]["resolution"] = "x" * 600
        texts["rounds"][0]["candidateRef"] = "x" * 2048
        views.validate_plan(with_review(texts))

    def test_the_serialized_review_is_held_to_256_kib(self) -> None:
        lens = "lens.outcome-correctness"
        review = plan_review()
        review["state"] = "open"
        changes = {lens: "changes", "lens.adversarial-testing": "approve"}
        review["rounds"] = [review_entry(n, changes, settled=[
            {"id": f"f{n}-{i}", "lens": lens, "state": "open", "fixCommit": None, "resolution": "x" * 600}
            for i in range(30)]) for n in range(1, 14)]
        size = views.plan_review_size(review)
        self.assertGreater(size, views.PLAN_REVIEW_BYTES)
        # Trim the last resolution until the review sits exactly at the cap, then one byte over it.
        last = review["rounds"][-1]["settled"]
        while views.plan_review_size(review) > views.PLAN_REVIEW_BYTES:
            excess = views.plan_review_size(review) - views.PLAN_REVIEW_BYTES
            entry = next(e for e in reversed(last) if len(e["resolution"]) > 1)
            entry["resolution"] = entry["resolution"][:max(1, len(entry["resolution"]) - excess)]
        self.assertEqual(views.plan_review_size(review), views.PLAN_REVIEW_BYTES)
        views.validate_plan(with_review(review))
        entry = next(e for e in last if len(e["resolution"]) < 600)
        entry["resolution"] += "x"
        self.assertEqual(views.plan_review_size(review), views.PLAN_REVIEW_BYTES + 1)
        self.assertTrue(refusal(with_review(review)).startswith("planReview: holds"))

    def test_todays_fixtures_and_a_plan_without_a_review_stay_valid(self) -> None:
        views.validate_plan(plan())
        for case in ("plan-in-app", "plan-record-only"):
            path = PRODUCT_ROOT / "tests/fixtures/delivery-views/line-map" / case / "plan.json"
            views.validate_plan(json.loads(path.read_text(encoding="utf-8")))

    def test_the_schema_holds_the_review_and_refuses_what_it_can_express(self) -> None:
        import jsonschema

        validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
        for review in (plan_review(), folded_review()):
            document = with_review(review)
            document["approvals"][0].update(id="approval-1", blocking=True)
            self.assertEqual(list(validator.iter_errors(document)), [])
        refused = {
            "an unknown review key": lambda r: r.update(extra=1),
            "an unknown state": lambda r: r.update(state="paused"),
            "thirteen lenses": lambda r: r.update(lenses=[f"lens.{i}" for i in range(13)]),
            "33 rounds": lambda r: r.update(rounds=r["rounds"] * 11),
            "a deferred finding": lambda r: r["rounds"][0]["raised"][0].update(state="deferred"),
            "a short fix commit": lambda r: r["rounds"][1]["settled"][0].update(fixCommit="abc"),
            "an overlong summary": lambda r: r["rounds"][0]["raised"][0].update(summary="x" * 281),
            "an unknown verdict": lambda r: r["rounds"][0]["verdicts"].update({LENSES[0]: "maybe"}),
        }
        for name, edit in refused.items():
            with self.subTest(case=name):
                review = plan_review()
                edit(review)
                self.assertTrue(list(validator.iter_errors(with_review(review))), name)
                self.assertRaises(views.ConfigError, views.validate_plan, with_review(review))
        document = plan()
        document["approvals"][0]["blocking"] = "yes"
        self.assertTrue(list(validator.iter_errors(document)))
        # A merge-gating approval: `gates` is "merge", and `stories`, when given, a list of distinct ids.
        document = plan()
        document["approvals"][0].update(id="approval-1", gates="merge", stories=["WORK-1"])
        self.assertEqual(list(validator.iter_errors(document)), [])
        for edit in ({"gates": "release"}, {"gates": "merge", "stories": "WORK-1"},
                     {"gates": "merge", "stories": ["WORK-1", "WORK-1"]}, {"gates": "merge", "stories": ["a b"]},
                     {"stories": ["WORK-1"]}):
            with self.subTest(edit=edit):
                document = plan()
                document["approvals"][0].update(edit)
                self.assertTrue(list(validator.iter_errors(document)), edit)


# Two seats, and a plan commit older than the preview's.
SEAT_A, SEAT_B, OLDER = "s-aaaaaaaaaaaa", "s-bbbbbbbbbbbb", "b" * 40


def preview_plan(**preview) -> dict:
    """A plan preview as its builder writes one: the plan as its own approved snapshot, no changes, no evidence, no
    review reference, and the preview member."""
    document = plan()
    units = [unit for unit in document["units"] if not unit.get("removed")]
    for unit in units:
        unit["proofs"] = ["review", "merged"]
    finish = [{**document["finish"][0], "covers": {"criteria": [], "proofs": []}}]
    document.update(units=units, finish=finish, changes=[], evidence={},
                    proofKinds=[kind for kind in document["proofKinds"] if kind["source"] == "record"],
                    approved={"at": "2026-10-30T09:00:00Z", "snapshot": {"units": copy.deepcopy(units), "finish": copy.deepcopy(finish)}},
                    approvals=[{"text": "The operator approves the plan", "state": "waiting"}])
    document["preview"] = {"plan": "docs/plans/fx.md", "commit": HEAD, "approval": "agents-only", "layout": "delivery",
                           "decisions": ["One optional member.", "No new renderer version."], **preview}
    return document


class PlanPreviewContractTests(unittest.TestCase):
    """The optional `preview` member: closed, bounded, and held alike by the schema and by `validate_plan`."""

    def validator(self):
        import jsonschema

        return jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))

    def test_a_preview_is_accepted_whole_by_both(self) -> None:
        validator = self.validator()
        cases = {
            "agents only": preview_plan(),
            "handed": preview_plan(approval="handed", delivery="FX-1"),
            "another layout": preview_plan(layout="other", decisions=[]),
            "at its caps": preview_plan(plan="p" * 600, decisions=["d" * 600] * 100),
            # A headed decision: its headline, and paragraphs and bulleted lists beneath it, each at its cap.
            "headed decisions": preview_plan(decisions=[
                {"head": "h" * 600, "body": ["p" * 600, {"items": ["i" * 600] * views.PLAN_DECISION_ITEMS}]
                 + ["p"] * (views.PLAN_DECISION_BLOCKS - 2)},
                {"head": "A headline alone."}, "A plain decision still reads."]),
            # A planning record's: always its endorsements, none yet, some, one of them stale, or every seat's.
            "a planning record not yet endorsed": preview_plan(endorsements=[]),
            "a planning record with a stale endorsement": preview_plan(endorsements=[
                {"seat": SEAT_A, "label": "Ama", "commit": HEAD}, {"seat": SEAT_B, "label": "Ben", "commit": OLDER}]),
            "an endorsed planning record": preview_plan(approval="endorsed", endorsements=[
                {"seat": SEAT_A, "label": "Ama", "commit": HEAD}]),
            "at the endorsements' cap": preview_plan(endorsements=[
                {"seat": f"s-{n:012x}", "label": "l" * 200, "commit": HEAD} for n in range(20)]),
        }
        for name, document in cases.items():
            with self.subTest(case=name):
                if name == "another layout":
                    document.update(units=[], approved={**document["approved"], "snapshot": {"units": [], "finish": document["finish"]}})
                self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
                self.assertEqual(list(validator.iter_errors(document)), [])

    def test_each_refusal_is_the_schemas_and_the_validators_and_echoes_no_value(self) -> None:
        validator = self.validator()
        refused = {
            "an unknown field": (lambda p: p.update(extra=SECRET), "preview: holds an unknown key"),
            "a delivery without handed": (lambda p: p.update(delivery="FX-1"), "preview.delivery: is only given when the approval is handed"),
            "handed without a delivery": (lambda p: p.update(approval="handed"), "preview.delivery: is required when the approval is handed"),
            "a short commit": (lambda p: p.update(commit=HEAD[:12]), "preview.commit: must be a full 40-character commit id"),
            "a 64-character commit": (lambda p: p.update(commit="a" * 64), "preview.commit: must be a full 40-character commit id"),
            "an uppercase commit": (lambda p: p.update(commit=HEAD.upper()), "preview.commit: must be a full 40-character commit id"),
            "a commit with a newline": (lambda p: p.update(commit=HEAD[:39] + "\n"), "preview.commit: must be a full 40-character commit id"),
        }
        # A full commit with a newline after it: the schema's library lets `$` match before a final newline, so this one
        # is the validator's alone, and proves it matches the whole value.
        self.assertEqual(refusal({**preview_plan(), "preview": {**preview_plan()["preview"], "commit": HEAD + "\n"}}),
                         "preview.commit: must be a full 40-character commit id")
        refused |= {
            "a commit that is no string": (lambda p: p.update(commit=40), "preview.commit: must be a full 40-character commit id"),
            "an approved approval": (lambda p: p.update(approval="approved"),
                                     "preview.approval: must be agents-only, handed or endorsed"),
            "endorsed without endorsements": (lambda p: p.update(approval="endorsed"),
                                              "preview.endorsements: is required, and not empty, when the approval is endorsed"),
            "endorsed with none": (lambda p: p.update(approval="endorsed", endorsements=[]),
                                   "preview.endorsements: is required, and not empty, when the approval is endorsed"),
            "endorsements on a handed preview": (lambda p: p.update(approval="handed", delivery="FX-1", endorsements=[]),
                                                 "preview.endorsements: is never given when the approval is handed"),
            "21 endorsements": (lambda p: p.update(endorsements=[{"seat": SEAT_A, "label": "Ama", "commit": HEAD}] * 21),
                                "preview.endorsements: holds 21 entries, over the cap of 20"),
            "an endorsement with no seat id": (lambda p: p.update(endorsements=[{"seat": SECRET, "label": "Ama", "commit": HEAD}]),
                                               "preview.endorsements[0].seat: must be a seat id"),
            "an endorsement of a short commit": (lambda p: p.update(endorsements=[{"seat": SEAT_A, "label": "Ama", "commit": HEAD[:12]}]),
                                                 "preview.endorsements[0].commit: must be a full 40-character commit id"),
            "an endorsement with another key": (lambda p: p.update(endorsements=[{"seat": SEAT_A, "label": "Ama", "commit": HEAD, "at": 1}]),
                                                "preview.endorsements[0]: holds an unknown key"),
            "an empty label": (lambda p: p.update(endorsements=[{"seat": SEAT_A, "label": "", "commit": HEAD}]),
                               "preview.endorsements[0].label: must be non-empty text"),
            "an unknown layout": (lambda p: p.update(layout="x"), "preview.layout: must be delivery or other"),
            "a 601-character decision": (lambda p: p["decisions"].append(SECRET + "d" * 600), "preview.decisions[2]: holds 625 characters, over the cap of 600"),
            "a 601-character plan": (lambda p: p.update(plan="p" * 601), "preview.plan: holds 601 characters, over the cap of 600"),
            "101 decisions": (lambda p: p.update(decisions=["d"] * 101), "preview.decisions: holds 101 entries, over the cap of 100"),
            "a missing layout": (lambda p: p.pop("layout"), "preview.layout: is required"),
            "a missing decisions list": (lambda p: p.pop("decisions"), "preview.decisions: is required"),
            "an empty decision": (lambda p: p.update(decisions=[""]), "preview.decisions[0]: must be non-empty text"),
            "a decision that is neither text nor headed": (lambda p: p.update(decisions=[3]),
                                                           "preview.decisions[0]: must be text or an object"),
            "a headed decision with no head": (lambda p: p.update(decisions=[{"body": ["Why."]}]),
                                               "preview.decisions[0].head: is required"),
            "a headed decision with another key": (lambda p: p.update(decisions=[{"head": "H.", "n": 1}]),
                                                   "preview.decisions[0]: holds an unknown key"),
            "a 601-character head": (lambda p: p.update(decisions=[{"head": "h" * 601}]),
                                     "preview.decisions[0].head: holds 601 characters, over the cap of 600"),
            "an empty body": (lambda p: p.update(decisions=[{"head": "H.", "body": []}]),
                              "preview.decisions[0].body: must hold at least one block"),
            "too many blocks": (lambda p: p.update(decisions=[{"head": "H.", "body": ["p"] * 21}]),
                                "preview.decisions[0].body: holds 21 entries, over the cap of 20"),
            "a 601-character paragraph": (lambda p: p.update(decisions=[{"head": "H.", "body": ["p" * 601]}]),
                                          "preview.decisions[0].body[0]: holds 601 characters, over the cap of 600"),
            "a list with another key": (lambda p: p.update(decisions=[{"head": "H.", "body": [{"items": ["i"], "x": 1}]}]),
                                        "preview.decisions[0].body[0]: holds an unknown key"),
            "an empty list": (lambda p: p.update(decisions=[{"head": "H.", "body": [{"items": []}]}]),
                              "preview.decisions[0].body[0].items: must hold at least one item"),
            "too many items": (lambda p: p.update(decisions=[{"head": "H.", "body": [{"items": ["i"] * 21}]}]),
                               "preview.decisions[0].body[0].items: holds 21 entries, over the cap of 20"),
            "an empty item": (lambda p: p.update(decisions=[{"head": "H.", "body": [{"items": [""]}]}]),
                              "preview.decisions[0].body[0].items[0]: must be non-empty text"),
            "a malformed delivery key": (lambda p: p.update(approval="handed", delivery="FX 1"), "preview.delivery: must be an id"),
        }
        for name, (edit, message) in refused.items():
            with self.subTest(case=name):
                document = preview_plan()
                edit(document["preview"])
                self.assertTrue(list(validator.iter_errors(document)), name)
                said = refusal(document)
                self.assertTrue(said.startswith(message), said)
                self.assertNotIn(SECRET, said)
        document = preview_plan()
        document["preview"] = [SECRET]
        self.assertTrue(list(validator.iter_errors(document)))
        self.assertEqual(refusal(document), "preview: must be an object")

    def test_endorsements_on_a_plain_preview_are_refused_where_its_reader_knows_it_is_one(self) -> None:
        # The document alone can't say: endorsements are what mark a planning record's plan. A plain preview's builder
        # and its readers pass planning=False, and the endorsements are refused; a planning record's validate.
        planned = preview_plan(endorsements=[])
        self.assertEqual(views.validate_plan(copy.deepcopy(planned), planning=True), planned)
        self.assertEqual(views.validate_plan(copy.deepcopy(planned)), planned)
        with self.assertRaises(views.ConfigError) as refused:
            views.validate_plan(copy.deepcopy(planned), planning=False)
        self.assertEqual(str(refused.exception), "preview.endorsements: is only given on a planning record")
        plain = preview_plan()
        self.assertEqual(views.validate_plan(copy.deepcopy(plain), planning=False), plain)

    def test_the_page_reads_endorsements_only_on_a_shared_record(self) -> None:
        # The reader derives the flag from the record: one with no meta.collab is no planning record.
        path = PRODUCT_ROOT / "skills/delivery-views/scripts/render.py"
        spec = importlib.util.spec_from_file_location("render_for_the_plan_reader", path)
        render = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(path.parent))
        previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(render)
        finally:
            sys.dont_write_bytecode = previous
            sys.path.remove(str(path.parent))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "plan.json").write_text(json.dumps(preview_plan(endorsements=[
                {"seat": SEAT_A, "label": "Ama", "commit": HEAD}])))
            alone = render.read_plan_block(folder, {"state": {"meta": {"headline": "A preview"}}})
            self.assertEqual(alone, {"unreadable": "preview.endorsements: is only given on a planning record"})
            shared = render.read_plan_block(folder, {"state": {"meta": {"collab": {"key": "FX-1"}}}})
            self.assertEqual(shared["plan"]["preview"]["endorsements"][0]["label"], "Ama")

    def test_the_schema_names_the_validators_preview_fields(self) -> None:
        member = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]["preview"]
        self.assertIs(member["additionalProperties"], False)
        self.assertEqual(list(member["properties"]), list(views.PLAN_PREVIEW_KEYS))
        self.assertEqual(set(member["required"]), set(views.PLAN_PREVIEW_KEYS) - {"delivery", "endorsements"})
        self.assertEqual(member["properties"]["endorsements"]["maxItems"], views.PLAN_ENDORSEMENTS)
        self.assertEqual(member["properties"]["endorsements"]["items"]["properties"]["label"]["maxLength"], views.PLAN_LABEL)
        self.assertEqual(member["properties"]["approval"]["enum"], list(views.PLAN_PREVIEW_APPROVALS))
        self.assertEqual(member["properties"]["layout"]["enum"], list(views.PLAN_PREVIEW_LAYOUTS))
        self.assertEqual(member["properties"]["decisions"]["maxItems"], views.PLAN_LIST)
        plain, headed = member["properties"]["decisions"]["items"]["oneOf"]
        self.assertEqual(plain["maxLength"], views.PLAN_TEXT)
        self.assertEqual(headed["properties"]["head"]["maxLength"], views.PLAN_TEXT)
        self.assertEqual(headed["properties"]["body"], {"$ref": "#/$defs/decisionBody"})
        body = json.loads(SCHEMA.read_text(encoding="utf-8"))["$defs"]["decisionBody"]
        self.assertEqual(body["items"], {"$ref": "#/$defs/decisionBlock"})
        block = json.loads(SCHEMA.read_text(encoding="utf-8"))["$defs"]["decisionBlock"]
        self.assertEqual((body["minItems"], body["maxItems"]), (1, views.PLAN_DECISION_BLOCKS))
        paragraph, bullets = block["oneOf"]
        self.assertEqual(paragraph["maxLength"], views.PLAN_TEXT)
        items = bullets["properties"]["items"]
        self.assertEqual((items["minItems"], items["maxItems"], items["items"]["maxLength"]),
                         (1, views.PLAN_DECISION_ITEMS, views.PLAN_TEXT))
        self.assertEqual(member["properties"]["plan"]["maxLength"], views.PLAN_TEXT)
        self.assertNotIn("preview", views.PLAN_REQUIRED)

    def test_every_delivery_plan_fixture_validates_unchanged_and_carries_no_preview(self) -> None:
        for case in ("plan-in-app", "plan-record-only", "plan-review"):
            with self.subTest(case=case):
                path = PRODUCT_ROOT / "tests/fixtures/delivery-views/line-map" / case / "plan.json"
                document = json.loads(path.read_text(encoding="utf-8"))
                self.assertNotIn("preview", document)
                self.assertEqual(views.validate_plan(copy.deepcopy(document)), document)
                self.assertEqual(list(self.validator().iter_errors(document)), [])


SKILL =PRODUCT_ROOT / "skills/delivery-views/SKILL.md"
LINE_MAP = PRODUCT_ROOT / "skills/delivery-views/assets/line-map.js"
# C7: what needs the engineer, in the order the chapter shows it, each with the words that make it the rule it is.
FLAGS = [
    ("The plan couldn't be read", ()),
    ("The base is broken", ("the last base event in the record is `base.broken`",
                            "While it holds, the title can't read \"Every criterion is proven\"")),
    ("Approvals are blocking work", ("an `approvals` entry is `blocking` and `waiting`", "The flag names each")),
    ("Work in the record isn't in the plan", ("a queue or planned subject has no unit", "The flag names the subjects")),
    ("The plan and the record disagree on finish lines", ("a finish line in the plan that the record lacks, or the reverse",)),
    ("A finish line no longer covers the plan", ("its `covers.criteria` is an explicit, non-empty list that omits a criterion"
                                                 " added or changed after its `at`",
                                                 "Lines covering `\"all\"` or `[]` never raise it")),
    ("A change touches open work", ("a `relaxed`, `changed` or `removed` change names a unit that is neither proven nor removed",
                                    "It clears once that unit's review approves at a time after the change")),
    ("A change has no reason", ("its `why` is absent",)),
    ("A waived proof on a unit not yet proven", ()),
]


def section(text: str, heading: str) -> str:
    """One `###` section of the skill text, whitespace-normalized."""
    start = text.index(heading)
    end = text.find("\n#", start + len(heading))
    return " ".join(text[start:end if end >= 0 else None].split())


class PlanSkillTextTests(unittest.TestCase):
    """The skill text states the input's fields and the chapter's flags as the code has them."""

    def test_the_field_list_is_the_validators_and_the_schemas(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        table = text[text.index("### The input: `delivery-plan/1`"):text.index("### The chapter")]
        fields = [row.split("`")[1] for row in table.splitlines() if row.startswith("| `")]
        self.assertEqual(fields, list(views.PLAN_KEYS))
        self.assertEqual(fields, list(json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]))
        optional = [key for key in views.PLAN_KEYS if key not in views.PLAN_REQUIRED]
        self.assertEqual([row.split("`")[1] for row in table.splitlines() if row.startswith("| `") and "| Optional" in row],
                         optional)
        normalized = " ".join(table.split())
        self.assertIn(f"Texts are capped at {views.PLAN_TEXT} characters, `outcome.text` at {views.PLAN_OUTCOME_TEXT:,}"
                      f" and labels at {views.PLAN_LABEL}; lists at {views.PLAN_UNITS} units, {views.PLAN_CRITERIA:,} criteria,"
                      f" {views.PLAN_CHANGES} changes and {views.PLAN_FINISH} finish lines.", normalized)
        self.assertIn("one JSON object, at most 1 MiB, refused unread if larger", normalized)
        self.assertEqual(views.PLAN_LIMIT_BYTES, 1024 * 1024)
        self.assertIn("`kind` one of " + ", ".join(f"`{kind}`" for kind in views.PLAN_CHANGE_KINDS[:-1])
                      + f" or `{views.PLAN_CHANGE_KINDS[-1]}`", normalized)
        self.assertIn("a record kind other than " + ", ".join(f"`{kind}`" for kind in views.PLAN_RECORD_KINDS[:-1])
                      + f" and `{views.PLAN_RECORD_KINDS[-1]}`", normalized)

    def test_the_flags_are_the_pages_in_the_contracts_order(self) -> None:
        text = section(SKILL.read_text(encoding="utf-8"), "### What needs the engineer")
        # Each numbered item, from its bold title to the next one: a rule is pinned under the flag it defines.
        items = text.split(". **")[1:]
        self.assertEqual([item.split("**")[0].rstrip(".") for item in items], [title for title, _ in FLAGS])
        self.assertIn("in this order, and with none it reads \"Nothing in the plan needs attention right now.\"", " ".join(text.split()))
        for item, (title, rules) in zip(items, FLAGS):
            with self.subTest(flag=title):
                for rule in rules:
                    self.assertIn(rule, item)
        # The page draws exactly these titles, and the calm line, as the skill text names them.
        page = LINE_MAP.read_text(encoding="utf-8")
        # The blocking approvals flag is headed with its count, in the words the skill text gives for each.
        counted = {"Approvals are blocking work": ('"An approval is blocking work"', '" approvals are blocking work"')}
        for title, _ in FLAGS:
            with self.subTest(drawn=title):
                for drawn in counted.get(title, (f'"{title}"',)):
                    self.assertIn(drawn, page)
        self.assertIn('"Nothing in the plan needs attention right now."', page)


class LivePlanTests(unittest.TestCase):
    """What an open page refreshes its plan from: its own address, as the live server serves it after a plan change."""

    SCRIPTS = Path(__file__).resolve().parents[1] / "skills"

    def start(self, folder: Path) -> str:
        subprocess.run(["git", "init", "-q"], check=True, cwd=folder)
        quieten(folder)
        state = folder / "state"
        state.mkdir()
        (folder / "views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}))
        binding = folder / "orchestration.json"
        argv = [sys.executable, "-B", str(self.SCRIPTS / "delivery-views/scripts/render.py"), "line-map",
                "--config", str(folder / "views.json"), "--binding", str(binding)]
        binding.write_text(json.dumps({"state": {"directory": str(state), "renderers": [
            {"id": "line-map", "argv": argv, "output": "line-map.html", "timeoutSeconds": 30}]}}))
        self.tool = [sys.executable, "-B", str(self.SCRIPTS / "orchestrate-work/scripts/delivery_state.py"), "--dir", str(state)]
        subprocess.run([*self.tool, "init", "--headline", "Live plan"], check=True, capture_output=True, cwd=folder)
        (state / "plan.json").write_text(json.dumps(plan()))
        process = subprocess.Popen(
            [sys.executable, "-B", str(self.SCRIPTS / "orchestrate-work/scripts/render_state.py"), "live", "--dir", str(state),
             "--binding", str(binding)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=folder)

        def stop() -> None:
            if process.poll() is None and os.name != "nt":  # Windows has no SIGINT to send.
                process.send_signal(signal.SIGINT)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(10)
            if process.poll() is None:
                process.kill()
                process.wait(10)
            process.stdout.close()

        self.addCleanup(stop)
        self.state = state
        return json.loads(process.stdout.readline())["live"]

    def ask(self, address: str, method: str = "GET", host: str | None = None) -> tuple[int, str]:
        connection = http.client.HTTPConnection(address, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, "/view/line-map.html", headers={"Host": host} if host else {})
        answer = connection.getresponse()
        return answer.status, answer.read().decode("utf-8")

    def block(self, address: str) -> dict | None:
        status, page = self.ask(address)
        found = re.search(r'<script type="application/json" id="delivery-plan">([^<]*)</script>', page) if status == 200 else None
        return json.loads(found.group(1)) if found else None

    def replan(self, value: dict, updated: str) -> None:
        moved = self.state / "plan.json.next"
        moved.write_text(json.dumps(value))
        moved.replace(self.state / "plan.json")
        subprocess.run([*self.tool, "journal", "--kind", "plan.updated", "--data", json.dumps({"updated": updated, "changed": ["units"]})],
                       check=True, capture_output=True, cwd=self.state.parent)

    def until(self, address: str, met) -> dict:
        deadline = time.monotonic() + 30
        while True:
            block = self.block(address)
            if block is not None and met(block):
                return block
            self.assertLess(time.monotonic(), deadline, f"the served page never moved past {block}")
            time.sleep(0.1)

    def test_an_open_page_finds_a_changed_plan_at_its_own_address_as_the_renderer_judged_it(self) -> None:
        # Cleanups run last first, so the folder outlasts the server started in it.
        folder = tempfile.mkdtemp(prefix="live plan ")
        self.addCleanup(shutil.rmtree, folder, True)
        address = self.start(Path(folder).resolve())
        before = self.until(address, lambda block: "plan" in block)
        self.assertEqual(before["plan"]["updated"], plan()["updated"])
        changed = {**plan(), "updated": "2031-01-01T00:00:00Z"}
        self.replan(changed, changed["updated"])
        self.assertEqual(self.until(address, lambda block: block.get("plan", {}).get("updated") == changed["updated"])["plan"]["updated"],
                         changed["updated"])
        # The renderer's validator speaks for an invalid file: the page is told, and never given the file.
        refused = {**plan(), "updated": "2031-01-02T00:00:00Z", "units": SECRET}
        self.replan(refused, refused["updated"])
        block = self.until(address, lambda block: "unreadable" in block)
        self.assertTrue(block["unreadable"].startswith("units"), block)
        self.assertNotIn(SECRET, json.dumps(block))
        # What it is served from stays read-only, and for its own host and port only.
        self.assertEqual(self.ask(address, "POST")[0], 501)
        self.assertEqual(self.ask(address, host="elsewhere.example")[0], 403)
        self.assertEqual(json.loads((self.state / "plan.json").read_text())["units"], SECRET)



class MissingViewInputTests(unittest.TestCase):
    """A delivery missing its plan input or its view configuration says so."""

    SKILLS = Path(__file__).resolve().parents[1] / "skills"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(os.path.realpath(temporary.name))
        subprocess.run(["git", "init", "-q"], check=True, cwd=self.folder)
        quieten(self.folder)
        self.state = self.folder / "state"
        self.state.mkdir()
        (self.folder / "views.json").write_text(json.dumps({"spec": "delivery-views-config/1"}))
        self.tool = [sys.executable, "-B", str(self.SKILLS / "orchestrate-work/scripts/delivery_state.py"), "--dir", str(self.state)]
        subprocess.run([*self.tool, "init", "--headline", "Gaps"], check=True, capture_output=True, cwd=self.folder)
        self.binding = self.write_binding(self.folder / "orchestration.json", home=False)

    def write_binding(self, path: Path, *, home: bool) -> Path:
        argv = [sys.executable, "-B", str(self.SKILLS / "delivery-views/scripts/render.py"), "line-map",
                "--config", str(self.folder / "views.json"), "--binding", str(path)]
        member = {"directory": str(self.state), "renderers": [
            {"id": "line-map", "argv": argv, "output": "line-map.html", "timeoutSeconds": 30}],
            **({"liveHome": "line-map"} if home else {})}
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"state": member}))
        return path

    def name_plan(self) -> None:
        shown = subprocess.run([*self.tool, "show"], check=True, capture_output=True, text=True, cwd=self.folder)
        version = json.loads(shown.stdout)["state"]["version"]
        subprocess.run([*self.tool, "patch", "--writer", "lead", "--version", str(version), "--patch",
                        json.dumps({"meta": {"planFile": "docs/plans/gaps.md"}})], check=True, capture_output=True, cwd=self.folder)

    def plan_block(self) -> dict | None:
        document = subprocess.run([*self.tool, "show"], check=True, capture_output=True, cwd=self.folder).stdout
        page = subprocess.run([sys.executable, "-B", str(self.SKILLS / "delivery-views/scripts/render.py"), "line-map",
                               "--config", str(self.folder / "views.json"), "--binding", str(self.binding),
                               "--state-dir", str(self.state)], input=document, check=True, capture_output=True, cwd=self.folder).stdout.decode("utf-8")
        found = re.search(r'<script type="application/json" id="delivery-plan">([^<]*)</script>', page)
        return json.loads(found.group(1)) if found else None

    def test_a_plan_on_file_with_no_plan_json_is_flagged_and_one_with_it_is_not(self) -> None:
        self.assertIsNone(self.plan_block(), "a record naming no plan keeps today's page")
        self.name_plan()
        self.assertEqual(self.plan_block(), {"absent": "docs/plans/gaps.md"})
        (self.state / "plan.json").write_text(json.dumps(plan()))
        block = self.plan_block()
        self.assertNotIn("absent", block)
        self.assertEqual(block["plan"]["updated"], plan()["updated"])

    def live(self, *source: str) -> tuple[dict, str]:
        process = subprocess.Popen(
            [sys.executable, "-B", str(self.SKILLS / "orchestrate-work/scripts/render_state.py"), "live", "--dir", str(self.state), *source],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=self.folder)

        def stop() -> None:
            if process.poll() is None and os.name != "nt":  # Windows has no SIGINT to send.
                process.send_signal(signal.SIGINT)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(10)
            if process.poll() is None:
                process.kill()
                process.wait(10)
            process.stdout.close()

        self.addCleanup(stop)
        said = json.loads(process.stdout.readline())
        connection = http.client.HTTPConnection(said["live"], timeout=10)
        self.addCleanup(connection.close)
        page = ""
        for _ in range(100):  # The home may be still rendering when the address is announced.
            connection.request("GET", "/")
            answer = connection.getresponse()
            page = answer.read().decode("utf-8")
            if answer.status == 200:
                break
            time.sleep(0.1)
        return said, page

    def test_a_live_view_started_without_its_binding_says_so(self) -> None:
        self.write_binding(self.folder / ".agents/orchestration.json", home=True)
        said, page = self.live()
        self.assertEqual(len(said["flags"]), 1, said)
        self.assertIn("started without its binding", said["flags"][0])
        self.assertIn("instead of line-map", said["flags"][0])
        self.assertIn('role="alert"', page)
        self.assertIn("started without its binding", page)

    def test_a_binding_with_a_page_view_and_no_home_says_so(self) -> None:
        said, page = self.live("--binding", str(self.binding))
        self.assertEqual(len(said["flags"]), 1, said)
        self.assertIn("names no liveHome", said["flags"][0])
        self.assertIn("names no liveHome", page)

    def test_a_plan_written_with_no_record_write_clears_the_flag(self) -> None:
        self.name_plan()
        home = self.write_binding(self.folder / ".agents/orchestration.json", home=True)
        said, page = self.live("--binding", str(home))
        self.assertIn('"absent"', page)
        (self.state / "plan.json").write_text(json.dumps(plan()))
        connection = http.client.HTTPConnection(said["live"], timeout=10)
        self.addCleanup(connection.close)
        for _ in range(100):
            connection.request("GET", "/")
            page = connection.getresponse().read().decode("utf-8")
            if '"absent"' not in page:
                break
            time.sleep(0.1)
        self.assertNotIn('"absent"', page)
        self.assertIn('id="delivery-plan"', page)

    def test_a_live_view_on_its_home_says_nothing(self) -> None:
        home = self.write_binding(self.folder / ".agents/orchestration.json", home=True)
        said, page = self.live("--binding", str(home))
        self.assertNotIn("flags", said)
        self.assertNotIn('role="alert"', page)

    def test_a_repository_configuring_no_home_says_nothing(self) -> None:
        said, page = self.live()
        self.assertNotIn("flags", said)
        self.assertNotIn('role="alert"', page)


@unittest.skipIf(os.name == "nt", "The rehearsal uses the installed POSIX delivery reader.")
class PrivateRehearsalContractTests(unittest.TestCase):
    """The installed comparison shared with the private page, against the strategy's frozen examples."""

    def test_both_installed_hosts_preserve_the_exact_subject_result_and_absences(self):
        from tests.test_run_delivery_plan_preview import RehearsalCheckout
        shop = RehearsalCheckout(self)
        commit = shop.register()
        for host in ("codex", "claude-code"):
            setup = shop.read(host=host)["source"]
            shop.observe(setup, host)
            for n, name in enumerate(("filter", "credit")):
                with self.subTest(host=host, subject=name):
                    expected = shop.examples["installed"][name]
                    flags = [part for key, value in expected["preferences"].items() for part in ("--" + key, value)]
                    view = shop.read(*flags, host=host)
                    row = view["stories"][n]
                    result = row["proposal"]
                    self.assertEqual(result["choices"], expected["choices"])
                    self.assertEqual(result["source"]["commit"], commit)
                    self.assertEqual(result["unknown"], ["cost", "notification"])
                    self.assertEqual({c["name"]: c["role"] for c in result["checks"]}, expected["checks"])
                    self.assertEqual(row["asks"], expected["approvals"])
                    for key in ("approvals", "eligible"):
                        self.assertEqual({k: v[key] for k, v in result["decisions"].items()}, expected[key])
                    intellect = result["choices"]["intelligence"]["value"]
                    frozen = next(x for x in shop.examples["expected"] if x["subject"] == name
                                  and x["role"] == "executor" and x["intelligence"] == intellect)
                    role, = result["roles"]
                    self.assertEqual(role["host"], host)
                    for key in ("role", "floor", "model", "effort", "class", "reason"):
                        self.assertEqual(role[key], frozen[key])
                    self.assertEqual(result["concurrency"], {"value": 4, "source": "repository",
                                     "limits": {"repository": 4, "host": 6, "grant": 4}})
                    self.assertIn("tests", result["decisions"]["integration"]["missing"])
                    self.assertEqual(row["coverage"]["status"], "incomplete")
                    self.assertEqual(view["stories"][2]["proposal"]["roles"], [])
                    self.assertFalse(view["notifications"]["verified"])
                    self.assertNotIn("arguments", json.dumps(view))


@unittest.skipIf(os.name == "nt", "The private terminal and installation use POSIX sessions.")
class PairedPreviewTests(unittest.TestCase):
    """One installed reader, local origin and isolated browser proofs. Never use the machine's project."""

    def setUp(self):
        from tests.test_run_delivery_plan_preview import RehearsalCheckout
        self.shop = shop = RehearsalCheckout(self)
        other = shop.plan.with_name("different-plan.md")
        other.write_text(shop.plan.read_text().replace("Sell on credit", "An unrelated proposal"))
        self.other_plan = str(other.relative_to(shop.root))
        shop.register()
        self.private_reason = "private-draft-marker"
        observations = shop.observe(shop.read()["source"])
        observations["subjects"]["SHOP-12"]["task"].update(raiseTo="advanced", reason=self.private_reason)
        shop.save(observations)
        self.reader = shop.reader()
        with contextlib.chdir(shop.root):
            self.context = self.reader.read_context(shop.plan_path, "codex")
        self.before = copy.deepcopy(self.context)
        self.clock = 10
        self.server = self.reader.preview_dashboard.Dashboard(
            lambda: self.context, self.reader.rehearsal, {}, clock=lambda: self.clock)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.revoke)
        self.headers = {"Origin": self.server.origin, "Content-Type": "application/json",
                        "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "same-origin", "Sec-Fetch-Dest": "empty"}

    def request(self, path, body, status=200, *, headers=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request("GET" if body is None else "POST", path,
                               None if body is None else json.dumps(body), self.headers if headers is None else headers)
            reply = connection.getresponse()
            raw = reply.read().decode()
            self.assertEqual(reply.status, status, path)
            self.assertIn("no-store", reply.getheader("Cache-Control"))
            self.assertEqual(reply.getheader("Referrer-Policy"), "no-referrer")
            self.assertIn("frame-ancestors 'none'", reply.getheader("Content-Security-Policy"))
            self.assertIsNone(reply.getheader("Set-Cookie"))
            self.assertIsNone(reply.getheader("Access-Control-Allow-Origin"))
            if status != 200 or body is None:
                for marker in ("Sell on credit", "SHOP-11", "sample-small", SECRET):
                    self.assertNotIn(marker, raw)
            return raw if body is None else json.loads(raw)
        finally:
            connection.close()

    def begin(self):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        self.addCleanup(connection.close)
        connection.request("POST", "/pair", "{}", self.headers)
        reply = connection.getresponse()
        self.addCleanup(reply.close)
        self.assertEqual(reply.status, 200)
        self.assertIn("application/x-ndjson", reply.getheader("Content-Type"))
        self.assertIn("no-store", reply.getheader("Cache-Control"))
        self.assertIsNone(reply.getheader("Set-Cookie"))
        code = json.loads(reply.readline())
        self.assertEqual(set(code), {"code"})
        self.assertRegex(code["code"], "^[A-F0-9]{4}-[A-F0-9]{4}$")
        return code, reply

    def allow(self):
        pair, reply = self.begin()
        self.assertTrue(self.server.authorize(pair["code"]))
        self.assertFalse(self.server.authorize(pair["code"]))
        approved = json.loads(reply.read())
        self.assertEqual(approved.pop("status"), "approved")
        self.assertGreater(approved.pop("ttl"), 0)
        self.request("/claim", pair, 403)
        return approved

    def test_explicit_origin_tab_scope_lifetime_and_no_browser_authority(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertIn("Pair this tab", self.request("/", None, headers={"Sec-Fetch-Site": "none"}))
        for path in ("/page.js", "/preview.js", "/preview.css", "/tokens.css"):
            self.assertTrue(self.request(path, None))
        for path in ("/?grant=" + SECRET, "/approval", "/read", "/.git/config"):
            self.request(path, None, 403)
        for altered in ({"Origin": "http://127.0.0.1:1"}, {"Origin": "https://" + self.server.origin[7:]},
                        {"Origin": "null"}, {"Host": "other.invalid"}, {"Sec-Fetch-Site": "same-site"},
                        {"Sec-Fetch-Dest": "iframe"}, {"Sec-Fetch-Mode": "cors"}, {"Content-Type": "text/plain"}):
            self.request("/pair", {}, 403, headers=self.headers | altered)
        self.request("/pair", {}, 403, headers={})
        pair, first = self.begin()
        other, second = self.begin()
        self.assertNotEqual(pair, other)
        for path in ("/pair", "/claim", "/read", "/allow", "/approve", "/issue", "/start", "/revoke"):
            self.request(path, pair, 403)
        self.assertFalse(self.server.grants)
        self.assertTrue(self.server.authorize(pair["code"]))
        # Only the original pending reply delivers approval, even if a second tab has the whole message.
        for path in ("/pair", "/claim", "/read", "/access"):
            self.request(path, pair, 403)
        auth = json.loads(first.read())
        self.assertEqual(auth.pop("status"), "approved")
        self.assertGreater(auth.pop("ttl"), 0)
        self.assertEqual(len(self.server.grants), 1)
        body = auth | {"serial": 1, "edit": {}}
        for key in (*auth, "actor", "repo", "delivery", "revision", "action"):
            self.request("/read", body | {key: SECRET}, 403)
        for key in ("Origin", "Host"):
            self.request("/read", body, 403, headers=self.headers | {key: "http://127.0.0.1:7"})
        self.request("/read", body | {"proof": other["code"]}, 403)
        self.request("/read", body | {"edit": {"preferences": {"permissions": ["assign"]}}}, 403)
        self.assertEqual(self.request("/read", body)["view"]["outcome"]["summary"], "Sell on credit")
        self.request("/read", body, 403)
        self.request("/access", auth)
        self.server.revoke()
        self.request("/access", auth, 403)
        self.request("/read", body | {"serial": 2}, 403)
        self.assertFalse(self.server.authorize(other["code"]))
        self.assertEqual(json.loads(second.read()), {"status": "denied"})
        expired, pending = self.begin()
        self.clock += 100
        self.assertFalse(self.server.authorize(expired["code"]))
        self.assertEqual(json.loads(pending.read()), {"status": "denied"})
        again = self.allow()
        self.clock += 301
        self.request("/read", again | {"serial": 1, "edit": {}}, 403)
        self.assertEqual(self.context, self.before)

        # Even a fully paired client on a different loopback port cannot cross over.
        current = self.allow()
        self.request("/access", current)
        with self.reader.preview_dashboard.Dashboard(lambda: self.context, self.reader.rehearsal, {}) as another:
            self.assertNotEqual(another.origin, self.server.origin)
            self.request("/pair", {}, 403, headers=self.headers | {"Origin": another.origin})
            self.assertEqual(another.request("/access", current)[0], 403)
            self.assertFalse(another.authorize(pair["code"]))

    def test_current_proposal_only_and_revoke_during_read(self):
        pair, pending = self.begin()
        self.context["sourceRevision"] = SECRET
        self.assertTrue(self.server.authorize(pair["code"]))
        self.assertEqual(json.loads(pending.read()), {"status": "stale"})
        self.context = copy.deepcopy(self.before)
        self.request("/claim", pair, 403)
        # A second committed proposal with the same review slug still needs a separate grant.
        first = self.allow()
        with contextlib.chdir(self.shop.root):
            self.context = self.reader.read_context(self.other_plan, "codex")
        self.assertEqual(self.context["source"]["head"], self.before["source"]["head"])
        self.assertEqual(self.context["source"]["delivery"], self.before["source"]["delivery"])
        self.assertNotEqual(self.context["source"]["identity"], self.before["source"]["identity"])
        self.assertFalse(self.context["observed"])
        self.request("/read", first | {"serial": 1, "edit": {}}, 409)
        self.context = copy.deepcopy(self.before)
        for field in ("identity", "plan", "record", "delivery", "host", "head", "target", "version"):
            auth = self.allow()
            self.context["source"][field] = "a-different-proposal"
            self.request("/read", auth | {"serial": 1, "edit": {}}, 409)
            self.context = copy.deepcopy(self.before)
            self.request("/read", auth | {"serial": 2, "edit": {}}, 403)
        auth = self.allow()
        self.context["sourceRevision"] = SECRET
        self.request("/read", auth | {"serial": 1, "edit": {}}, 409)
        self.context = copy.deepcopy(self.before)
        # An earlier read might still be in flight. A valid TTL cannot make its old facts current.
        auth = self.allow()
        prior = self.request("/read", auth | {"serial": 1, "edit": {}})
        self.assertIn(self.private_reason, json.dumps(prior))
        self.assertEqual(self.request("/access", auth)["sourceRevision"], prior["view"]["sourceRevision"])
        self.context["sourceRevision"] = "observation-expired"
        self.request("/access", auth, 409)
        self.context = copy.deepcopy(self.before)
        self.request("/access", auth, 403)
        auth = self.allow()
        with mock.patch.object(self.server, "read", side_effect=ValueError("registration changed")):
            self.request("/access", auth, 503)
        self.request("/access", auth, 403)
        auth = self.allow()
        engine = self.reader.rehearsal
        original = engine.compare
        # A successful discard retires a comparison still in flight, without ending access.
        baseline = self.request("/read", auth | {"serial": 1, "edit": {}})
        edit = {"preferences": {"assurance": "thorough"}}
        edited = self.request("/read", auth | {"serial": 2, "edit": edit})
        self.assertNotEqual(edited["presentation"]["checks"], baseline["presentation"]["checks"])
        self.assertEqual(self.request("/read", auth | {"serial": 3, "edit": edit}), edited)

        def discard(context, choices):
            result = original(context, choices)
            if choices:
                self.assertEqual(self.server.request("/read", auth | {"serial": 5, "edit": {}}), (200, baseline))
            return result

        with mock.patch.object(engine, "compare", side_effect=discard):
            self.request("/read", auth | {"serial": 4, "edit": edit}, 403)
        self.assertEqual(self.request("/read", auth | {"serial": 6, "edit": {}}), baseline)
        self.assertEqual(self.context, self.before)
        self.assertFalse(self.shop.marker.exists())

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            self.server.revoke()
            return result

        with mock.patch.object(engine, "compare", side_effect=revoke):
            self.request("/read", auth | {"serial": 7, "edit": {}}, 403)
        self.request("/access", auth, 403)

    def test_private_draft_and_tab_identity_stay_out_of_logs_shared_and_archived_records(self):
        from tests.test_delivery_views_snapshots import preview_copies
        stream = io.StringIO()
        private = self.private_reason
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            session = self.allow()
            edit = {"preferences": {"intelligence": "quality", "assurance": "thorough"}}
            result = self.request("/read", session | dict(edit=edit, serial=1))
            self.assertIn(private, json.dumps(result["view"]))
            self.assertEqual(result["view"]["draft"], edit)
            success = stream.getvalue()
            self.request("/?grant=" + session["grant"], None, 403)
            self.request("/read", session | dict(edit=edit, serial=1), 403)
            with mock.patch.object(self.server, "read", side_effect=OSError(private)):
                self.request("/read", session | dict(edit=edit, serial=2), 503)
            failure = stream.getvalue()[len(success):]
        public = "visible-outcome-marker"
        copies = preview_copies(self.reader.flow, self.shop.root, public)
        for name, text in copies.items():
            self.assertIn(public, text, name)
        for name, text in {**copies, "successful log": success, "failed log": failure}.items():
            for value in (private, result["view"]["revision"], session["grant"], session["proof"]):
                with self.subTest(sink=name):
                    self.assertNotIn(value, text)
                    with self.assertRaises(AssertionError):
                        self.assertNotIn(value, text + value)

    def test_same_installed_comparison_and_discard_without_effects(self):
        from tests.test_run_delivery_plan_preview import files_of
        before = files_of(self.shop.root)
        auth = self.allow()
        serial = 0

        def view(edit):
            nonlocal serial
            serial += 1
            result = self.request("/read", auth | dict(serial=serial, edit=edit))
            self.assertNotIn(auth["proof"], json.dumps(result))
            self.assertNotIn(auth["grant"], json.dumps(result))
            self.assertEqual(result["presentation"]["signoffs"], ["Sign-off pending — A supervisor checks the totals."])
            self.assertEqual(result["presentation"], self.reader.rehearsal.presentation(result["view"]))
            return result["view"]

        original = view(None)
        self.assertEqual(original, self.shop.read())
        for name, example in self.shop.examples["installed"].items():
            prefs = example["preferences"]
            reply = view({"preferences": prefs})
            self.assertEqual(reply, self.shop.read(*[part for k, v in prefs.items() for part in ("--" + k, v)]))
            story = reply["stories"][0 if name == "filter" else 1]
            self.assertEqual(story["proposal"]["choices"], example["choices"])
            self.assertEqual(story["asks"], example["approvals"])
        self.assertEqual(view({"useRepositorySettings": True}), self.shop.read("--project"))
        self.assertEqual(view({}), original)
        self.assertEqual(self.context, self.before)
        self.assertEqual(files_of(self.shop.root), before)
        self.assertFalse(self.shop.marker.exists())


@unittest.skipIf(os.name == "nt", "A trusted foreground terminal requires POSIX.")
class PairedDecisionTests(unittest.TestCase):
    """Use the same real loopback transport probes as the read-only pairing."""

    run_quietly = True
    request, begin = PairedPreviewTests.request, PairedPreviewTests.begin

    def setUp(self):
        from tests import test_run_delivery_questions as questions
        import decisions
        self.decisions = decisions
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory())) / "state"
        decisions.state.init(self.state, "Public progress")
        decisions.state.append_journal(self.state, kind="record.started", data={"base": {"ref": "main", "head": HEAD}})
        self.region = dict(lane="lane-1", path="src/view.py", baseHead=HEAD, start=1, end=2)
        decisions.state.patch(self.state, version=1, writer="lead", changes={
            "laneOwnership": {"lane-1": [], "lane-2": []}, "laneRegions": [self.region]})
        self.lead = questions.private_lead(self, self.state)
        self.details = questions.private_question()
        self.clock = 100
        self.start_panel(self.lead.ask(self.details))

    def start_panel(self, number):
        self.number = number
        self.server = self.decisions.QuestionDashboard(self.lead, number, clock=lambda: self.clock)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.revoke)
        self.headers = {"Origin": self.server.origin, "Content-Type": "application/json",
                        "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "same-origin", "Sec-Fetch-Dest": "empty"}

    def pair(self, answer=False):
        pair, reply = self.begin()
        approve = self.server.authorize_answer if answer else self.server.authorize
        self.assertTrue(approve(pair["code"]))
        self.assertFalse(approve(pair["code"]))
        proof = json.loads(reply.read())
        self.assertEqual(proof.pop("status"), "approved")
        self.assertGreater(proof.pop("ttl"), 0)
        return proof

    def preview(self, proof, serial=1):
        return self.request("/read", proof | dict(serial=serial, edit=None))["view"]

    def confirm(self, proof, serial=1):
        view = self.preview(proof, serial)
        return proof | dict(question=self.number, revision=view["revision"], serial=serial,
                            choice="wait", confirmation=view["controls"]["wait"])

    def test_restricted_questions_only_send_safe_status_to_both_pairing_roles(self):
        self.authority["route"] = {"sessionOnly": [self.details["reason"]]}
        self.start_panel(self.lead.ask(self.details))
        viewer, actor = self.pair(), self.pair(True)
        direct = self.lead.read(self.number, direct=True)
        revision = direct["revision"]
        for serial, status in enumerate(("open", "accepted", "recorded"), 1):
            if status == "accepted":
                with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                        self.assertRaises(OSError):
                    self.lead.answer(self.number, revision, "session", "wait")
            elif status == "recorded":
                self.lead.answer(self.number, revision, "session", "wait")
            original = self.lead.read(self.number, direct=True)
            self.assertEqual(original["status"], status)
            self.assertIn("private-answer", json.dumps(original))
            for proof in (viewer, actor):
                view = self.preview(proof, serial)
                self.assertEqual(view["status"], status)
                self.assertEqual(view["controls"], {})
                self.assertIn("original terminal", view["unavailable"])
                self.assertEqual(view["reference"], direct["reference"])
                for key in ("options", "recommendation", "text", "receipt", "continues", "headline", "title"):
                    self.assertNotIn(key, view)
                for marker in ("private-answer", "private-intent", "private-reason", "private-lead",
                               "replan", self.decisions.account()):
                    self.assertNotIn(marker, json.dumps(view))
                self.request("/answer", proof | dict(question=self.number, revision=revision, choice="wait",
                                                      confirmation="forged", serial=serial), 403)
            self.assertEqual(self.lead.read(self.number, direct=True), original)

    def test_the_terminal_owns_its_pending_answer_even_when_a_tab_can_answer(self):
        actor = self.pair(True)
        old = self.confirm(actor)
        with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                self.assertRaises(OSError):
            self.lead.answer(self.number, old["revision"], "session", "wait")
        self.request("/answer", old, 403)
        pending = self.preview(actor, 2)
        self.assertEqual((pending["status"], pending["controls"]), ("accepted", {}))
        self.assertIn("original", pending["unavailable"])
        receipt = self.lead.answer(self.number, old["revision"], "session", "wait")
        self.assertEqual(self.preview(actor, 3)["receipt"], receipt)

    def test_a_session_restriction_at_acceptance_survives_restoring_the_policy_for_both_roles(self):
        original = self.lead.read(self.number)
        self.assertFalse(original["restricted"])
        actor = self.pair(True)
        old = self.confirm(actor)
        restricted = {"sessionOnly": [self.details["reason"]]}
        for status in ("accepted", "recorded"):
            with mock.patch.dict(self.authority, route=restricted):
                revision = self.lead.read(self.number, direct=True)["revision"]
                if status == "accepted":
                    with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=OSError), \
                            self.assertRaises(OSError):
                        self.lead.answer(self.number, revision, "session", "wait")
                else:
                    self.lead.answer(self.number, revision, "session", "wait")
                secret = self.lead.read(self.number, direct=True)["receipt"]
            if status == "accepted":
                self.request("/answer", old, 403)
                self.request("/access", actor, 409)
            self.server.revoke()
            self.start_panel(self.number)
            for proof in (self.pair(), self.pair(True)):
                public = self.preview(proof)
                self.assertEqual((public["status"], public["controls"]), (status, {}))
                self.assertTrue(public["restricted"])
                self.assertIn("original terminal", public["unavailable"])
                for field in ("receipt", "options", "text", "recommendation"):
                    self.assertNotIn(field, public)
                for value in ("private-answer", "private-intent", "replan", secret["operation"], secret["choice"]):
                    self.assertNotIn(value, json.dumps(public))
            self.assertEqual(self.lead.read(self.number, direct=True)["receipt"], secret)
        self.assertEqual(sum(e["kind"] == "question.answered" for e in self.decisions.state.read_journal(self.state)), 1)

    def test_a_head_change_after_acceptance_blocks_old_controls_and_only_the_original_retry_can_complete(self):
        actor = self.pair(True)
        old = self.confirm(actor)
        before = self.decisions.state.show(self.state)
        save, head = self.decisions.persist, self.authority["head"]

        def changed(*args):
            save(*args)
            self.authority["head"] = "d" * 40

        with mock.patch.object(self.decisions, "persist", side_effect=changed):
            self.request("/answer", old, 409)
        self.request("/access", actor, 403)
        self.start_panel(self.number)
        stale = self.preview(self.pair(True))
        self.assertEqual((stale["status"], stale["controls"]), ("accepted", {}))
        self.assertIn("original terminal", stale["unavailable"])
        self.assertNotEqual(stale["receipt"]["revision"], stale["revision"])
        self.assertEqual(self.decisions.state.show(self.state), before)
        self.authority["head"] = head
        self.start_panel(self.number)
        actor = self.pair(True)
        pending = self.preview(actor)
        self.assertEqual(list(pending["controls"]), ["wait"])
        self.assertEqual(stale["receipt"], pending["receipt"])
        request = actor | dict(question=self.number, serial=1, revision=pending["revision"],
                               choice="wait", confirmation=pending["controls"]["wait"])
        self.request("/answer", request | dict(choice="replan"), 403)
        self.assertEqual(self.request("/answer", request), {"status": "recorded"})
        self.request("/answer", request, 403)
        recorded = self.preview(actor, 2)["receipt"]
        self.assertEqual(recorded["operation"], pending["receipt"]["operation"])
        self.assertEqual(self.lead.read(self.number)["receipt"], recorded)
        self.assertEqual(len(self.decisions.state.read_journal(self.state)), len(before["journal"]) + 1)

    def test_a_reopen_invalidates_the_pre_close_pairing(self):
        actor = self.pair(True)
        old = self.confirm(actor)
        state = self.decisions.state
        close = state.append_journal(self.state, kind="delivery.closed", data={})
        state.close_finished(self.state, entry=close["id"])
        state.append_journal(self.state, kind="lane.assigned", lane="lane-1", subject="APP-1", data={"title": "Next"})
        before = state.show(self.state)
        self.request("/answer", old, 409)
        self.request("/access", actor, 403)
        self.assertEqual(state.show(self.state), before)
        self.start_panel(self.number)
        fresh = self.confirm(self.pair(True))
        self.assertNotEqual(fresh["revision"], old["revision"])
        self.request("/answer", fresh)
        self.assertEqual(self.lead.read(self.number)["receipt"]["revision"], fresh["revision"])

    def test_the_served_page_pairs_refreshes_and_sends_its_own_confirmation_to_the_real_writer(self):
        # Supply only the browser transport jsdom lacks. Let the served scripts own every request body.
        import select
        script = """
            import { JSDOM } from "jsdom";
            import { request } from "node:http";
            import { Readable } from "node:stream";
            const origin = process.argv[1];
            let receipt;
            const dom = await JSDOM.fromURL(origin + "/", {
              resources: "usable", runScripts: "dangerously", pretendToBeVisual: true,
              beforeParse(w) {
                w.matchMedia = () => ({matches: true});
                w.scrollTo = () => {};
                w.TextDecoder = TextDecoder;
                w.fetch = async (path, options) => {
                  const headers = {...options.headers, Origin: origin, "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": options.mode, "Sec-Fetch-Dest": "empty",
                    "Content-Length": Buffer.byteLength(options.body)};
                  const response = await new Promise((resolve, reject) => {
                    const req = request(origin + path, {method: options.method, headers}, res =>
                      resolve(new Response(Readable.toWeb(res), {status: res.statusCode})));
                    req.on("error", reject);
                    req.end(options.body);
                  });
                  if (path === "/read") receipt = (await response.clone().json()).view.receipt;
                  return response;
                };
              }
            });
            const w = dom.window, d = w.document, get = id => d.getElementById(id);
            const until = async ready => {
              const end = Date.now() + 6000;
              while (!ready()) {
                if (Date.now() > end) throw new Error("The decision page did not reach the next step.");
                await new Promise(resolve => setTimeout(resolve, 10));
              }
            };
            try {
              await until(() => d.readyState === "complete");
              get("pair").click();
              await until(() => !get("code").hidden && get("code").textContent);
              console.log(get("code").textContent);
              await until(() => get("option-wait"));
              get("option-wait").click();
              const previous = get("confirm");
              get("refresh").click();
              await until(() => get("confirm") && get("confirm") !== previous);
              get("confirm").click();
              await until(() => get("receipt"));
              console.log(JSON.stringify({receipt, text: get("receipt").textContent}));
            } finally { w.close(); }
        """
        with subprocess.Popen(["node", "--input-type=module", "-e", script, self.server.origin],
                              cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as page:
            try:
                self.assertTrue(select.select([page.stdout], [], [], 15)[0], "The tab did not pair.")
                code = page.stdout.readline().strip()
                if code:
                    self.assertTrue(self.server.authorize_answer(code))
                out, errors = page.communicate(timeout=20)
            finally:
                if page.poll() is None:
                    page.kill()
        self.assertEqual(page.returncode, 0, errors)
        rendered = json.loads(out)
        receipt = self.lead.read(self.number)["receipt"]
        self.assertEqual(rendered["receipt"], receipt)
        self.assertEqual((receipt["via"], receipt["choice"]), ("dashboard", "wait"))
        for value in (receipt["by"], receipt["appliedBy"], receipt["revision"], receipt["operation"], "paired dashboard"):
            self.assertIn(value, rendered["text"])
        self.assertEqual(sum(e["kind"] == "question.answered" for e in self.decisions.state.read_journal(self.state)), 1)

    def test_an_answer_is_bound_to_the_origin_question_choice_and_one_display_of_one_tab(self):
        viewer, actor, other = self.pair(), self.pair(True), self.pair(True)
        self.assertEqual(self.preview(viewer)["controls"], {})
        self.assertIn("Pair this tab", self.request("/", None))
        self.assertIn("Confirm", self.request("/decisions.js", None))
        body = self.confirm(actor)
        before = self.decisions.state.show(self.state)
        for change in (viewer, other, {"question": self.number + 1}, {"choice": "replan"}, {"choice": "wait "},
                       {"by": SECRET}, {"command": SECRET}, {"revision": SECRET}, {"scope": SECRET},
                       {"confirmation": SECRET}, {"serial": True}, {"serial": 0}, {"grant": "expired"}):
            self.request("/answer", body | change, 403)
        for headers in ({"Sec-Fetch-Dest": "iframe"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Origin": "null"}, {"Origin": "http://127.0.0.1:1"}, {"Host": "elsewhere.invalid"}):
            self.request("/answer", body, 403, headers=self.headers | headers)
        newer = self.confirm(actor, 2)
        self.request("/answer", body, 403)
        self.assertEqual(self.decisions.state.show(self.state), before)
        self.assertEqual(self.request("/answer", newer), {"status": "recorded"})
        self.request("/answer", newer, 403)
        receipt = self.preview(actor, 3)["receipt"]
        self.assertEqual(receipt["via"], "dashboard")
        self.assertEqual(self.lead.read(self.number)["receipt"], receipt)
        self.assertEqual(self.preview(other)["receipt"], receipt)
        self.assertEqual(len(self.decisions.state.read_journal(self.state)), len(before["journal"]) + 1)
        self.assertNotIn(newer["confirmation"], json.dumps(receipt))

    def test_revocation_and_expiry_win_even_after_http_validation_and_before_writer_admission(self):
        before = self.decisions.state.show(self.state)
        original = self.lead.answer
        for invalidate in (self.server.revoke, lambda: setattr(self, "clock", self.clock + 301)):
            actor = self.pair(True)
            body = self.confirm(actor)
            def arrive(*args, **kwargs):
                invalidate()
                return original(*args, **kwargs)
            with mock.patch.object(self.lead, "answer", side_effect=arrive) as reached:
                self.request("/answer", body, 403)
            reached.assert_called_once()
            self.request("/access", actor, 403)
            self.assertEqual(self.decisions.state.show(self.state), before)
        for field in ("delivery", "repository", "head", "policy"):
            actor = self.pair(True)
            body = self.confirm(actor)
            with mock.patch.dict(self.authority, {field: SECRET}):
                self.request("/answer", body, 409)
            self.request("/access", actor, 403)
            self.assertEqual(self.decisions.state.show(self.state), before)
        self.request("/answer", self.confirm(self.pair(True)))
        self.assertEqual(self.lead.read(self.number)["status"], "recorded")

    def test_a_revoked_or_expired_grant_cannot_commit_an_already_accepted_answer(self):
        before = self.decisions.state.show(self.state)
        persist = self.decisions.persist
        operation = None
        for invalidate in (self.server.revoke, lambda: setattr(self, "clock", self.clock + 301)):
            actor = self.pair(True)
            body = self.confirm(actor)

            def interrupt(*args):
                persist(*args)
                invalidate()

            with mock.patch.object(self.decisions, "persist", side_effect=interrupt) as saved:
                self.request("/answer", body, 403)
            saved.assert_called_once()
            self.assertEqual(self.decisions.state.show(self.state), before)
            receipt = self.lead.read(self.number)["receipt"]
            self.assertEqual(receipt["status"], "accepted")
            self.assertNotIn("effectAt", receipt)
            operation = operation or receipt["operation"]
            self.assertEqual(operation, receipt["operation"])
        current = self.pair(True)
        self.request("/answer", self.confirm(current))
        done = self.preview(current, 2)["receipt"]
        self.assertEqual((done["operation"], done["status"]), (operation, "recorded"))

    def test_admitting_a_new_read_retires_previous_controls_even_before_the_new_reply_is_ready(self):
        from concurrent.futures import ThreadPoolExecutor
        actor = self.pair(True)
        body = self.confirm(actor)
        before = self.decisions.state.show(self.state)
        arrived, resume = threading.Event(), threading.Event()
        read = self.server.read

        def delayed():
            arrived.set()
            self.assertTrue(resume.wait(8))
            return read()

        with ThreadPoolExecutor() as workers, mock.patch.object(self.server, "read", side_effect=delayed):
            pending = workers.submit(self.preview, actor, 2)
            try:
                self.assertTrue(arrived.wait(8))
                self.request("/answer", body, 403)
                self.request("/answer", body | {"serial": 2}, 403)
                self.assertEqual(self.decisions.state.show(self.state), before)
            finally:
                resume.set()
            current = pending.result()
        self.assertNotEqual(body["confirmation"], current["controls"]["wait"])
        self.request("/answer", body | {"serial": 2, "confirmation": current["controls"]["wait"]})
        self.assertEqual(self.lead.read(self.number)["status"], "recorded")

    def test_a_region_claim_changed_after_preview_retires_the_tab_without_accepting_an_answer(self):
        actor = self.pair(True)
        confirm = self.confirm(actor)
        state = self.decisions.state
        state.patch(self.state, version=state.read_state(self.state)["version"], writer="lead", changes={
            "laneRegions": [dict(self.region, lane="lane-2")]})
        before = state.show(self.state)
        self.request("/answer", confirm, 409)
        self.request("/access", actor, 403)
        self.assertEqual(state.show(self.state), before)
        current = self.lead.read(self.number)
        self.assertEqual(current["status"], "open")
        self.assertNotEqual(current["revision"], confirm["revision"])
        self.assertEqual(self.lead.answer(self.number, current["revision"], "session", "wait")["status"], "recorded")

    def test_opposite_terminal_and_http_responses_reach_the_same_writer_and_only_one_can_win(self):
        from concurrent.futures import ThreadPoolExecutor
        actor = self.pair(True)
        body = self.confirm(actor)
        original = self.lead.answer
        race = threading.Barrier(2, timeout=5)

        def together(*args, **kwargs):
            race.wait()
            return original(*args, **kwargs)

        def terminal():
            try:
                return self.lead.answer(self.number, body["revision"], "session", "replan")
            except self.decisions.Refused:
                return None

        with mock.patch.object(self.lead, "answer", side_effect=together), ThreadPoolExecutor() as workers:
            direct = workers.submit(terminal)
            connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
            self.addCleanup(connection.close)
            connection.request("POST", "/answer", json.dumps(body), self.headers)
            response = connection.getresponse()
            response.read()
            winner = direct.result()
        self.assertEqual(response.status, 403 if winner else 200)
        receipt = self.preview(actor, 2)["receipt"]
        self.assertEqual(receipt, self.lead.read(self.number)["receipt"])
        self.assertEqual(receipt["choice"], "replan" if winner else "wait")
        self.assertEqual(receipt["revision"], body["revision"])
        self.assertEqual(receipt["appliedBy"], self.authority["lead"])
        self.assertEqual(receipt["actor"], self.decisions.account())
        self.assertEqual(sum(e["kind"] == "question.answered" for e in self.decisions.state.read_journal(self.state)), 1)

    def test_an_unavailable_writer_and_a_denial_never_echo_the_request_or_log_the_receipt(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            actor = self.pair(True)
            body = self.confirm(actor)
            self.request("/answer", body | {"choice": SECRET}, 403)
            with mock.patch.object(self.lead, "answer", side_effect=OSError(SECRET)):
                failure = self.request("/answer", body, 503)
            self.assertEqual(self.lead.read(self.number)["status"], "open")
            self.request("/answer", self.confirm(actor, 2))
            receipt = self.preview(actor, 3)["receipt"]
        diagnostics = output.getvalue() + json.dumps(failure)
        for item in (SECRET, body["confirmation"], actor["grant"], actor["proof"], receipt["operation"],
                     receipt["actor"], receipt["answer"], receipt["appliedBy"]):
            self.assertNotIn(item, diagnostics)


if __name__ == "__main__":
    unittest.main()
