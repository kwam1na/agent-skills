#!/usr/bin/env python3
"""Say what a failed check found, in one shape any repository's runner can fill.

Run with ``python3 -B``. A check may declare a report, ``report: {path, format,
rerun?}``. After a failed or timed-out run the merge queue reads it here into
``found``:

- ``failures``: at most ``FAILURE_LIMIT`` failures, each with an ``id`` (opaque:
  what reruns it), and, when the report gives them, a ``title``, ``where``
  (``file``, and ``line`` when known), a one-line ``message``, the sub-cases that
  failed as ``cases`` with ``moreCases`` counting the rest past
  ``CASE_LIMIT``, and ``rerun``, one command line;
- ``more``: how many failures past the list;
- ``totals``: ``ran``, ``failed`` and ``skipped``;
- ``unread``: one sentence saying why a declared report gave nothing.

``format`` is ``junit`` or ``check-failures/1``, the shape written directly as
JSON. A JUnit ``rerun`` is an argv template filled per failure from ``{id}``,
``{file}``, ``{name}`` and ``{classname}``.

A report is input from the code being checked. ``read`` opens it without
trusting it and is the only function here that touches a file besides
``clear``; everything else is pure: bytes and a declaration in, a ``found``
out. Nothing here raises on a report's content, and every bound is held here.
A title is made once, here, never by a page.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import errno
import json
import os
import re
import shlex
import stat
import unicodedata
from pathlib import Path, PurePosixPath
from xml.parsers import expat

FORMATS = ("junit", "check-failures/1")
DIRECT = "check-failures/1"
# The most of a report the reader reads: one byte more, and it is unread.
# The element of a check's namedTests template that becomes the failing test ids.
NAMED_IDS = "{ids}"
REPORT_LIMIT = 4 * 1024 * 1024
FAILURE_LIMIT = 10
CASE_LIMIT = 10
# Each string's most characters, as the schema states them.
LIMITS = {"id": 2048, "title": 200, "file": 4096, "message": 500, "case": 500, "rerun": 2048, "unread": 300}
PLACEHOLDERS = ("id", "file", "name", "classname")
PLACEHOLDER = re.compile(r"\{([A-Za-z]+)\}")
# A test name's trailing parameters, pytest's "test_x[1-2]": its base, and the sub-case.
PARAMETERS = re.compile(r"^(.*[^\s\[])\[(.+)\]$")


class Unread(Exception):
    """Why a report gave nothing, as one sentence."""


# ---------------------------------------------------------------------------
# Words


def line(text: object, limit: int) -> str:
    """``text`` as one line: whitespace runs as one space, control characters gone, cut to ``limit``."""
    if not isinstance(text, str):
        return ""
    kept = "".join(character for character in text
                   if character.isspace() or unicodedata.category(character)[0] != "C")
    return cut(" ".join(kept.split()), limit)


def first_line(text: object, limit: int) -> str:
    """The first line of ``text`` that holds something, as ``line`` gives it."""
    for part in (text if isinstance(text, str) else "").splitlines():
        said = line(part, limit)
        if said:
            return said
    return ""


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def title_of(identifier: str) -> str:
    """A title for a failure that gives only an identifier: its last part, split into words.

    ``tests.test_sum.SumTests.test_handles_negative_numbers`` reads "Handles
    negative numbers". Text that already holds a space is words already.
    """
    if " " in identifier:
        return cut(identifier, LIMITS["title"])
    suffix = ""
    parameters = PARAMETERS.match(identifier)
    if parameters:
        identifier, suffix = parameters[1], f" [{parameters[2]}]"
    last = next((part for part in reversed(re.split(r"[.:/\\#]+", identifier)) if part), "")
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", last.replace("_", " ").replace("-", " "))
    words = spaced.split()
    if len(words) > 1 and words[0].lower() == "test":
        words = words[1:]
    if not words:
        return ""
    words = [words[0][:1].upper() + words[0][1:], *(word if word.isupper() else word.lower() for word in words[1:])]
    return cut(" ".join(words) + suffix, LIMITS["title"])


def unread(why: str) -> dict:
    return {"failures": [], "unread": cut(why, LIMITS["unread"])}


# ---------------------------------------------------------------------------
# Declarations


def report_file(check: dict) -> str | None:
    """Where a check's report sits in the checkout, as a normalised relative path, or None when it leaves it."""
    report = check["report"]
    if Path(report["path"]).is_absolute() or PurePosixPath(report["path"]).is_absolute():
        return None
    joined = os.path.normpath(os.path.join(check["cwd"], report["path"])).replace(os.sep, "/")
    if joined == ".." or joined.startswith("../") or joined.startswith("/") or os.path.isabs(joined):
        return None
    return joined


def declaration_errors(checks: list[dict]) -> list[str]:
    """Problems with the reports a list of checks declares: a path leaving the checkout, a rerun template that
    doesn't fit, a namedTests template without a report or its one {ids}, and two checks whose reports are one
    file, each named."""
    problems = []
    for check in checks:
        named = check.get("namedTests")
        if named is not None:
            if check.get("report") is None:
                problems.append(f"{check['id']}: namedTests needs a report, which shows the named tests ran; declare one "
                                "or drop namedTests")
            if named.count(NAMED_IDS) != 1:
                problems.append(f"{check['id']}: namedTests must hold {NAMED_IDS} once, as an element of its own, where "
                                "the failing test ids go")
        report = check.get("report")
        if report is None:
            continue
        if report_file(check) is None:
            problems.append(f"{check['id']}: report path {report['path']} leaves the checkout")
        rerun = report.get("rerun")
        if rerun is None:
            continue
        if report["format"] != "junit":
            problems.append(f"{check['id']}: report rerun is for a junit report; a {report['format']} report gives "
                            "each failure's own")
        elif not rerun:
            problems.append(f"{check['id']}: report rerun must not be empty")
        for name in sorted({name for element in rerun for name in PLACEHOLDER.findall(element)} - set(PLACEHOLDERS)):
            problems.append(f"{check['id']}: report rerun uses {{{name}}}, which is not one of {{id}}, {{file}}, "
                            "{name} and {classname}")
    return problems + report_clashes(checks)


def full_health_errors(reports: list[dict]) -> list[str]:
    """Problems with fullHealth's declared reports, as a check's report is checked, each named by its check: a path
    leaving the checkout, a rerun that doesn't fit, a check named twice, and a file several checks share in any format
    but check-failures/1, the one that can hold several checks."""
    as_checks = [{"id": report["check"], "cwd": ".",
                  "report": {key: value for key, value in report.items() if key != "check"}} for report in reports]
    clashes = report_clashes(as_checks)
    problems = [problem for problem in declaration_errors(as_checks) if problem not in clashes]
    seen: set[str] = set()
    twice: list[str] = []
    for report in reports:
        if report["check"] in seen and report["check"] not in twice:
            twice.append(report["check"])
        seen.add(report["check"])
    problems += [f"{check} is named twice; give each check one report" for check in twice]
    sharing: dict[str, list[dict]] = {}
    for report in reports:
        sharing.setdefault(report_file({"cwd": ".", "report": report}) or report["path"], []).append(report)
    for where, owners in sharing.items():
        ids = list(dict.fromkeys(owner["check"] for owner in owners))
        if len(ids) > 1 and any(owner["format"] != DIRECT for owner in owners):
            problems.append(f"{', '.join(ids[:-1])} and {ids[-1]}: their reports are one file, {where}; only a "
                            f"{DIRECT} file may hold several checks")
    return problems


def report_clashes(checks: list[dict]) -> list[str]:
    """Each set of checks whose reports resolve to one file, named: a report belongs to one check."""
    owners: dict[str, list[str]] = {}
    for check in checks:
        where = report_file(check) if check.get("report") is not None else None
        if where is not None and check["id"] not in owners.setdefault(where, []):
            owners[where].append(check["id"])
    return [f"{', '.join(ids[:-1])} and {ids[-1]}: their reports are one file, {where}; give each check a report of "
            "its own" for where, ids in owners.items() if len(ids) > 1]


# ---------------------------------------------------------------------------
# Opening


def _located(checkout: Path, cwd: str, report: dict) -> tuple[str, str]:
    """The report's file as a path whose folders are real and inside the checkout, and the name it is said by.

    Raises Unread when it, or a folder on the way, leaves the checkout.
    """
    said = report["path"]
    root = os.path.realpath(checkout)
    if os.path.isabs(said) or os.path.isabs(cwd):
        raise Unread(f"{said} leaves the checkout")
    target = os.path.normpath(os.path.join(root, cwd, said))
    folder = os.path.realpath(os.path.dirname(target))
    if os.path.commonpath([root, folder]) != root or os.path.commonpath([root, target]) != root:
        raise Unread(f"{said} leaves the checkout")
    return os.path.join(folder, os.path.basename(target)), said


def _open_bounded(path: str, said: str) -> bytes:
    """At most ``REPORT_LIMIT`` bytes of a regular file, never following a final link nor waiting on the file."""
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        raise Unread(f"the check wrote no {said}") from None
    except OSError as error:
        raise Unread(f"{said} could not be opened: {error.strerror or error}") from None
    if stat.S_ISLNK(status.st_mode):
        raise Unread(f"{said} is a link, which is never followed")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        raise Unread(f"the check wrote no {said}") from None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise Unread(f"{said} is a link, which is never followed") from None
        if error.errno in (errno.ENXIO, errno.EISDIR):
            raise Unread(f"{said} is not a regular file") from None
        raise Unread(f"{said} could not be opened: {error.strerror or error}") from None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise Unread(f"{said} is not a regular file")
        chunks, total = [], 0
        while total <= REPORT_LIMIT:
            chunk = os.read(descriptor, min(1 << 20, REPORT_LIMIT + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError as error:
        raise Unread(f"{said} could not be read: {error.strerror or error}") from None
    finally:
        os.close(descriptor)
    if total > REPORT_LIMIT:
        raise Unread(f"{said} is larger than {REPORT_LIMIT // (1024 * 1024)} MiB")
    return b"".join(chunks)


def read(checkout: Path, cwd: str, report: dict, check: str | None = None) -> dict:
    """The ``found`` of a check's declared report, read from ``checkout`` without trusting it; with ``check``, that
    check's part of a check-failures/1 file holding several (see ``read_shared``)."""
    try:
        path, said = _located(checkout, cwd, report)
        data = _open_bounded(path, said)
    except Unread as why:
        return unread(str(why))
    return parse(data, report, check)


def read_shared(checkout: Path, reports: list[dict]) -> list[tuple[dict, dict]]:
    """Each of fullHealth's declared reports, ``{check, path, format, rerun?}``, with its check's ``found``: a file
    several of them name is read once, and each takes its own check's part."""
    files: dict[str, tuple[bytes | None, str]] = {}
    found = []
    for report in reports:
        if report["path"] not in files:
            try:
                path, said = _located(checkout, ".", report)
                files[report["path"]] = (_open_bounded(path, said), "")
            except Unread as why:
                files[report["path"]] = (None, str(why))
        data, why = files[report["path"]]
        found.append((report, unread(why) if data is None else parse(data, report, report["check"])))
    return found


def from_pattern(ids: list[str]) -> dict:
    """The ``found`` of a run no report described: the ids a failure pattern read in its output, each once, with no
    title, since only a report gives one."""
    failures = [{"id": cut(identifier, LIMITS["id"])} for identifier in dict.fromkeys(ids) if identifier]
    return _bounded(failures, 0, None)


def complete_ids(failures: list[dict], found: dict | None, timed_out: bool) -> list[str] | None:
    """A failed run's failure ids, each once in order, when its list names every failure, or None.

    A read report is complete when it lists a failure, holds none in ``more`` and, when it gives a failed total, lists
    that many. With no report, ``failures`` are the failure pattern's, complete when they name at least one. An unread
    report and a timed-out run are never complete: two runs' failures are compared only from complete lists.
    """
    if timed_out:
        return None
    if found is not None:
        listed = found.get("failures") or []
        if "unread" in found or not listed or found.get("more"):
            return None
        if found.get("totals", {}).get("failed", len(listed)) != len(listed):
            return None
        return list(dict.fromkeys(failure["id"] for failure in listed))
    ids = list(dict.fromkeys(failure["id"] for failure in failures))
    return ids or None


def module_file(identifier: str, exists) -> str | None:
    """The file of a test's module: the longest dotted prefix of its id that ``exists`` says is a ``.py`` file in the
    tree the run checked, or None."""
    parts = identifier.split(".")
    for end in range(len(parts), 0, -1):
        path = "/".join(parts[:end]) + ".py"
        if exists(path):
            return path
    return None


def _incomplete(run: dict) -> str:
    """Why a failed run's list doesn't name every failure, as complete_ids reads it."""
    found = run.get("found")
    if run.get("timedOut"):
        return "the run timed out, so its failures aren't all named"
    if found is not None and "unread" in found:
        return f"its report could not be read: {found['unread']}"
    listed = (found or {}).get("failures") or run.get("failures") or []
    if not listed:
        return "the run failed naming no test"
    total = (found.get("totals") or {}).get("failed", len(listed) + (found.get("more") or 0))
    return f"its report lists {len(listed)} of {total} failures"


def _flake(identifier: str, check: str | None, declarations: list[dict], changed: list[str], catalogue: list[str],
           readers: list[dict], exists, matches) -> tuple[str | None, str | None]:
    """(the reference of the declaration that makes one failure a known flake, None) or (None, why it holds)."""
    owner = max((name for name in catalogue if identifier.startswith(name + ".")), key=len, default=None)
    check = check or owner
    if check is None:
        return None, "no catalogue check owns it"

    def names(declaration: dict) -> bool:
        for pattern in declaration.get("tests") or []:
            try:
                if re.fullmatch(pattern, identifier):
                    return True
            except re.error:
                continue
        return False
    matched = [declaration for declaration in declarations if names(declaration)]
    mine = [declaration for declaration in matched if declaration["check"] == check]
    if not mine:
        if matched:
            return None, f"it is declared a flake of {matched[0]['check']}, not of {check}"
        if any(declaration["check"] == check and not declaration.get("tests") for declaration in declarations):
            return None, f"only a whole-check declaration names {check}, which excuses no test"
        return None, "no flake declaration names it"
    module = module_file(identifier, exists)
    if module is None:
        return None, "its module isn't in the tree, so what it reads is unknown"
    if module in changed:
        return None, f"the change touches its module, {module}"
    patterns = [pattern for entry in readers if owner in entry["checks"] for pattern in entry["paths"]] if owner else []
    read = [path for path in changed if patterns and matches(path, patterns)]
    if read:
        return None, f"the change touches {read[0]}, which it reads"
    return mine[0]["ref"], None


def known_flakes(runs: list[dict], declarations: list[dict], changed: list[str], catalogue: list[str],
                 readers: list[dict], exists, matches) -> dict:
    """Whether a failed run's failures are all known flakes: ``{proceed, flakes: [{id, ref}], held: [{check?, id?,
    why}]}``. Pure: what it reads of a tree or a pattern it asks of the caller.

    Each of ``runs`` is one check's failures, ``{check?, failures, found, timedOut}``; a run naming no check is the
    catalogue id that is a dotted prefix of the failure's. A failure is a known flake when a declaration with
    ``tests`` on its check fully matches its id, and ``changed`` holds neither its module's file, which ``exists``
    finds in the tree the run checked, nor a path ``matches`` finds among the patterns ``readers`` map to the
    catalogue check owning it. A declaration without ``tests`` excuses nothing. It proceeds only when every list is
    complete (complete_ids), every failure is a known flake, and at least one failed.
    """
    flakes: list[dict] = []
    held: list[dict] = []
    if not runs:
        held.append({"why": "the run failed naming no test"})
    for run in runs:
        named = {"check": run["check"]} if run.get("check") else {}
        ids = complete_ids(run.get("failures") or [], run.get("found"), bool(run.get("timedOut")))
        if ids is None:
            held.append({**named, "why": _incomplete(run)})
            continue
        for identifier in ids:
            ref, why = _flake(identifier, run.get("check"), declarations, changed, catalogue, readers, exists, matches)
            if ref is not None:
                flakes.append({"id": identifier, "ref": ref})
            else:
                held.append({**named, "id": identifier, "why": why})
    return {"proceed": not held and bool(flakes), "flakes": flakes, "held": held}


def flake_words(flakes: list[dict]) -> str:
    """A run that proceeds on known flakes, as the lead cites it: each flake and its reference."""
    named = [f"{flake['id']} ({flake['ref']})" for flake in flakes]
    listed = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
    return f"only known flakes failed: {listed}; name each and its ticket in the PR's Validation"


def clear(checkout: Path, cwd: str, report: dict) -> None:
    """Remove the file or link at a check's report path, so no run reads a file another run left.

    Nothing outside the checkout, and no folder, is ever removed.
    """
    try:
        path, _ = _located(checkout, cwd, report)
        if stat.S_ISDIR(os.lstat(path).st_mode):
            return
        os.unlink(path)
    except (Unread, OSError):
        return


# ---------------------------------------------------------------------------
# Reading


def parse(data: bytes, report: dict, check: str | None = None) -> dict:
    """A report's bytes, in its declared format, as ``found``; ``unread`` when they aren't that format.

    A check-failures/1 file may hold several checks' parts, ``checks: {<id>: {failures, more?, totals?}}``, which only
    fullHealth's reports read, each for its ``check``; a check the file has no part for failed nothing it says."""
    said = report["path"]
    if not data:
        return unread(f"{said} is empty")
    if len(data) > REPORT_LIMIT:
        return unread(f"{said} is larger than {REPORT_LIMIT // (1024 * 1024)} MiB")
    try:
        if report["format"] == DIRECT:
            return _direct(data, said, check)
        if report["format"] == "junit":
            return _junit(data, said, report.get("rerun"))
    except Unread as why:
        return unread(str(why))
    except (RecursionError, MemoryError, ValueError, TypeError):
        return unread(f"{said} could not be read as {report['format']}")
    return unread(f"{said} is in {report['format']}, which this reader doesn't know")


def _bounded(failures: list[dict], more: int, totals: dict | None) -> dict:
    found: dict = {"failures": failures[:FAILURE_LIMIT]}
    more += max(0, len(failures) - FAILURE_LIMIT)
    if more:
        found["more"] = more
    if totals is not None:
        found["totals"] = totals
    return found


def _failure(identifier: str, title: str, file: str, number: object, message: str, cases: list[str],
             more_cases: int, rerun: str) -> dict:
    failure: dict = {"id": cut(identifier, LIMITS["id"])}
    title = line(title, LIMITS["title"]) or title_of(failure["id"])
    if title:
        failure["title"] = title
    file = line(file, LIMITS["file"])
    if file:
        failure["where"] = {"file": file}
        if isinstance(number, int) and not isinstance(number, bool) and number >= 1:
            failure["where"]["line"] = number
    message = first_line(message, LIMITS["message"])
    if message:
        failure["message"] = message
    shown = [said for said in (line(case, LIMITS["case"]) for case in cases) if said]
    more_cases += max(0, len(shown) - CASE_LIMIT)
    if shown:
        failure["cases"] = shown[:CASE_LIMIT]
    if more_cases:
        failure["moreCases"] = more_cases
    rerun = first_line(rerun, LIMITS["rerun"])
    if rerun:
        failure["rerun"] = rerun
    return failure


def _direct(data: bytes, said: str, check: str | None = None) -> dict:
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise Unread(f"{said} is not JSON: {error}") from None
    if not isinstance(document, dict):
        raise Unread(f"{said} is not check-failures/1: it is not an object")
    version = document.get("version")
    if version is None:
        raise Unread(f"{said} names no version, so it is not check-failures/1")
    if version != DIRECT:
        raise Unread(f"{said} is {line(str(version), 60)}, which this reader doesn't know")

    def wrong(where: str, what: str) -> Unread:
        return Unread(f"{said} is not check-failures/1: {where} is not {what}")

    def count(value: object, where: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise wrong(where, "a whole number of at least 0")
        return value

    def text(value: object, where: str, empty: bool = True) -> str:
        if not isinstance(value, str) or (not empty and not value.strip()):
            raise wrong(where, "text" if empty else "a non-empty string")
        return value

    prefix = ""
    if "checks" in document:
        if check is None:
            raise Unread(f"{said} holds several checks' parts, which only fullHealthReports reads")
        if not isinstance(document["checks"], dict):
            raise wrong("checks", "an object")
        part = document["checks"].get(check)
        if part is None:
            return {"failures": []}
        prefix = f"checks.{line(check, 200)}."
        if not isinstance(part, dict):
            raise wrong(prefix[:-1], "an object")
        document = part
    entries = document.get("failures")
    if not isinstance(entries, list):
        raise wrong(f"{prefix}failures", "a list")
    failures = []
    for index, entry in enumerate(entries):
        at = f"{prefix}failures[{index}]"
        if not isinstance(entry, dict):
            raise wrong(at, "an object")
        identifier = line(text(entry.get("id"), f"{at}.id", empty=False), LIMITS["id"] + 1)
        if not identifier:
            raise wrong(f"{at}.id", "a non-empty string")
        where = entry.get("where")
        file, number = "", None
        if where is not None:
            if not isinstance(where, dict):
                raise wrong(f"{at}.where", "an object")
            file = text(where.get("file"), f"{at}.where.file", empty=False)
            number = where.get("line")
            if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
                raise wrong(f"{at}.where.line", "a whole number of at least 1")
        cases = entry.get("cases", [])
        if not isinstance(cases, list):
            raise wrong(f"{at}.cases", "a list")
        failures.append(_failure(
            identifier, text(entry.get("title", ""), f"{at}.title"), file, number,
            text(entry.get("message", ""), f"{at}.message"),
            [text(case, f"{at}.cases[{number_}]") for number_, case in enumerate(cases)],
            count(entry.get("moreCases", 0), f"{at}.moreCases"), text(entry.get("rerun", ""), f"{at}.rerun")))
    totals = document.get("totals")
    if totals is not None:
        if not isinstance(totals, dict):
            raise wrong(f"{prefix}totals", "an object")
        totals = {name: count(totals[name], f"{prefix}totals.{name}") for name in ("ran", "failed", "skipped")
                  if name in totals}
    return _bounded(failures, count(document.get("more", 0), f"{prefix}more"), totals)


class _Element:
    __slots__ = ("tag", "attributes", "children", "text", "parent")

    def __init__(self, tag: str, attributes: dict, parent: "_Element | None") -> None:
        self.tag, self.attributes, self.children, self.text, self.parent = tag, attributes, [], [], parent

    def iter(self, tag: str):
        for child in self.children:
            if child.tag == tag:
                yield child
            yield from child.iter(tag)


def _tree(data: bytes, said: str) -> _Element:
    """The report's elements, through expat, refusing a document type declaration and so every entity."""
    parser = expat.ParserCreate()
    stack: list[_Element] = []
    roots: list[_Element] = []

    def start(tag: str, attributes: dict) -> None:
        element = _Element(tag, attributes, stack[-1] if stack else None)
        (stack[-1].children if stack else roots).append(element)
        stack.append(element)

    def end(_tag: str) -> None:
        stack.pop()

    def characters(text: str) -> None:
        if stack and stack[-1].tag in ("failure", "error"):
            stack[-1].text.append(text)

    def declared(*_ignored: object) -> None:
        raise Unread(f"{said} declares a document type, which is never read")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = declared
    parser.EntityDeclHandler = declared
    try:
        parser.Parse(data, True)
    except expat.ExpatError as error:
        raise Unread(f"{said} is not XML: {expat.ErrorString(error.code)}") from None
    return roots[0]


def _junit(data: bytes, said: str, rerun: list[str] | None) -> dict:
    root = _tree(data, said)
    if root.tag not in ("testsuites", "testsuite"):
        raise Unread(f"{said} is not JUnit XML: its root is <{line(root.tag, 60)}>")
    cases = list(root.iter("testcase"))
    # A test and its parameters are one test: grouped by class and base name, in the order they first appear.
    groups: dict[tuple[str, str], list[tuple[_Element, str | None]]] = {}
    for case in cases:
        name = line(case.attributes.get("name", ""), LIMITS["id"] + 1)
        classname = line(case.attributes.get("classname", ""), LIMITS["id"] + 1)
        parameters = PARAMETERS.match(name)
        base, label = (parameters[1], parameters[2]) if parameters else (name, None)
        groups.setdefault((classname, base), []).append((case, label))
    failures, failed, skipped = [], 0, 0
    for (classname, base), members in groups.items():
        broken = [(case, label) for case, label in members
                  if any(child.tag in ("failure", "error") for child in case.children)]
        if not broken:
            if all(any(child.tag == "skipped" for child in case.children) for case, _ in members):
                skipped += 1
            continue
        failed += 1
        case = broken[0][0]
        identifier = (f"{classname}.{base}" if classname and base and classname != base
                      and not base.startswith(classname) else base or classname or "unnamed test")
        file = case.attributes.get("file") or next(
            (suite.attributes["file"] for suite in _ancestors(case) if suite.attributes.get("file")), "")
        if not file and "/" in classname and " " not in classname:
            file = classname
        number = case.attributes.get("line", "")
        number = int(number) if number.isdigit() else None
        problem = next(child for child in case.children if child.tag in ("failure", "error"))
        message = first_line(problem.attributes.get("message", ""), LIMITS["message"]) or "".join(problem.text)
        labels = [label for _, label in broken if label is not None]
        values = {"id": identifier, "file": line(file, LIMITS["file"]), "name": base, "classname": classname}
        command = ""
        if rerun:
            names = {name for element in rerun for name in PLACEHOLDER.findall(element)}
            if all(values.get(name) for name in names):
                command = shlex.join(PLACEHOLDER.sub(lambda match: values[match[1]], element) for element in rerun)
        title = base if " " in base else ""
        failures.append(_failure(identifier, title, file, number, message, labels, 0, command))
    return _bounded(failures, 0, {"ran": len(groups), "failed": failed, "skipped": skipped})


def _ancestors(element: _Element):
    parent = element.parent
    while parent is not None:
        yield parent
        parent = parent.parent


def main(argv: list[str] | None = None) -> int:
    """``check_failures.py FORMAT PATH``: print the ``found`` a report reads into, as JSON."""
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 2 or arguments[0] not in FORMATS:
        print(f"usage: check_failures.py {{{','.join(FORMATS)}}} PATH", file=sys.stderr)
        return 2
    path = Path(arguments[1]).resolve()
    found = read(path.parent, ".", {"path": path.name, "format": arguments[0]})
    print(json.dumps(found, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
