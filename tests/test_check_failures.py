from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import agent_skills


ROOT = Path(__file__).resolve().parents[1]
# The product under test: this repository, or the extracted release candidate that
# qualification puts first on the path, so its shipped scripts are the ones exercised.
PRODUCT_ROOT = Path(agent_skills.__file__).resolve().parents[1]
SCRIPTS = PRODUCT_ROOT / "skills/orchestrate-work/scripts"
SCHEMAS = PRODUCT_ROOT / "skills/orchestrate-work/references/schemas.json"
REGISTRY = PRODUCT_ROOT / "skills/orchestrate-work/references/journal-kinds.json"
FIXTURES = ROOT / "tests/fixtures/check-failures"


def _load(name: str):
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


check_failures = _load("check_failures")
delivery_state = _load("delivery_state")

JUNIT = {"path": "report.xml", "format": "junit"}
DIRECT = {"path": "failures.json", "format": "check-failures/1"}


def parsed(name: str, report: dict | None = None) -> dict:
    return check_failures.parse((FIXTURES / name).read_bytes(), report or JUNIT)


def junit_of(cases: str) -> bytes:
    return f'<?xml version="1.0"?><testsuite name="s">{cases}</testsuite>'.encode()


class JunitReaderTests(unittest.TestCase):
    """Each runner's own JUnit report reads into one shape, with titles made once by the reader."""

    def test_a_vitest_report_names_its_failure_by_title_and_file_with_totals(self) -> None:
        found = parsed("vitest.xml")
        self.assertEqual(found["totals"], {"ran": 3, "failed": 1, "skipped": 1})
        self.assertEqual(found["failures"], [{
            "id": "src/sum.test.ts.sum > handles negative numbers",
            "title": "sum > handles negative numbers",
            "where": {"file": "src/sum.test.ts"},
            "message": "expected -2 to be -3 // Object.is equality",
        }])
        self.assertNotIn("unread", found)

    def test_a_bun_report_names_its_failure_with_the_line_bun_gives(self) -> None:
        found = parsed("bun.xml")
        self.assertEqual(found["totals"], {"ran": 3, "failed": 1, "skipped": 1})
        self.assertEqual(found["failures"], [{
            "id": "sum.handles negative numbers",
            "title": "handles negative numbers",
            "where": {"file": "sum.test.ts", "line": 7},
            "message": "expect(received).toBe(expected)",
        }])

    def test_a_pytest_report_splits_an_identifier_into_words_and_keeps_its_cases(self) -> None:
        found = parsed("pytest.xml")
        self.assertEqual(found["totals"], {"ran": 5, "failed": 3, "skipped": 1})
        self.assertEqual([failure["id"] for failure in found["failures"]], [
            "tests.test_sum.test_handles_negative_numbers", "tests.test_sum.test_rounds",
            "tests.test_sum.test_reads_config"])
        negative, rounds, config = found["failures"]
        self.assertEqual(negative["title"], "Handles negative numbers")
        self.assertEqual(negative["message"], "assert -2 == -3")
        self.assertNotIn("where", negative)
        # Parameters of one test are its sub-cases: the one that failed is named, the one that passed is not.
        self.assertEqual(rounds["cases"], ["0.1-0.2"])
        self.assertEqual(rounds["title"], "Rounds")
        # An error counts as a failure, with its own message.
        self.assertEqual(config["message"], 'failed on setup with "FileNotFoundError: config.toml"')

    def test_a_jest_report_takes_its_worded_name_as_the_title_and_the_body_as_the_message(self) -> None:
        found = parsed("jest.xml")
        self.assertEqual(found["totals"], {"ran": 3, "failed": 1, "skipped": 0})
        self.assertEqual(found["failures"], [{
            "id": "sum handles negative numbers", "title": "sum handles negative numbers",
            "message": "Error: expect(received).toBe(expected) // Object.is equality"}])

    def test_a_case_without_a_file_takes_its_nearest_suite_s(self) -> None:
        found = check_failures.parse(junit_of(
            '<testsuite name="outer" file="outer.test.ts">'
            '<testsuite name="inner" file="inner.test.ts">'
            '<testcase classname="c" name="test_nested"><failure/></testcase></testsuite>'
            '<testcase classname="c" name="test_outer"><failure/></testcase>'
            '<testcase classname="c" name="test_own" file="own.test.ts"><failure/></testcase>'
            '<testcase classname="c" name="test_empty" file=""><failure/></testcase></testsuite>'
            '<testcase classname="c" name="test_bare"><failure/></testcase>'), JUNIT)
        self.assertEqual({failure["id"]: failure.get("where") for failure in found["failures"]}, {
            # The nearest suite that names a file, not an outer one.
            "c.test_nested": {"file": "inner.test.ts"},
            "c.test_outer": {"file": "outer.test.ts"},
            # A case's own file comes first.
            "c.test_own": {"file": "own.test.ts"},
            # An empty file is none: the suite's is taken.
            "c.test_empty": {"file": "outer.test.ts"},
            # No suite above it names one, and its classname is no path: no file.
            "c.test_bare": None,
        })

    def test_a_name_that_starts_with_its_classname_is_the_id_and_any_other_is_joined_to_it(self) -> None:
        found = check_failures.parse(junit_of(
            '<testcase classname="sum" name="sum handles negative numbers"><failure/></testcase>'
            '<testcase classname="suite.Case" name="test_x"><failure/></testcase>'
            '<testcase classname="same" name="same"><failure/></testcase>'
            '<testcase classname="test" name="test_prefix"><failure/></testcase>'
            '<testcase classname="x" name="test_x"><failure/></testcase>'
            '<testcase classname="Sum" name="sum twice"><failure/></testcase>'
            '<testcase classname="k"><failure/></testcase>'
            '<testcase name="alone"><failure/></testcase>'), JUNIT)
        self.assertEqual([failure["id"] for failure in found["failures"]], [
            "sum handles negative numbers",
            "suite.Case.test_x",
            "same",
            # The rule is a plain prefix of the name, not a word of it.
            "test_prefix",
            # Containing the classname is not starting with it, and the prefix is matched case and all.
            "x.test_x",
            "Sum.sum twice",
            # A classname with no name is the id alone, never "k.".
            "k",
            "alone",
        ])

    def test_a_rerun_template_fills_each_failure_s_command_and_a_missing_field_leaves_none(self) -> None:
        report = {**JUNIT, "rerun": ["npx", "vitest", "run", "{file}", "-t", "{name}"]}
        self.assertEqual(parsed("vitest.xml", report)["failures"][0]["rerun"],
                         "npx vitest run src/sum.test.ts -t 'sum > handles negative numbers'")
        # Jest names no file, so its failure has no command and is offered by its id alone.
        self.assertNotIn("rerun", parsed("jest.xml", report)["failures"][0])
        both = {**JUNIT, "rerun": ["pytest", "{classname}::{name}", "--id={id}"]}
        self.assertEqual(parsed("pytest.xml", both)["failures"][0]["rerun"],
                         "pytest tests.test_sum::test_handles_negative_numbers "
                         "--id=tests.test_sum.test_handles_negative_numbers")

    def test_eleven_failures_list_ten_and_count_one_and_eleven_cases_list_ten(self) -> None:
        found = check_failures.parse(junit_of("".join(
            f'<testcase classname="c" name="test_{n}"><failure message="no"/></testcase>' for n in range(11))), JUNIT)
        self.assertEqual(len(found["failures"]), 10)
        self.assertEqual(found["more"], 1)
        self.assertEqual(found["totals"], {"ran": 11, "failed": 11, "skipped": 0})
        cases = check_failures.parse(junit_of("".join(
            f'<testcase classname="c" name="test_x[{n}]"><failure/></testcase>' for n in range(11))), JUNIT)
        self.assertEqual(cases["failures"][0]["cases"], [str(n) for n in range(10)])
        self.assertEqual(cases["failures"][0]["moreCases"], 1)
        self.assertNotIn("more", cases)

    def test_every_string_is_cut_to_the_length_the_schema_states(self) -> None:
        long = "x" * 9000
        found = check_failures.parse(junit_of(
            f'<testcase classname="{long}" name="t y{long}" file="{long}"><failure message="{long}"/></testcase>'),
            {**JUNIT, "rerun": ["run", "{id}"]})
        failure = found["failures"][0]
        limits = check_failures.LIMITS
        self.assertEqual(len(failure["id"]), limits["id"])
        self.assertEqual(len(failure["title"]), limits["title"])
        self.assertEqual(len(failure["where"]["file"]), limits["file"])
        self.assertEqual(len(failure["message"]), limits["message"])
        self.assertEqual(len(failure["rerun"]), limits["rerun"])
        self.assertTrue(failure["title"].endswith("…"))

    def test_a_report_s_text_is_one_line_with_no_control_characters(self) -> None:
        found = check_failures.parse(junit_of(
            '<testcase classname="c" name="adds&#10;two&#9; numbers"><failure message="&#10;&#10;first&#10;second"/></testcase>'),
            JUNIT)
        failure = found["failures"][0]
        self.assertEqual(failure["title"], "adds two numbers")
        self.assertEqual(failure["message"], "first")
        self.assertEqual(failure["id"], "c.adds two numbers")
        direct = check_failures.parse(json.dumps({"version": "check-failures/1", "failures": [
            {"id": "t.a", "title": "red\u001b[31m text", "rerun": "run t.a\nrm -rf /"}]}).encode(), DIRECT)
        self.assertEqual(direct["failures"][0]["title"], "red[31m text")
        # A command is one line: what follows a line break is never offered to copy.
        self.assertEqual(direct["failures"][0]["rerun"], "run t.a")


class DirectReaderTests(unittest.TestCase):
    """A runner can write the shape itself, as check-failures/1."""

    def test_a_check_failures_file_reads_as_written_with_a_title_made_where_it_gives_none(self) -> None:
        found = parsed("direct.json", DIRECT)
        self.assertEqual(found["totals"], {"ran": 40, "failed": 2, "skipped": 1})
        first, second = found["failures"]
        self.assertEqual(first["title"], "Handles negative numbers")
        self.assertEqual(first["where"], {"file": "tests/test_sum.py", "line": 9})
        self.assertEqual(first["cases"], ["sign='minus'", "sign='both'"])
        self.assertEqual(first["rerun"],
                         ".venv/bin/python -B -m unittest tests.test_sum.SumTests.test_handles_negative_numbers")
        self.assertEqual(second["title"], "Rounds floats to the nearest cent")
        self.assertNotIn("unread", found)

    def test_a_file_holding_several_checks_gives_each_its_own_part_and_only_a_named_check_reads_one(self) -> None:
        document = {"version": "check-failures/1", "checks": {
            "web": {"failures": [{"id": "web.test_one"}], "more": 2, "totals": {"ran": 5, "failed": 3}},
            "api": {"failures": []}}}
        data = json.dumps(document).encode()
        self.assertEqual(check_failures.parse(data, DIRECT, check="web"),
                         {"failures": [{"id": "web.test_one", "title": "One"}], "more": 2,
                          "totals": {"ran": 5, "failed": 3}})
        self.assertEqual(check_failures.parse(data, DIRECT, check="api"), {"failures": []})
        # A check the file has no part for failed nothing it says.
        self.assertEqual(check_failures.parse(data, DIRECT, check="lint"), {"failures": []})
        # A check's own report is one check's file: one holding several reads as unread.
        self.assertEqual(check_failures.parse(data, DIRECT), check_failures.unread(
            "failures.json holds several checks' parts, which only fullHealthReports reads"))
        bad = json.dumps({"version": "check-failures/1", "checks": {"web": {"failures": "none"}}}).encode()
        self.assertEqual(check_failures.parse(bad, DIRECT, check="web"), check_failures.unread(
            "failures.json is not check-failures/1: checks.web.failures is not a list"))
        self.assertIn("checks is not an object", check_failures.parse(
            json.dumps({"version": "check-failures/1", "checks": []}).encode(), DIRECT, check="web")["unread"])
        self.assertIn("checks.web is not an object", check_failures.parse(
            json.dumps({"version": "check-failures/1", "checks": {"web": []}}).encode(), DIRECT, check="web")["unread"])
        # Ids a failure pattern reads are listed once each, with no title.
        self.assertEqual(check_failures.from_pattern(["a", "a", "b"]), {"failures": [{"id": "a"}, {"id": "b"}]})

    def test_a_long_list_is_bounded_and_counted_on_top_of_what_the_file_counts(self) -> None:
        document = {"version": "check-failures/1", "more": 4,
                    "failures": [{"id": f"t.test_{n}", "cases": [str(c) for c in range(12)], "moreCases": 1}
                                 for n in range(12)]}
        found = check_failures.parse(json.dumps(document).encode(), DIRECT)
        self.assertEqual(len(found["failures"]), 10)
        self.assertEqual(found["more"], 6)
        self.assertEqual(found["failures"][0]["moreCases"], 3)

    def test_each_reading_of_the_shape_is_valid_against_the_schema_and_the_registry(self) -> None:
        schemas = json.loads(SCHEMAS.read_text(encoding="utf-8"))
        state = schemas["delivery-state/1"]
        result = schemas["merge-queue-result/1"]
        types = json.loads(REGISTRY.read_text(encoding="utf-8"))["types"]
        # One shape, written once in each document that holds it.
        self.assertEqual(state["$defs"]["found"], result["$defs"]["found"])
        self.assertEqual(types["found"], state["$defs"]["found"])
        readings = [parsed(name) for name in ("vitest.xml", "bun.xml", "pytest.xml", "jest.xml")]
        readings += [parsed("direct.json", DIRECT), check_failures.parse(b"", JUNIT)]
        for found in readings:
            with self.subTest(found=found):
                self.assertEqual(delivery_state.validate(found, {"$defs": state["$defs"], "$ref": "#/$defs/found"}), [])

    def test_the_schema_states_the_reader_s_own_bounds(self) -> None:
        found = json.loads(SCHEMAS.read_text(encoding="utf-8"))["delivery-state/1"]["$defs"]["found"]
        failure = found["properties"]["failures"]["items"]["properties"]
        limits = check_failures.LIMITS
        self.assertEqual(failure["id"]["maxLength"], limits["id"])
        self.assertEqual(failure["title"]["maxLength"], limits["title"])
        self.assertEqual(failure["where"]["properties"]["file"]["maxLength"], limits["file"])
        self.assertEqual(failure["message"]["maxLength"], limits["message"])
        self.assertEqual(failure["cases"]["items"]["maxLength"], limits["case"])
        self.assertEqual(failure["rerun"]["maxLength"], limits["rerun"])
        self.assertEqual(found["properties"]["unread"]["maxLength"], limits["unread"])
        self.assertIn(f"at most {check_failures.FAILURE_LIMIT}", found["properties"]["failures"]["description"])


class RefusalTests(unittest.TestCase):
    """A report the reader can't take gives unread and no failure, and never raises."""

    def assert_unread(self, data: bytes, report: dict, says: str) -> None:
        found = check_failures.parse(data, report)
        self.assertEqual(found["failures"], [])
        self.assertEqual(set(found), {"failures", "unread"})
        self.assertIn(says, found["unread"])
        self.assertLessEqual(len(found["unread"]), check_failures.LIMITS["unread"])

    def test_each_report_that_is_not_its_format_is_unread_by_its_own_reason(self) -> None:
        self.assert_unread(b"", JUNIT, "is empty")
        self.assert_unread(b"FAILED tests/test_x.py::test_y", JUNIT, "is not XML")
        self.assert_unread(b"<html><body/></html>", JUNIT, "is not JUnit XML")
        self.assert_unread(b'<?xml version="1.0"?><!DOCTYPE testsuite [<!ENTITY a "b">]><testsuite/>', JUNIT,
                           "declares a document type")
        self.assert_unread(b"\xff\xfe<\x00", JUNIT, "is not XML")
        self.assert_unread(b"", DIRECT, "is empty")
        self.assert_unread(b"{not json", DIRECT, "is not JSON")
        self.assert_unread(b'{"version": "check-failures/2", "failures": []}', DIRECT, "check-failures/2")
        self.assert_unread(b'{"failures": []}', DIRECT, "names no version")
        self.assert_unread(b'{"version": "check-failures/1", "failures": [{"id": ""}]}', DIRECT, "failures[0].id")
        self.assert_unread(b'{"version": "check-failures/1", "failures": [{"id": "a", "where": {"file": "f", "line": 0}}]}',
                           DIRECT, "failures[0].where.line")
        self.assert_unread(b'{"version": "check-failures/1", "failures": [], "totals": {"ran": -1}}', DIRECT, "totals.ran")

    def test_a_report_one_byte_over_the_bound_is_unread_and_one_at_it_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            checkout = Path(folder)
            head = b'<?xml version="1.0"?><testsuite name="s"><testcase classname="c" name="t"><failure/></testcase>'
            tail = b"</testsuite>"
            exact = head + b" " * (check_failures.REPORT_LIMIT - len(head) - len(tail)) + tail
            (checkout / "report.xml").write_bytes(exact)
            self.assertEqual(len(check_failures.read(checkout, ".", JUNIT)["failures"]), 1)
            (checkout / "report.xml").write_bytes(exact + b" ")
            found = check_failures.read(checkout, ".", JUNIT)
            self.assertEqual(found, {"failures": [], "unread": "report.xml is larger than 4 MiB"})


class OpeningTests(unittest.TestCase):
    """The report is input from the code being checked: it is opened without trusting it."""

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="check-failures-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.checkout = self.folder / "checkout"
        (self.checkout / "reports").mkdir(parents=True)
        self.outside = self.folder / "outside.xml"
        self.outside.write_bytes(junit_of('<testcase classname="c" name="leak"><failure/></testcase>'))

    def read(self, cwd: str = ".", path: str = "reports/report.xml") -> dict:
        return check_failures.read(self.checkout, cwd, {"path": path, "format": "junit"})

    def test_a_missing_report_says_so(self) -> None:
        self.assertEqual(self.read(), {"failures": [], "unread": "the check wrote no reports/report.xml"})

    def test_a_link_at_the_report_path_is_never_followed(self) -> None:
        (self.checkout / "reports/report.xml").symlink_to(self.outside)
        self.assertEqual(self.read(), {"failures": [], "unread": "reports/report.xml is a link, which is never followed"})
        big = self.checkout / "big.xml"
        big.write_bytes(b" " * (check_failures.REPORT_LIMIT + 10))
        (self.checkout / "reports/report.xml").unlink()
        (self.checkout / "reports/report.xml").symlink_to(big)
        self.assertIn("is a link", self.read()["unread"])

    def test_a_folder_on_the_way_that_leads_out_of_the_checkout_is_refused(self) -> None:
        (self.checkout / "away").symlink_to(self.folder)
        self.assertEqual(self.read(path="away/outside.xml"),
                         {"failures": [], "unread": "away/outside.xml leaves the checkout"})
        self.assertEqual(self.read(cwd="away", path="outside.xml"),
                         {"failures": [], "unread": "outside.xml leaves the checkout"})
        self.assertIn("leaves the checkout", self.read(path="../outside.xml")["unread"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs are a POSIX file type")
    def test_a_fifo_is_unread_at_once_and_never_waited_on(self) -> None:
        os.mkfifo(self.checkout / "reports/report.xml")
        outcome: list[dict] = []
        reader = threading.Thread(target=lambda: outcome.append(self.read()), daemon=True)
        reader.start()
        reader.join(5)
        self.assertFalse(reader.is_alive(), "the reader waited on a FIFO")
        self.assertEqual(outcome, [{"failures": [], "unread": "reports/report.xml is not a regular file"}])

    def test_a_folder_at_the_report_path_is_not_a_regular_file(self) -> None:
        (self.checkout / "reports/report.xml").mkdir()
        self.assertEqual(self.read()["unread"], "reports/report.xml is not a regular file")

    def test_a_report_in_the_check_s_own_folder_is_read_from_there(self) -> None:
        (self.checkout / "reports/report.xml").write_bytes(
            junit_of('<testcase classname="c" name="test_it"><failure/></testcase>'))
        self.assertEqual(self.read(cwd="reports", path="report.xml")["failures"][0]["id"], "c.test_it")

    def test_clearing_removes_the_file_or_link_and_nothing_outside_the_checkout(self) -> None:
        report = {"path": "reports/report.xml", "format": "junit"}
        target = self.checkout / "reports/report.xml"
        target.write_bytes(b"stale")
        check_failures.clear(self.checkout, ".", report)
        self.assertFalse(target.exists())
        target.symlink_to(self.outside)
        check_failures.clear(self.checkout, ".", report)
        self.assertFalse(target.is_symlink())
        self.assertTrue(self.outside.exists())
        (self.checkout / "away").symlink_to(self.folder)
        check_failures.clear(self.checkout, ".", {"path": "away/outside.xml", "format": "junit"})
        self.assertTrue(self.outside.exists())
        # Nothing there is nothing to clear.
        check_failures.clear(self.checkout, ".", report)


class DeclarationTests(unittest.TestCase):
    """A declared report's path stays in the checkout, names a known format, and belongs to one check."""

    def check(self, name: str, report: dict, cwd: str = ".") -> dict:
        return {"id": name, "argv": ["run"], "cwd": cwd, "reasons": [], "prerequisites": [], "report": report}

    def test_a_path_leaving_the_checkout_or_absolute_and_an_unknown_placeholder_are_refused_by_name(self) -> None:
        self.assertEqual(check_failures.declaration_errors([self.check("a", {"path": "../r.xml", "format": "junit"})]),
                         ["a: report path ../r.xml leaves the checkout"])
        self.assertEqual(check_failures.declaration_errors([self.check("a", {"path": "/tmp/r.xml", "format": "junit"})]),
                         ["a: report path /tmp/r.xml leaves the checkout"])
        self.assertEqual(check_failures.declaration_errors(
            [self.check("a", {"path": "r.xml", "format": "junit", "rerun": ["x", "{test}"]})]),
            ["a: report rerun uses {test}, which is not one of {id}, {file}, {name} and {classname}"])
        self.assertEqual(check_failures.declaration_errors(
            [self.check("a", {"path": "r.json", "format": "check-failures/1", "rerun": ["x", "{id}"]})]),
            ["a: report rerun is for a junit report; a check-failures/1 report gives each failure's own"])

    def test_two_checks_whose_reports_resolve_to_one_file_are_refused_naming_both(self) -> None:
        checks = [self.check("a", {"path": "out/r.xml", "format": "junit"}),
                  self.check("b", {"path": "r.xml", "format": "junit"}, cwd="out/")]
        self.assertEqual(check_failures.declaration_errors(checks),
                         ["a and b: their reports are one file, out/r.xml; give each check a report of its own"])

    def test_two_checks_in_one_folder_with_their_own_reports_are_valid(self) -> None:
        checks = [self.check("a", {"path": "a.xml", "format": "junit"}),
                  self.check("b", {"path": "b.xml", "format": "junit"}),
                  {"id": "c", "argv": ["run"], "cwd": ".", "reasons": [], "prerequisites": []}]
        self.assertEqual(check_failures.declaration_errors(checks), [])


if __name__ == "__main__":
    unittest.main()


class CompleteListTests(unittest.TestCase):
    """A run's failure ids, only when its list names every failure: what two runs' failures are compared from."""

    PATTERN = [{"id": "test_one", "message": ""}, {"id": "test_two", "message": "boom"}, {"id": "test_one", "message": ""}]

    def found(self, ids: list[str], **more: object) -> dict:
        return {"failures": [{"id": name} for name in ids], **more}

    def test_a_read_report_listing_every_failure_gives_its_ids_once_each_in_order(self) -> None:
        found = self.found(["b", "a", "b"], totals={"ran": 9, "failed": 3, "skipped": 0})
        self.assertEqual(check_failures.complete_ids([], found, False), ["b", "a"])
        self.assertEqual(check_failures.complete_ids([], self.found(["a"]), False), ["a"])

    def test_a_report_holding_more_or_counting_more_failed_than_it_lists_is_incomplete(self) -> None:
        self.assertIsNone(check_failures.complete_ids([], self.found(["a"] * 10, more=1), False))
        listed = [f"test_{n}" for n in range(10)]
        self.assertIsNone(check_failures.complete_ids([], self.found(listed, totals={"ran": 40, "failed": 11, "skipped": 0}),
                                                      False))

    def test_an_unread_report_or_one_listing_nothing_is_incomplete_whatever_the_pattern_found(self) -> None:
        self.assertIsNone(check_failures.complete_ids(self.PATTERN, {"failures": [], "unread": "no report"}, False))
        self.assertIsNone(check_failures.complete_ids(self.PATTERN, self.found([]), False))

    def test_with_no_report_the_pattern_s_ids_are_the_list_and_a_run_naming_none_has_none(self) -> None:
        self.assertEqual(check_failures.complete_ids(self.PATTERN, None, False), ["test_one", "test_two"])
        self.assertIsNone(check_failures.complete_ids([], None, False))

    def test_a_timed_out_run_is_never_complete(self) -> None:
        self.assertIsNone(check_failures.complete_ids(self.PATTERN, None, True))
        self.assertIsNone(check_failures.complete_ids([], self.found(["a"]), True))


class KnownFlakesTests(unittest.TestCase):
    """One judgement of whether a failed run's failures are all known flakes: named tests a test-scoped declaration
    matches, in a module the change touches neither by its file nor by a path its readers name. Anything else holds,
    saying why."""

    FLAKY = "tests.test_flaky.Case.test_a"
    OTHER = "tests.test_flaky.Case.test_b"
    TREE = {"tests/test_flaky.py", "tests/test_other.py"}
    CATALOGUE = ["tests.test_flaky", "tests.test_other"]
    READERS = [{"paths": ["src/reads/**"], "checks": ["tests.test_flaky"]},
               {"paths": ["src/other/**"], "checks": ["tests.test_other"]}]

    @staticmethod
    def declared(check: str, *tests: str, ref: str = "FLAKE-1") -> dict:
        return {"check": check, "ref": ref, **({"tests": list(tests)} if tests else {})}

    @staticmethod
    def failed(*ids: str, check: str | None = "suite", found: dict | None = None, timed_out: bool = False) -> dict:
        return {**({"check": check} if check else {}), "failures": [{"id": name} for name in ids], "found": found,
                "timedOut": timed_out}

    def judge(self, runs: list[dict], declarations: list[dict], changed: list[str] = ("src/app.txt",),
              tree: set[str] | None = None) -> dict:
        tree = self.TREE if tree is None else tree
        return check_failures.known_flakes(
            runs, declarations, list(changed), self.CATALOGUE, self.READERS, tree.__contains__,
            lambda path, patterns: any(path.startswith(pattern[:-2]) for pattern in patterns))

    def assertHeld(self, verdict: dict, why: str) -> None:
        self.assertFalse(verdict["proceed"], verdict)
        self.assertIn(why, " ".join(item["why"] for item in verdict["held"]))

    def test_every_failure_a_declared_test_the_change_doesnt_touch_proceeds_naming_each_reference(self) -> None:
        verdict = self.judge([self.failed(self.FLAKY, self.OTHER)], [
            self.declared("suite", r"tests\.test_flaky\.Case\.test_a"),
            self.declared("suite", r"tests\.test_flaky\.Case\.test_b", ref="FLAKE-2")])
        self.assertEqual(verdict, {"proceed": True, "held": [], "flakes": [
            {"id": self.FLAKY, "ref": "FLAKE-1"}, {"id": self.OTHER, "ref": "FLAKE-2"}]})

    def test_a_run_naming_no_check_takes_the_catalogue_id_that_prefixes_the_failure_as_its_check(self) -> None:
        verdict = self.judge([self.failed(self.FLAKY, check=None)], [self.declared("tests.test_flaky", r".*test_a")])
        self.assertEqual(verdict["flakes"], [{"id": self.FLAKY, "ref": "FLAKE-1"}])
        self.assertTrue(verdict["proceed"])

    def test_a_whole_check_declaration_excuses_nothing(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("suite")]),
                        "only a whole-check declaration names suite, which excuses no test")

    def test_a_declared_test_whose_module_the_change_touches_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("suite", r".*test_a")],
                                   changed=["tests/test_flaky.py"]),
                        "the change touches its module, tests/test_flaky.py")

    def test_a_declared_test_whose_readers_path_the_change_touches_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("suite", r".*test_a")],
                                   changed=["src/reads/input.txt"]),
                        "the change touches src/reads/input.txt, which it reads")
        # Another module's readers path is not this test's.
        self.assertTrue(self.judge([self.failed(self.FLAKY)], [self.declared("suite", r".*test_a")],
                                   changed=["src/other/input.txt"])["proceed"])

    def test_a_failure_no_declaration_matches_holds_beside_a_matched_one(self) -> None:
        verdict = self.judge([self.failed(self.FLAKY, self.OTHER)], [self.declared("suite", r".*test_a")])
        self.assertEqual(verdict["flakes"], [{"id": self.FLAKY, "ref": "FLAKE-1"}])
        self.assertEqual(verdict["held"], [{"check": "suite", "id": self.OTHER, "why": "no flake declaration names it"}])
        self.assertFalse(verdict["proceed"])

    def test_an_incomplete_list_holds(self) -> None:
        listed = [f"tests.test_flaky.Case.test_{n}" for n in range(10)]
        found = {"failures": [{"id": name} for name in listed], "totals": {"ran": 40, "failed": 11, "skipped": 0}}
        self.assertHeld(self.judge([self.failed(*listed, found=found)], [self.declared("suite", r"tests\..*")]),
                        "its report lists 10 of 11 failures")
        more = {"failures": [{"id": name} for name in listed], "more": 1}
        self.assertHeld(self.judge([self.failed(*listed, found=more)], [self.declared("suite", r"tests\..*")]),
                        "its report lists 10 of 11 failures")

    def test_an_unread_report_holds(self) -> None:
        found = {"failures": [], "unread": "reports/suite.xml is not XML"}
        self.assertHeld(self.judge([self.failed(self.FLAKY, found=found)], [self.declared("suite", r".*test_a")]),
                        "its report could not be read: reports/suite.xml is not XML")

    def test_a_timed_out_run_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY, timed_out=True)], [self.declared("suite", r".*test_a")]),
                        "the run timed out")

    def test_a_failure_whose_module_file_isnt_in_the_tree_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("suite", r".*test_a")], tree=set()),
                        "its module isn't in the tree, so what it reads is unknown")

    def test_a_declaration_on_another_check_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("lint", r".*test_a")]),
                        "it is declared a flake of lint, not of suite")

    def test_a_pattern_matching_only_a_prefix_of_the_id_holds(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY + "_more")], [self.declared("suite", r".*test_a")]),
                        "no flake declaration names it")

    def test_a_run_naming_no_check_holds_a_declaration_on_another_catalogue_check(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY, check=None)], [self.declared("tests.test_other", r".*test_a")]),
                        "it is declared a flake of tests.test_other, not of tests.test_flaky")

    def test_a_complete_report_listing_no_failure_from_a_failed_run_holds(self) -> None:
        found = {"failures": [], "totals": {"ran": 5, "failed": 0, "skipped": 0}}
        self.assertHeld(self.judge([self.failed(found=found)], [self.declared("suite", r".*")]),
                        "the run failed naming no test")
        self.assertHeld(self.judge([self.failed()], [self.declared("suite", r".*")]), "the run failed naming no test")
        self.assertHeld(self.judge([], [self.declared("suite", r".*")]), "the run failed naming no test")

    def test_a_failure_no_catalogue_check_owns_holds_in_a_run_naming_no_check(self) -> None:
        verdict = self.judge([self.failed("tools.test_tool.Case.test_a", check=None)],
                             [self.declared("tests.test_flaky", r"tools\.test_tool\.Case\.test_a")],
                             tree={"tools/test_tool.py"})
        self.assertHeld(verdict, "no catalogue check owns it")

    def test_a_pattern_that_does_not_compile_matches_nothing(self) -> None:
        self.assertHeld(self.judge([self.failed(self.FLAKY)], [self.declared("suite", "(")]),
                        "no flake declaration names it")

    def test_every_run_must_proceed(self) -> None:
        verdict = self.judge([self.failed(self.FLAKY), self.failed(self.FLAKY, check="lint")],
                             [self.declared("suite", r".*test_a")])
        self.assertFalse(verdict["proceed"])
        self.assertEqual(verdict["held"], [{"check": "lint", "id": self.FLAKY,
                                            "why": "it is declared a flake of suite, not of lint"}])

    def test_the_module_is_the_longest_dotted_prefix_that_is_a_file(self) -> None:
        tree = {"tests.py", "tests/test_flaky.py"}
        self.assertEqual(check_failures.module_file(self.FLAKY, tree.__contains__), "tests/test_flaky.py")
        self.assertEqual(check_failures.module_file("tests.test_flaky", tree.__contains__), "tests/test_flaky.py")
        self.assertIsNone(check_failures.module_file("other.test", tree.__contains__))

    def test_the_owning_catalogue_check_is_the_longest_dotted_prefix(self) -> None:
        catalogue = ["tests", "tests.test_flaky", "tests.test_flaky_more"]
        readers = [{"paths": ["src/top/**"], "checks": ["tests"]}, {"paths": ["src/reads/**"], "checks": ["tests.test_flaky"]},
                   {"paths": ["src/more/**"], "checks": ["tests.test_flaky_more"]}]
        failure = "tests.test_flaky_more.Case.test_a"

        def judge(changed: str) -> dict:
            return check_failures.known_flakes(
                [self.failed(failure)], [self.declared("suite", r".*test_a")], [changed], catalogue, readers,
                {"tests/test_flaky_more.py"}.__contains__,
                lambda path, patterns: any(path.startswith(pattern[:-2]) for pattern in patterns))
        # Its readers are the longest owner's, never a shorter prefix's or one sharing only characters.
        self.assertFalse(judge("src/more/input.txt")["proceed"])
        self.assertTrue(judge("src/top/input.txt")["proceed"])
        self.assertTrue(judge("src/reads/input.txt")["proceed"])

    def test_validation_words_name_each_flake_and_its_ticket(self) -> None:
        self.assertEqual(check_failures.flake_words([{"id": "a", "ref": "FLAKE-1"}, {"id": "b", "ref": "FLAKE-2"}]),
                         "only known flakes failed: a (FLAKE-1) and b (FLAKE-2); name each and its ticket in the "
                         "PR's Validation")
