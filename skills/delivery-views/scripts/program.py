#!/usr/bin/env python3
"""A program: one plan delivered as several epics, each its own delivery, and the hub's document, `delivery-program/1`.

A program is a plan whose `## Epics` table names each epic. Its columns are `#`, `Epic`, `Scope`, `Depends on` and,
optionally, `Cut from`. `Epic` holds `[KEY](plan-file.md): Title` once the epic has a key, or the title alone while it
has none; `Depends on` holds row numbers, or `none`; `Cut from` names the branch the epic's integration branch was cut
from, and empty, or a missing column, means the default branch.

A delivery is a member when the table names its key and its plan file sits in the program plan's folder. A delivery
two program plans name belongs to neither, and a build of either is refused, naming both.

Standard library only, and pure: what the repository holds (records, archives, previews, review records) reaches it
through the caller's `find` and `read`, so the model is tested without a repository. ``python3 -B program.py check
<path>`` validates a `delivery-program/1` file.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path


SCHEMA_VERSION = "delivery-program/1"
PROGRAM_LIMIT_BYTES = 1024 * 1024
MAX_LINES = 100
MAX_TEXT = 2000
MAX_TITLE = 600
MAX_WARNINGS = 100
KEY = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")
# `[KEY](plan-file.md): Title`; the colon and the title are optional.
LINKED = re.compile(r"^\[(?P<key>[A-Z][A-Z0-9]*-[0-9]+)\]\((?P<link>[^()\s]+)\)\s*(?::\s*(?P<title>.*))?$")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z$")
# Where a member's delivery is found, first match wins, then what is left when none is.
SOURCES = ("record", "archive", "preview", "plan", "none")
# The states this story decides: a member with a record or an archive takes its state from what that holds.
PLAN_STATES = ("Proposed", "Planning", "Ready")
ALIGNED = "unanimous-alignment"
COLUMNS = {"#": "row", "epic": "epic", "scope": "scope", "depends on": "dependsOn", "cut from": "cutFrom"}
REQUIRED_COLUMNS = ("row", "epic", "scope", "dependsOn")


class ProgramError(ValueError):
    """A program plan that can't be read as one, or a document the contract refuses. Never echoes a file's value
    beyond the row and column it names."""


# -- the program plan ----------------------------------------------------------------------------------------------

def front_matter(text: str) -> dict[str, str]:
    block = re.match(r"---\n(.*?)\n---(?:\n|$)", text, re.S)
    if not block:
        return {}
    pairs = (line.partition(":") for line in block.group(1).splitlines())
    return {key.strip(): value.strip().strip("'\"") for key, colon, value in pairs if colon}


def epics_section(text: str) -> str | None:
    """The body of the plan's `## Epics` section, up to the next heading of level 2 or above; None without one."""
    found = re.search(r"^## Epics[ \t]*$", text, re.M)
    if found is None:
        return None
    rest = text[found.end():]
    end = re.search(r"^#{1,2} ", rest, re.M)
    return rest[:end.start()] if end else rest


def table_cells(line: str) -> list[str]:
    """A Markdown table row's cells, splitting on pipes that aren't escaped or inside a code span."""
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    cells, cell, code = [], "", False
    i = 0
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body) and body[i + 1] == "|":
            cell += "|"
            i += 2
            continue
        if char == "`":
            code = not code
        if char == "|" and not code:
            cells.append(cell.strip())
            cell = ""
        else:
            cell += char
        i += 1
    cells.append(cell.strip())
    return cells


def is_program(text: str) -> bool:
    """Whether the plan is a program plan: it has an `## Epics` section holding a table with the program's columns."""
    try:
        return bool(epics_rows(text))
    except ProgramError:
        return False


def epics_rows(text: str) -> list[dict]:
    """The Epics table's rows, in table order, as {row, epic, scope, dependsOn, cutFrom} cell text. Refuses a table
    without the required columns, a row number that isn't a positive whole number, and a repeated row number. No
    `## Epics` section, or no table in it, gives no rows."""
    section = epics_section(text)
    if section is None:
        return []
    lines = section.splitlines()
    start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("|")), None)
    if start is None:
        return []
    header = [cell.lower() for cell in table_cells(lines[start])]
    names = [COLUMNS.get(cell) for cell in header]
    missing = [name for name in REQUIRED_COLUMNS if name not in names]
    if missing:
        said = ", ".join({"row": "#", "epic": "Epic", "scope": "Scope", "dependsOn": "Depends on"}[m] for m in missing)
        raise ProgramError(f"the Epics table has no {said} column")
    rows, seen = [], set()
    for line in lines[start + 1:]:
        if not line.lstrip().startswith("|"):
            break
        cells = table_cells(line)
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells if cell):
            continue
        row = {name: (cells[i] if i < len(cells) else "") for i, name in enumerate(names) if name}
        number = row["row"]
        if not re.fullmatch(r"[1-9][0-9]*", number):
            raise ProgramError(f"Epics table row {len(rows) + 1}: # must be a positive whole number")
        if int(number) in seen:
            raise ProgramError(f"Epics table row {number} appears twice")
        seen.add(int(number))
        rows.append(row)
    if len(rows) > MAX_LINES:
        raise ProgramError(f"the Epics table has {len(rows)} rows, over the {MAX_LINES} a program may hold")
    return rows


def plain(cell: str) -> str:
    """A cell's text with HTML list markup turned into `; `-joined items and other tags dropped."""
    text = re.sub(r"</li>\s*<li>", "; ", cell, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def short(text: str, limit: int = MAX_TITLE) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def depends_on(cell: str, row: int) -> list[int]:
    """`none`, empty, or row numbers separated by commas, spaces or `and`."""
    text = cell.strip().lower()
    if text in ("", "none", "-", "—"):
        return []
    parts = [part for part in re.split(r"[,\s]+|\band\b", text) if part]
    if not all(re.fullmatch(r"[1-9][0-9]*", part) for part in parts):
        raise ProgramError(f"Epics table row {row}: Depends on must be row numbers or none")
    return [int(part) for part in parts]


def cut_from(cell: str) -> str | None:
    """The branch a `Cut from` cell names, without code backticks; None when empty."""
    text = cell.strip().strip("`").strip()
    return text or None


def epic_cell(cell: str) -> tuple[str | None, str | None, str]:
    """(key, link, title) of an Epic cell: `[KEY](plan-file.md): Title`, or the title alone, which has no key."""
    text = cell.strip()
    found = LINKED.match(text)
    if found is None:
        return None, None, short(plain(text))
    link = found.group("link").split("#", 1)[0]
    return found.group("key"), link or None, short(plain(found.group("title") or "")) or found.group("key")


def member_plan(folder: str, link: str | None) -> str | None:
    """The repository-relative path a row's link names, when it sits in the program plan's folder itself; None for a
    link outside it, a URL or an absolute path."""
    if not link or "://" in link or link.startswith(("/", "mailto:")):
        return None
    path = posixpath.normpath(posixpath.join(folder, link)) if folder else posixpath.normpath(link)
    if path.startswith("../") or path == "..":
        return None
    return path if posixpath.dirname(path) == folder else None


def program_rows(plan: str, text: str) -> list[dict]:
    """Every Epics row, read: {row, key, title, link, plan, scope, dependsOn, cutFrom}. `plan` is the member plan's
    repository-relative path when the row's link sits in the program plan's folder, else None."""
    folder = posixpath.dirname(plan)
    read = []
    for cells in epics_rows(text):
        row = int(cells["row"])
        key, link, title = epic_cell(cells["epic"])
        read.append({"row": row, "key": key, "title": title, "link": link,
                     "plan": member_plan(folder, link) if key else None,
                     "scope": plain(cells.get("scope", "")), "dependsOn": depends_on(cells.get("dependsOn", ""), row),
                     "cutFrom": cut_from(cells.get("cutFrom", ""))})
    numbers = {entry["row"] for entry in read}
    for entry in read:
        unknown = [n for n in entry["dependsOn"] if n not in numbers]
        if unknown:
            raise ProgramError(f"Epics table row {entry['row']}: Depends on names row "
                               f"{', '.join(map(str, unknown))}, which the table doesn't have")
    return read


def members_of(plan: str, text: str) -> dict[str, str]:
    """{key: member plan path} for every row that makes a member: a key, and a plan file in the program's folder."""
    return {row["key"]: row["plan"] for row in program_rows(plan, text) if row["key"] and row["plan"]}


def program_name(plan: str, text: str) -> str:
    heading = re.search(r"^# (.+)$", text, re.M)
    name = front_matter(text).get("title") or (heading.group(1) if heading else "") or posixpath.basename(
        posixpath.dirname(plan)) or plan
    name = re.sub(r"\s+-\s+Plan$", "", " ".join(name.split()))
    return short(name, 200)


def conflicts(plan: str, text: str, others: dict[str, str]) -> dict[str, list[str]]:
    """{key: [the other program plans naming it as a member]} for this plan's members. `others` maps the other plans
    in the folder, by repository-relative path, to their text; one that isn't a program plan names nobody."""
    mine = members_of(plan, text)
    found: dict[str, list[str]] = {}
    for path, other in sorted(others.items()):
        if path == plan:
            continue
        try:
            theirs = members_of(path, other)
        except ProgramError:
            continue
        for key in mine.keys() & theirs.keys():
            found.setdefault(key, []).append(path)
    return found


def program_of(delivery_plan: str, key: str, plans: dict[str, str]) -> str | None:
    """The one program plan a delivery belongs to, from the plans in its plan's folder (path to text): the plan whose
    Epics table names its key with its plan file. None when none does, or when two name its key, whatever plan file
    each names: then both builds are refused, and it belongs to neither."""
    naming = {}
    for path, text in sorted(plans.items()):
        if path == delivery_plan:
            continue
        try:
            members = members_of(path, text)
        except ProgramError:
            continue
        if key in members:  # by key alone, as conflicts() refuses a build: whatever plan file each row names
            naming[path] = members[key]
    if len(naming) != 1:
        return None
    path, plan = next(iter(naming.items()))
    return path if plan == delivery_plan else None


# -- the hub's document --------------------------------------------------------------------------------------------

def aligned(review: object) -> bool:
    """Whether a plan's review record (`<stem>.review.json`, plan-review-evidence/1) says every lens aligned."""
    return isinstance(review, dict) and review.get("schemaVersion") == "plan-review-evidence/1" \
        and review.get("outcome") == ALIGNED


def plan_state(planned: bool, ready: bool) -> str:
    """The state a member with no record or archive is in: Proposed without its plan file, Ready once its review
    record is aligned, else Planning."""
    if not planned:
        return "Proposed"
    return "Ready" if ready else "Planning"


def build(plan: str, text: str, *, others: dict[str, str], updated: str,
          find: Callable[[str, str | None], dict], read: Callable[[str], str | None]) -> dict:
    """The hub's document from the program plan at `plan` (repository-relative) and its `text`.

    `others` holds the folder's other plans (path to text), to refuse a delivery two programs name. `find(key, plan)`
    returns where the member's delivery is, first match wins: {"source": "record" | "archive" | "preview", "path": ...},
    or {"source": "plan"} / {"source": "none"} when none of those exists. `read(path)` returns a repository-relative
    file's text from the working tree that holds the program plan, or None when it is absent there.

    Lines are the table's rows that make members and the title-only rows; a keyed row whose plan sits outside the
    folder is no member and is named in `warnings` instead."""
    if not epics_rows(text):
        raise ProgramError(f"{plan} has no Epics table, so it is no program plan")
    rows = program_rows(plan, text)
    clash = conflicts(plan, text, others)
    if clash:
        said = "; ".join(f"{key} is also a member of {' and '.join(paths)}" for key, paths in sorted(clash.items()))
        raise ProgramError(f"{said}: a delivery two program plans name belongs to neither; keep it in one of {plan} "
                           f"and {', '.join(sorted({p for paths in clash.values() for p in paths}))}")
    lines, warnings = [], []
    undrawn = {row["row"]: row["key"] for row in rows if row["key"] is not None and row["plan"] is None}
    for row in rows:
        left = [n for n in row["dependsOn"] if n in undrawn]
        line = {"row": row["row"], "title": row["title"], "scope": row["scope"],
                "dependsOn": [n for n in row["dependsOn"] if n not in undrawn], "cutFrom": row["cutFrom"]}
        if row["key"] is not None and row["plan"] is None:
            warnings.append(f"row {row['row']} names {row['key']} with a plan outside {posixpath.dirname(plan) or '.'}"
                            f"/, so it is no member of this program")
            continue
        if left:
            warnings.append(f"row {row['row']} depends on row {', '.join(map(str, left))}, which is no member, so "
                            f"its Depends on leaves {'it' if len(left) == 1 else 'them'} out")
        if row["key"] is None:
            lines.append({**line, "key": None, "plan": None, "member": False,
                          "found": {"source": "none"}, "state": "Proposed"})
            continue
        planned = read(row["plan"])
        review_path = posixpath.splitext(row["plan"])[0] + ".review.json"
        review_text = read(review_path) if planned is not None else None
        try:
            review = json.loads(review_text) if review_text else None
        except ValueError:
            review = None
            warnings.append(f"row {row['row']}: {review_path} isn't JSON, so its review counts as not aligned")
        found = find(row["key"], row["plan"] if planned is not None else None)
        source = found.get("source")
        if source not in SOURCES:
            raise ProgramError(f"row {row['row']}: find returned an unknown source")
        if source == "plan" and planned is None:
            found = {"source": "none"}
        entry = {**line, "key": row["key"], "plan": row["plan"], "member": True, "found": found,
                 "planFile": planned is not None, "reviewAligned": aligned(review)}
        if found["source"] not in ("record", "archive"):
            entry["state"] = plan_state(planned is not None, aligned(review))
        lines.append(entry)
    doc = {"schemaVersion": SCHEMA_VERSION, "updated": updated,
           "program": {"name": program_name(plan, text), "plan": plan,
                       "folder": posixpath.basename(posixpath.dirname(plan)) or "."},
           "lines": lines, "warnings": warnings[:MAX_WARNINGS]}
    validate(doc)
    return doc


# -- the contract ----------------------------------------------------------------------------------------------------

def _need(condition: bool, where: str, what: str) -> None:
    if not condition:
        raise ProgramError(f"{where}: {what}")


def _text(value: object, where: str, limit: int, empty: bool = False) -> None:
    _need(isinstance(value, str) and (empty or value.strip() != "") and len(value) <= limit, where,
          f"must be {'a' if empty else 'a non-empty'} string of at most {limit} characters")


def _keys(value: object, where: str, required: Iterable[str], optional: Iterable[str] = ()) -> dict:
    _need(isinstance(value, dict), where, "must be an object")
    required, allowed = set(required), set(required) | set(optional)
    missing = sorted(required - value.keys())
    _need(not missing, where, f"is missing {', '.join(missing)}")
    extra = sorted(value.keys() - allowed)
    _need(not extra, where, f"has unknown member {', '.join(extra)}")
    return value


def validate(value: object) -> dict:
    """Refuse a `delivery-program/1` document the hub can't trust, naming the key path and never echoing a value."""
    doc = _keys(value, "$", ("schemaVersion", "updated", "program", "lines", "warnings"))
    _need(doc["schemaVersion"] == SCHEMA_VERSION, "$.schemaVersion", f"must be {SCHEMA_VERSION}")
    _need(isinstance(doc["updated"], str) and bool(TIMESTAMP.match(doc["updated"])), "$.updated",
          "must be a UTC timestamp")
    program = _keys(doc["program"], "$.program", ("name", "plan", "folder"))
    _text(program["name"], "$.program.name", 200)
    _text(program["plan"], "$.program.plan", 600)
    _text(program["folder"], "$.program.folder", 200)
    lines = doc["lines"]
    _need(isinstance(lines, list) and len(lines) <= MAX_LINES, "$.lines", f"must be a list of at most {MAX_LINES}")
    rows, keys = set(), set()
    for i, line in enumerate(lines):
        where = f"$.lines[{i}]"
        _keys(line, where, ("row", "key", "title", "plan", "scope", "dependsOn", "cutFrom", "member", "found"),
              ("planFile", "reviewAligned", "state"))
        _need(isinstance(line["row"], int) and not isinstance(line["row"], bool) and line["row"] > 0
              and line["row"] not in rows, f"{where}.row", "must be a positive whole number, unique among lines")
        rows.add(line["row"])
        _text(line["title"], f"{where}.title", MAX_TITLE)
        _text(line["scope"], f"{where}.scope", MAX_TEXT, empty=True)
        _need(isinstance(line["dependsOn"], list) and all(isinstance(n, int) and not isinstance(n, bool) and n > 0
                                                          for n in line["dependsOn"]), f"{where}.dependsOn",
              "must be a list of row numbers")
        _need(line["cutFrom"] is None or (isinstance(line["cutFrom"], str) and 0 < len(line["cutFrom"]) <= 255),
              f"{where}.cutFrom", "must be null or a branch name")
        _need(isinstance(line["member"], bool), f"{where}.member", "must be a boolean")
        found = line["found"]
        _need(isinstance(found, dict) and found.get("source") in SOURCES, f"{where}.found.source",
              f"must be one of {', '.join(SOURCES)}")
        if found["source"] in ("record", "archive", "preview"):
            _keys(found, f"{where}.found", ("source", "path"))
            _text(found["path"], f"{where}.found.path", 4096)
        else:
            _keys(found, f"{where}.found", ("source",))
        if line["key"] is None:
            _need(line["plan"] is None and line["member"] is False and found["source"] == "none"
                  and line.get("state") == "Proposed" and "planFile" not in line and "reviewAligned" not in line,
                  where, "a row without a key is a Proposed line, no member, with no plan")
            continue
        _need(isinstance(line["key"], str) and bool(KEY.match(line["key"])) and line["key"] not in keys,
              f"{where}.key", "must be null or an issue key, unique among lines")
        keys.add(line["key"])
        _need(line["member"] is True, f"{where}.member", "a keyed line is a member")
        _text(line["plan"], f"{where}.plan", 600)
        _need(posixpath.dirname(line["plan"]) == posixpath.dirname(program["plan"]), f"{where}.plan",
              "must sit in the program plan's folder")
        _need(isinstance(line.get("planFile"), bool) and isinstance(line.get("reviewAligned"), bool), where,
              "a member says whether its plan file exists and whether its review record is aligned")
        delivered = found["source"] in ("record", "archive")
        _need(("state" in line) != delivered, f"{where}.state",
              "is set exactly when no record or archive decides the line's state")
        if not delivered:
            _need(line["state"] == plan_state(line["planFile"], line["reviewAligned"]), f"{where}.state",
                  "must follow from the plan file and its review record")
        _need(not (found["source"] in ("plan", "preview") and not line["planFile"]), f"{where}.found",
              "a plan or preview source needs the plan file")
    for i, line in enumerate(lines):
        _need(all(n in rows for n in line["dependsOn"]), f"$.lines[{i}].dependsOn", "must name rows among the lines")
    warnings = doc["warnings"]
    _need(isinstance(warnings, list) and len(warnings) <= MAX_WARNINGS, "$.warnings",
          f"must be a list of at most {MAX_WARNINGS}")
    for i, warning in enumerate(warnings):
        _text(warning, f"$.warnings[{i}]", MAX_TEXT)
    size = len((json.dumps(doc, indent=2) + "\n").encode("utf-8"))
    _need(size <= PROGRAM_LIMIT_BYTES, "$", f"holds {size} bytes, over the 1 MiB a program document may hold")
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="program.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate a delivery-program/1 file")
    check.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    try:
        validate(json.loads(args.path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        print(f"{args.path}: {error if isinstance(error, ProgramError) else 'not a readable JSON file'}",
              file=sys.stderr)
        return 1
    print(f"{args.path}: a valid {SCHEMA_VERSION}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
