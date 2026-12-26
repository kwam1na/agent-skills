#!/usr/bin/env python3
"""A program: one plan delivered as several epics, each its own delivery, and the hub's document, `delivery-program/1`.

A program is a plan whose `## Epics` table names each epic. Its columns are `#`, `Epic`, `Scope`, `Depends on` and,
optionally, `Cut from` and `Group`. `Epic` holds `[KEY](plan-file.md): Title` once the epic has a key, or the title alone
while it has none; `Depends on` holds row numbers, or `none`; `Cut from` names the branch the epic's integration branch
was cut from, and empty, or a missing column, means the default branch; `Group` names the group the plan puts the epic
in, and empty, or a missing column, puts it in none. The hub never names a group itself.

A delivery is a member when the table names its key and its plan file sits in the program plan's folder. An epic that
delivers from another repository is a member too when its row names that repository: a trailing `(repository)` in the
Epic cell, which may link the delivery's hosted page as `([repository](https://host/d/<publicId>))`, or a link to the
plan's file on a forge, `[KEY](https://forge/owner/repository/blob/...)`. Its state is read from its hosted page when the row links one, and is
plan-side otherwise. A keyed row whose plan sits elsewhere and that names no repository is no member, and a warning says
so. A delivery two program plans name belongs to neither, and a build of either is refused, naming both.

Standard library only, and pure: what the repository holds (records, archives, previews, review records) reaches it
through the caller's `find` and `read`, so the model is tested without a repository. `current_members` alone reads a
repository, by running this release's own `run_delivery.py program-members` there. ``python3 -B program.py check
<path>`` validates a `delivery-program/1` file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import re
import subprocess
import sys
import datetime
from collections.abc import Callable, Iterable
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:  # program_state.py sits beside this file
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import program_state  # noqa: E402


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
# A repository's name as a row gives it, `name` or `owner/name`; a hosted delivery page; a forge link's owner and name.
REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,99})?"
NAMED = re.compile(rf"^(?P<title>.*?)\s*\((?:\[(?P<linked>{REPOSITORY})\]\((?P<href>[^()\s]+)\)|(?P<name>{REPOSITORY}))\)$")
HOSTED_PAGE = re.compile(r"^https://[^/?#@:\s]+(?::[0-9]{1,5})?/d/[a-f0-9]{64}$")
# A closed card's archive locator: opaque, so a card on a remote names no machine, user or folder.
LOCATOR = re.compile(r"^[a-f0-9]{16}$")
# A path a card may not carry: absolute, or from a home directory, on any operating system.
ABSOLUTE = re.compile(r"^(?:[/\\~]|[A-Za-z]:)")
# A forge link: a file in a forge's repository, `https://host/owner/name/<file route>/...`, which names the repository
# and links the epic's plan. Any other link names no repository, so a tracker's, an issue's or a document's page,
# `https://host/browse/KEY-1`, `https://host/projects/KEY/issues/KEY-1` or `https://host/team/Plan`, is never read as one.
FORGE = re.compile(r"^https://[^/?#@\s]+/[A-Za-z0-9._-]+/(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*?)(?:\.git)?"
                   r"/(?:blob|tree|src|raw|browse|-/(?:blob|tree|raw))(?:[/?#].*)?$")
FILE_NAME = re.compile(r"\.(?:md|markdown|html?|txt|json)$", re.I)
# A forge link's file route, and the path after it: the ref and the file, as one text, never split, since a ref may hold
# a slash. A folder route (`tree/`) names no file.
FORGE_FILE = re.compile(r"^https://[^/?#@\s]+/[A-Za-z0-9._-]+/[A-Za-z0-9][A-Za-z0-9._-]*"
                        r"/(?:blob|src|raw|browse|-/(?:blob|raw))/(?P<path>[^?#]+)")
MAX_GROUP = 100
MAX_WHO = 200
MAX_WAITING = 20
# Where a member's delivery is found, first match wins, then what is left when none is. A member from another
# repository is found by its card or on its hosted page, `hosted`, or not at all. A card (`member-card/1`, on the
# member's own remote) says the member's phase and page; a planning card is plan-side.
SOURCES = ("record", "archive", "hosted", "card", "preview", "plan", "none")
DELIVERED_SOURCES = ("record", "archive", "hosted", "card")
CARD_PHASES = ("planning", "running", "closed", "ended")
# The states a member with no record or archive is in; one with either takes its state from what that holds.
PLAN_STATES = ("Proposed", "Planning", "Ready")
DELIVERED_STATES = program_state.CLOSED_STATES + program_state.RUNNING_STATES + program_state.LEGACY_STATES
MAX_KIND = 100
MAX_SINCE = 64
MAX_FOLLOW_UP = 200
# The marks that say why at length: a member not seen yet, and a line no Epics row names.
SAID_MARKS = ("unfound", "unlisted")
ALIGNED = "unanimous-alignment"
COLUMNS = {"#": "row", "epic": "epic", "scope": "scope", "depends on": "dependsOn", "cut from": "cutFrom",
           "group": "group"}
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
    """The Epics table's rows, in table order, as {row, epic, scope, dependsOn, cutFrom, group} cell text. Refuses a table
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


def repository_of(title: str, link: str | None) -> tuple[str, str | None, str | None, bool]:
    """(title, repository, hosted page, plan linked) of a row that isn't a member in the program's folder: the
    repository a trailing `(name)` or `([name](hosted page))` gives, else the one a forge link names; the hosted page the
    row links, by its key or its repository; and whether its key links its plan: a path, or the plan's file on a forge.
    An issue's or a tracker's page is no plan. The title loses the trailing name; it keeps a parenthesis that names no
    repository."""
    found = NAMED.match(title)
    repository = hosted = None
    if found is not None:
        title = found.group("title").strip()
        repository = found.group("linked") or found.group("name")
        href = found.group("href")
        hosted = href if href and HOSTED_PAGE.match(href) else None
    forge = FORGE.match(link) if link else None
    if forge is not None and FILE_NAME.search(forge.group("name")):
        forge = None
    if link and HOSTED_PAGE.match(link):
        hosted = link
    elif repository is None and forge is not None:
        repository = forge.group("name")
    planned = bool(link) and link != hosted and (forge is not None or "://" not in link)
    return title, repository, hosted, planned


def group_cell(cell: str) -> str | None:
    """The group a `Group` cell names, without code backticks; None when empty."""
    text = short(plain(cell).strip("`").strip(), MAX_GROUP)
    return text or None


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
    """Every Epics row, read: {row, key, title, link, plan, repository, hosted, planLink, scope, dependsOn, cutFrom,
    group}. `plan` is the member plan's repository-relative path when the row's link sits in the program plan's folder,
    else None; such a row delivers from this repository, and `repository` and `hosted` are None. Any other row's
    `repository` is the repository it names and `hosted` the hosted page it links, each None when it names none, and
    `planLink` says whether its link names its plan."""
    folder = posixpath.dirname(plan)
    read = []
    for cells in epics_rows(text):
        row = int(cells["row"])
        key, link, title = epic_cell(cells["epic"])
        member = member_plan(folder, link) if key else None
        repository = hosted = None
        planned = member is not None
        if member is None:
            title, repository, hosted, planned = repository_of(title, link)
            title = title or key or plain(cells["epic"])
        read.append({"row": row, "key": key, "title": title, "link": link, "plan": member,
                     "repository": repository, "hosted": hosted, "planLink": planned,
                     "scope": plain(cells.get("scope", "")), "dependsOn": depends_on(cells.get("dependsOn", ""), row),
                     "cutFrom": cut_from(cells.get("cutFrom", "")), "group": group_cell(cells.get("group", ""))})
    numbers = {entry["row"] for entry in read}
    for entry in read:
        unknown = [n for n in entry["dependsOn"] if n not in numbers]
        if unknown:
            raise ProgramError(f"Epics table row {entry['row']}: Depends on names row "
                               f"{', '.join(map(str, unknown))}, which the table doesn't have")
    return read


def members_of(plan: str, text: str) -> dict[str, str]:
    """{key: member plan path} for every row that makes a member in this repository: a key, and a plan file in the
    program's folder. A member from another repository has no plan here, and is not among them."""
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

def forge_plan_path(link: str | None) -> str | None:
    """Everything after a forge link's file route (`blob/`, `-/blob/`, `src/`, `raw/`, `-/raw/` or `browse/`): the ref
    and the plan's path, as the text a planning card's `plan` is matched against. None for a folder route, a link
    that names no forge file, or none."""
    if not link or FORGE.match(link) is None:
        return None
    found = FORGE_FILE.match(link)
    return found.group("path").rstrip("/") or None if found else None


def forge_repository(link: str | None) -> str | None:
    """The `owner/name` a forge link names, as a member repository's remote is derived from it; None for a link that
    is no forge's."""
    found = FORGE.match(link) if link else None
    if found is None:
        return None
    owner = link.split("://", 1)[1].split("/")[1]
    return f"{owner}/{found.group('name')}"


def card_for(cards: Iterable[dict], key: str, link: str | None) -> dict | None:
    """A cross-repository member's card among `cards` (each `member-card/1`): the one with its key, else the planning
    card the row's forge `link` names, whose `plan` is a suffix of the link's path text on a path segment boundary: the
    longest such `plan` when several are, as the most specific. None when neither is there."""
    cards = [card for card in cards if isinstance(card, dict)]
    keyed = next((card for card in cards if card.get("key") == key), None)
    if keyed is not None:
        return keyed
    text = forge_plan_path(link)
    if text is None:
        return None
    matched = [card for card in cards if card.get("key") is None and isinstance(card.get("plan"), str) and card["plan"]
               and (text == card["plan"] or text.endswith("/" + card["plan"]))]
    return max(matched, key=lambda card: len(card["plan"]), default=None)


CARD_SPEC = "member-card/1"
CARD_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
# A member's slug as the operator desk pins its identity: a review slug that starts with a letter, at most 63 long.
MEMBER_SLUG = re.compile(r"[a-z][a-z0-9-]{0,62}")
MEMBER_SLUG_DIGITS = 20


def digest(data: object) -> str:
    """The sha256 of `data` as compact, key-sorted, ASCII-escaped JSON, as 64 lowercase hex digits: the released
    model_policy's digest, so an identity either one makes stays the same."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def member_slug(plan: str, review: str | None = None) -> str:
    """A member's slug, the one rule every producer of a member's identity follows: its plan's `reviewSlug`, `review`,
    when that is one MEMBER_SLUG holds; else `plan-` and the first MEMBER_SLUG_DIGITS hex digits of `digest` of its
    plan's repository path, the JSON string `plan` with forward slashes, so a path's quotes and escapes are hashed
    too. Never a key: a delivery and the plan it was
    previewed from keep one identity."""
    if isinstance(review, str) and MEMBER_SLUG.fullmatch(review):
        return review
    return "plan-" + digest(plan)[:MEMBER_SLUG_DIGITS]


def validate_card(value: object) -> dict:
    """Refuse a member card (`member-card/1`) the hub can't trust, naming the key path and never echoing a value: its
    key (null while planning), plan, the program plan it claims, slug, phase, page and when it was written, and once
    closed when, whether every finish line was met, its stops, integration branch and where its archive is."""
    card = _keys(value, "$", ("spec", "key", "plan", "program", "slug", "phase", "page", "at"),
                 ("closedAt", "finishMet", "stops", "integration", "archive"))
    _need(card["spec"] == CARD_SPEC, "$.spec", f"must be {CARD_SPEC}")
    _need(card["key"] is None or isinstance(card["key"], str) and bool(KEY.match(card["key"])), "$.key",
          "must be null or an issue key")
    _text(card["plan"], "$.plan", 600)
    _need(not ABSOLUTE.match(card["plan"]), "$.plan", "must be repository-relative")
    _need(card["program"] is None or isinstance(card["program"], str) and 0 < len(card["program"]) <= 600
          and not ABSOLUTE.match(card["program"]), "$.program", "must be null or the program plan's relative path")
    _need(isinstance(card["slug"], str) and bool(CARD_SLUG.match(card["slug"])), "$.slug", "must be a review slug")
    _need(card["phase"] in CARD_PHASES, "$.phase", f"must be one of {', '.join(CARD_PHASES)}")
    _need(card["key"] is not None or card["phase"] == "planning", "$.key", "only a planning card has no key")
    _need(card["page"] is None or isinstance(card["page"], str) and len(card["page"]) <= 2048
          and bool(HOSTED_PAGE.match(card["page"])), "$.page", "must be null or a hosted page")
    _need(isinstance(card["at"], str) and bool(TIMESTAMP.match(card["at"])), "$.at", "must be a UTC timestamp")
    closed = card["phase"] in ("closed", "ended")
    _need(closed == ("closedAt" in card), "$", "a closed or ended card says when it closed, and only then")
    if closed:
        _need(isinstance(card["closedAt"], str) and bool(TIMESTAMP.match(card["closedAt"])), "$.closedAt",
              "must be a UTC timestamp")
        _need(card.get("finishMet") is (card["phase"] == "closed"), "$.finishMet",
              "is true for a closed card and false for an ended one")
    stops = card.get("stops")
    _need(stops is None or isinstance(stops, list) and len(stops) == 2 and all(
        type(n) is int and n >= 0 for n in stops) and stops[0] <= stops[1], "$.stops", "must be [done, planned]")
    _need(card.get("integration") is None or isinstance(card["integration"], str)
          and 0 < len(card["integration"]) <= 255, "$.integration", "must be null or a branch name")
    if card.get("archive") is not None:
        archive = _keys(card["archive"], "$.archive", ("locator",))
        _need(isinstance(archive["locator"], str) and bool(LOCATOR.match(archive["locator"])), "$.archive.locator",
              "must be 16 lowercase hex digits, naming no machine or path")
    size = len(json.dumps(card).encode("utf-8"))
    _need(size <= 16 * 1024, "$", "a card holds at most 16 KiB")
    return card


def delivered(found: dict) -> bool:
    """Whether a line's found holds its delivery: a record, an archive, a hosted copy or a card, but a planning card,
    which is plan-side."""
    return found.get("source") in DELIVERED_SOURCES and not (
        found.get("source") == "card" and found.get("phase") == "planning")


def planning(found: dict) -> bool:
    """Whether a line's found says it is being planned without its plan file here: a preview, or a planning card."""
    return found.get("source") == "preview" or found.get("source") == "card" and found.get("phase") == "planning"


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
          find: Callable[[str, str | None], dict], read: Callable[[str], str | None],
          facts: Callable[[str, dict], dict | None], releases: dict[str, dict] | None = None,
          now: datetime.datetime, default: str, check: Callable[[str, str], bool | None],
          branch: Callable[[str], str | None] = lambda key: None,
          hosted: Callable[[str, str], dict | None] = lambda key, page: None,
          card: Callable[[str, str | None, str], dict | None] = lambda key, link, repository: None,
          kept_card: Callable[[str], object] = lambda key: None,
          repository: str | None = None, remote: str | None = None, previous: object = None,
          claims: Iterable[dict] = (), problems: Iterable[dict] = (), ready: object = None,
          head: Callable[[str], str | None] = lambda branch: None,
          follow_up: Callable[[str], dict | None] = lambda key: None) -> dict:
    """The hub's document from the program plan at `plan` (repository-relative) and its `text`.

    `others` holds the folder's other plans (path to text), to refuse a delivery two programs name. `find(key, plan)`
    returns where the member's delivery is, first match wins: {"source": "record" | "archive" | "preview", "path": ...},
    its card, {"source": "card", "phase", "page", "path"?}, or {"source": "plan"} / {"source": "none"} when none of
    those exists; `plan` is the row's plan path whether or not its file is here, so a preview is found by it. `read(path)`
    returns a repository-relative file's text from the working tree that holds the program plan, or None when it is
    absent there. A preview or a planning card reads Planning though the plan file is absent.

    Lines are the table's rows that make members and the title-only rows; a keyed row whose plan sits outside the
    folder and that names no repository is no member and is named in `warnings` instead. A member from another
    repository is found through `hosted(key, page)` when its row links its hosted page: {"source": "hosted", "path":
    ...}, the folder holding a copy of what that page publishes, as a record's folder holds it; or None when the page
    can't be read, and the line is plan-side then: Planning when its row links its plan, else Proposed. Before that, its
    card: `card(key, link, repository)`, from the remote of the repository the row names, matched by key, else, for a
    planning card, by the plan path the row's forge `link` names;
    a card found is read before the row's own hosted link, and a page that differs from the row's is a warning: the
    link moves by itself. `repository` names the repository the program plan sits in, for the page to name beside a
    member's key, and `remote` the remote whose cards were read, for the reason a member found nowhere gives (its
    `unfound` mark).

    Then the state sheet (program_state.py): `facts(key, found)` reads a record or archive line's record
    (program_state.record_facts); `releases` maps a key to its release from its ship pull requests; `now` is the
    clock; `default` is the program's default branch; `check` answers stacking's git question; `branch(key)` names a
    member's integration branch when its record names none (None while it has none).

    `previous` is the hub's document as last built, if any. A member whose line there was found in its record,
    archive or card, and whose folder now gives nothing (found no longer, or a record that can't be read), keeps that
    line (`kept_line`): a folder cleaned after close is no delivery under way, and a card read once stays read. A kept
    card line is a warning naming where the card said it closed, from `kept_card(key)`, the card the hub last read for
    it. With no such line, a member whose record can't be read is plan-side, with the `stale` mark.

    `ready` is program-ready's record in the hub's folder, if any, and `head(branch)` the remote's head of a branch as
    the build's fetch left it: the program's `ready` (program_state.readiness). `follow_up(key)` is a member's
    follow-up as its follow-up record says (program_state.follow_up), or None: a closed line names it as `followUp`.

    `claims` are the deliveries that name this program plan as theirs (`program_claims`), each {key, plan, slug,
    source, path} with a card's phase and page, matched to a row by key, else by plan: one no row names is a line after
    the table's, `listed: false`, marked `unlisted` and read from its claim's source; a keyed row that links no plan is
    a Proposed member, `unfound`, naming the claim that matches it. A claim flagged `foreign`, naming another
    `program` while its `row` names its key or links its plan, leaves that row as it reads and is a warning and a
    problem, naming the plan it claims and, flagged `gone` too, that no program plan is there any more. `problems` are
    the reads that failed, each {key?, plan?, cause}. `program.membership` counts what reconciling found: it is `complete` only with
    no unfound, stale or unlisted line and no problem."""
    if not epics_rows(text):
        raise ProgramError(f"{plan} has no Epics table, so it is no program plan")
    rows = program_rows(plan, text)
    clash = conflicts(plan, text, others)
    if clash:
        said = "; ".join(f"{key} is also a member of {' and '.join(paths)}" for key, paths in sorted(clash.items()))
        raise ProgramError(f"{said}: a delivery two program plans name belongs to neither; keep it in one of {plan} "
                           f"and {', '.join(sorted({p for paths in clash.values() for p in paths}))}")
    lines, warnings, problems = [], [], list(problems)
    claimed, unlisted = match_claims(rows, claims, plan, warnings, problems)
    # A keyed row whose plan sits outside the folder and that names no repository is no member; one that links no plan
    # at all is a member not seen yet.
    undrawn = {row["row"]: row["key"] for row in rows
               if row["key"] is not None and row["plan"] is None and row["repository"] is None and row["planLink"]}
    for row in rows:
        left = [n for n in row["dependsOn"] if n in undrawn]
        line = {"row": row["row"], "title": row["title"], "scope": row["scope"],
                "dependsOn": [n for n in row["dependsOn"] if n not in undrawn], "cutFrom": row["cutFrom"],
                "repository": row["repository"], "hosted": row["hosted"], "group": row["group"]}
        if row["key"] is not None and row["plan"] is None and row["repository"] is None and not row["planLink"]:
            warnings.append(unlinked_words(row))
            lines.append({**line, "key": row["key"], "plan": None, "member": True, "found": {"source": "none"},
                          "planFile": False, "reviewAligned": False, "state": "Proposed"})
            continue
        if row["row"] in undrawn:
            warnings.append(f"row {row['row']} names {row['key']} with a plan outside {posixpath.dirname(plan) or '.'}"
                            f"/ and names no repository, so it is no member of this program: give its repository "
                            f"after its title, as `Title (repository)`")
            continue
        if left:
            warnings.append(f"row {row['row']} depends on row {', '.join(map(str, left))}, which is no member, so "
                            f"its Depends on leaves {'it' if len(left) == 1 else 'them'} out")
        if row["key"] is None:
            lines.append({**line, "hosted": None, "key": None, "plan": None, "member": False,
                          "found": {"source": "none"}, "state": "Proposed"})
            continue
        if row["plan"] is None:  # a member from another repository: its card, its hosted page, else its row
            linked = row["planLink"]
            found = card(row["key"], row["link"], row["repository"])
            if found is not None and not delivered(found) and row["hosted"]:
                found = None  # a planning card never outranks the delivery page its row links
            if found is not None:
                if found.get("source") != "card" or found.get("phase") not in CARD_PHASES:
                    raise ProgramError(f"row {row['row']}: card returned something other than a card")
                if row["hosted"] and found.get("page") and found["page"] != row["hosted"]:
                    warnings.append(f"row {row['row']} links {row['hosted']}, but {row['key']}'s card names a newer "
                                    f"page, {found['page']}, so its line is drawn from the card")
            else:
                found = hosted(row["key"], row["hosted"]) if row["hosted"] else None
                if found is not None and (found.get("source") != "hosted" or not isinstance(found.get("path"), str)):
                    raise ProgramError(f"row {row['row']}: hosted returned something other than a hosted copy")
            found = found or {"source": "plan" if linked else "none"}
            lines.append({**line, "key": row["key"], "plan": None, "member": True, "found": found,
                          "planFile": linked, "reviewAligned": False,
                          "state": plan_state(linked or planning(found), False)})
            continue
        planned = read(row["plan"])
        review_path = posixpath.splitext(row["plan"])[0] + ".review.json"
        review_text = read(review_path) if planned is not None else None
        try:
            review = json.loads(review_text) if review_text else None
        except ValueError:
            review = None
            warnings.append(f"row {row['row']}: {review_path} isn't JSON, so its review counts as not aligned")
        found = find(row["key"], row["plan"])
        source = found.get("source")
        if source not in SOURCES or source == "hosted" or source == "card" and found.get("phase") not in CARD_PHASES:
            raise ProgramError(f"row {row['row']}: find returned an unknown source")
        if source == "plan" and planned is None:
            found = {"source": "none"}
        entry = {**line, "key": row["key"], "plan": row["plan"], "member": True, "found": found,
                 "planFile": planned is not None, "reviewAligned": aligned(review),
                 "state": plan_state(planned is not None or planning(found), aligned(review))}
        lines.append(entry)
    last = max((row["row"] for row in rows), default=0)
    for number, claim in enumerate(unlisted, start=last + 1):  # read from its claim, after the table's lines
        found = claim_found(claim)
        planned = read(claim["plan"]) is not None
        lines.append({"row": number, "title": claim.get("key") or posixpath.basename(claim["plan"]), "scope": "",
                      "dependsOn": [], "cutFrom": None, "repository": None, "hosted": None, "group": None,
                      "key": claim.get("key"), "plan": claim["plan"], "member": True, "found": found,
                      "planFile": planned, "reviewAligned": False, "listed": False,
                      "state": plan_state(planned or planning(found), False)})
    sheet, members, heard = [], [], []
    built, since = previous_lines(previous)
    for entry in lines:
        is_delivered = delivered(entry["found"])
        held = facts(entry["key"], entry["found"]) if is_delivered else None
        # A line its build can't place, unlisted or a row linking no plan, never takes the line a last build drew.
        before = built.get(entry["key"]) if entry["key"] and entry.get("listed") is not False and (
            entry["plan"] is not None or entry["repository"] is not None) else None
        release = (releases or {}).get(entry["key"]) if entry["key"] else None
        release = ({"state": release.get("state"), "branch": release.get("branch"),
                    "waiting": release.get("waiting") is True} if release else None)
        # A landing names a branch of the member's own repository, so only this one's default branch is known by name.
        if entry["repository"] is None and not (
                entry.get("listed") is False and unlisted[entry["row"] - last - 1].get("peer")):
            release = program_state.landed_release(held, release, default)
        if before is not None and (not is_delivered or held is None):
            # Its folder gives nothing now: it keeps the line its last build drew, with its release as the forge says.
            kept, read_line = kept_line(before, previous["program"].get("attention"), since, row=entry["row"],
                                        release=release)
            entry.update(kept)
            entry.pop("followUp", None)
            follow = follow_up(entry["key"]) if kept["state"] in program_state.CLOSED_STATES else None
            if follow is not None:
                entry["followUp"] = dict(follow)
            if kept["found"].get("source") == "card":
                warnings.append(kept_card_warning(entry, kept_card(entry["key"])))
            sheet.append(read_line)
            members.append({"row": entry["row"], "key": entry["key"], "cutFrom": entry["cutFrom"],
                            "dependsOn": entry["dependsOn"], "state": entry["state"],
                            "integration": branch(entry["key"])})
            continue
        unread = is_delivered and held is None
        if unread:  # a record that can't be read, never built: plan-side, and behind
            entry.update(found={"source": "plan"} if entry.get("planFile") else {"source": "none"})
            is_delivered = False
        read_line = program_state.line(entry["row"], entry["state"], held, release, now)
        if unread:
            read_line["marks"] = [{"kind": "stale"}]
        elif entry["member"] and entry["found"]["source"] == "none":  # looked for, and not seen yet
            read_line["marks"] = [{"kind": "unfound", "why": unfound_why(entry, remote, claimed.get(entry["row"]))}]
        if entry.get("listed") is False:
            claim = unlisted[entry["row"] - last - 1]
            read_line["marks"] = read_line["marks"] + [{"kind": "unlisted", "why": unlisted_why(claim, plan)}]
        if held is not None and read_line["state"] in program_state.RUNNING_STATES:
            heard.append((held.get("listAt") if held.get("live") else held.get("readAt")) or held.get("lastEntry"))
        entry.update(sheet_line(read_line, is_delivered), release=release)
        follow = follow_up(entry["key"]) if entry["key"] and read_line["state"] in program_state.CLOSED_STATES else None
        if follow is not None:
            entry["followUp"] = dict(follow)
        sheet.append(read_line)
        members.append({"row": entry["row"], "key": entry["key"], "cutFrom": entry["cutFrom"],
                        "dependsOn": entry["dependsOn"], "state": entry["state"],
                        "integration": ((held or {}).get("integration") or (branch(entry["key"]) if entry["key"]
                                                                              else None))})
    drawn, stacked = program_state.stacking(members, default=default, check=check)
    for entry in lines:
        entry.update(drawn[entry["row"]])
    warnings.extend(stacked)
    doc = {"schemaVersion": SCHEMA_VERSION, "updated": updated,
           "program": {"name": program_name(plan, text), "plan": plan,
                       "folder": posixpath.basename(posixpath.dirname(plan)) or ".", "default": default,
                       "repository": repository if repository and re.fullmatch(REPOSITORY, repository) else None,
                       **program_state.program_state(sheet), **attention(sheet),
                       "membership": membership(lines, problems, heard),
                       "ready": program_state.readiness(ready, head)},
           "lines": lines, "warnings": warnings[:MAX_WARNINGS]}
    validate(doc)
    return doc


def match_claims(rows: list[dict], claims: Iterable[dict], plan: str, warnings: list[str],
                 problems: list[dict]) -> tuple[dict[int, dict], list[dict]]:
    """Each claim matched to the row that names its key, else to the row that links its plan: {row: its claim}, and the
    claims no row names, in the order given. A claim with no key whose plan is the program plan itself, as the card its
    preview publishes, is no member and is left out. A foreign claim, for another program, is matched to nothing, and
    is a warning and a membership problem naming both plans, or, flagged `gone`, the program plan that is no longer
    there: the row's delivery says it belongs elsewhere, so this program's membership isn't settled."""
    by_key = {row["key"]: row["row"] for row in rows if row["key"]}
    by_plan = {row["plan"]: row["row"] for row in rows if row["plan"]}
    claimed, unlisted = {}, []
    for claim in claims:
        if claim.get("foreign"):
            named = claim["key"] or claim["plan"]
            said = (f"row {claim['row']} names {named}, but {claim_place(claim)} claims {claim['program']}, a program "
                    "plan that is no longer there") if claim.get("gone") else (
                f"row {claim['row']} names {named}, but {claim_place(claim)} claims it for {claim['program']}, not "
                f"{plan}")
            warnings.append(said)
            problems.append({**({"key": claim["key"]} if claim.get("key") else {}), "plan": claim["plan"],
                             "cause": said})
            continue
        number = by_key.get(claim.get("key")) or by_plan.get(claim.get("plan"))
        if number is not None:
            claimed.setdefault(number, claim)
        elif claim.get("key") or claim["plan"] != plan:  # the program plan's own planning card is no member
            unlisted.append(claim)
    return claimed, unlisted


def claim_found(claim: dict) -> dict:
    """Where an unlisted line is read from: its claim's source, as `find` gives one."""
    if claim["source"] == "card":
        return {"source": "card", "phase": claim["phase"], "page": claim.get("page"),
                **({"path": claim["path"]} if claim.get("path") else {})}
    return {"source": claim["source"], "path": claim["path"]}


def claim_place(claim: dict) -> str:
    """The claim as a reason names it: its key's source, or the source of its plan, and never a local address, since
    the reason reaches the hosted cut."""
    return f"{claim['key']}'s {claim['source']}" if claim.get("key") else f"the {claim['source']} of {claim['plan']}"


def unlinked_words(row: dict) -> str:
    return f"row {row['row']} names {row['key']} but links no plan"


def unlisted_why(claim: dict, plan: str) -> str:
    """Why a line is `unlisted`: what claims the program, and that no Epics row names it."""
    named = claim["key"] if claim.get("key") else f"or links {claim['plan']}"
    return f"{claim_place(claim)} claims {plan} but no Epics row names {named}"


def membership(lines: list[dict], problems: Iterable[dict], heard: list[object]) -> dict:
    """The program's membership as reconciling read it: its listed member lines, its unlisted, unfound and stale ones,
    the reads that failed, and the earliest time the running lines' evidence was heard."""
    kinds = [[mark["kind"] for mark in line.get("marks") or []] for line in lines if line["member"]]
    failed = [{name: problem[name] for name in ("key", "plan", "cause") if problem.get(name) is not None}
              for problem in problems][:MAX_WARNINGS]
    counts = {"listed": sum(1 for line in lines if line["member"] and line.get("listed") is not False),
              **{kind: sum(1 for held in kinds if kind in held) for kind in ("unlisted", "unfound", "stale")}}
    times = [(program_state.parse_time(at), at) for at in heard if isinstance(at, str)]
    times = [(at, said) for at, said in times if at is not None]
    return {"complete": not (counts["unlisted"] or counts["unfound"] or counts["stale"] or failed), **counts,
            "problems": failed, "oldest": min(times)[1] if times else None}


def keep_unlisted(line: dict, marks: list[dict]) -> list[dict]:
    """`marks` read again for a line, with its `unlisted` mark kept last: no reading of its record names it, only the
    build's reconciling does."""
    return [mark for mark in marks if mark.get("kind") != "unlisted"] + [
        dict(mark) for mark in line.get("marks") or [] if mark.get("kind") == "unlisted"]


def recounted(program: dict, lines: list[dict]) -> dict:
    """The program with its membership counted again from `lines`, read again since the build: its problems and
    oldest evidence as the build found them. A program with no membership is as it was."""
    if not isinstance(program.get("membership"), dict):
        return program
    held = program["membership"]
    oldest = held.get("oldest")
    return {**program, "membership": membership(lines, held.get("problems") or [], [oldest] if oldest else [])}


def unfound_why(line: dict, remote: str | None, claim: dict | None = None) -> str:
    """Why a member reads `unfound`: what the hub looked for and where, as not seen yet, never as no member; for a row
    that links no plan, that, and the claim that names its key."""
    if line["plan"] is None and line["repository"] is None:
        return unlinked_words(line) + (f"; {claim_place(claim)} claims it for this program" if claim else "")
    if line["plan"] is None:
        return (f"not seen yet: no card on {line['repository']}'s remote, and its row links no hosted page or plan "
                "that reads")
    return (f"not seen yet: no record, archive or preview here, no card on {remote or 'the remote'}, and no plan at "
            f"{line['plan']}")


def kept_card_warning(line: dict, card: object) -> str:
    """What the hub says of a line kept from a card it can't read now: the locator of the archive that card said the
    delivery closed into, when the card it kept says so. Only the machine it closed on maps a locator to its folder."""
    said = f"row {line['row']}: {line['key']}'s card can't be read now, so its line is kept as last built"
    try:
        validate_card(card)
    except ProgramError:
        return said
    archive = card.get("archive")
    return short(f"{said}; its archive is locator {archive['locator']}, which the machine it closed on maps to its "
                 "folder", MAX_TEXT) if archive else said


def previous_lines(previous: object) -> tuple[dict[str, dict], str | None]:
    """The lines of the hub's last build that a record, an archive or a card drew, by key, and when it was built. A
    previous document that isn't one gives none."""
    if not isinstance(previous, dict) or not isinstance(previous.get("program"), dict) \
            or not isinstance(previous.get("lines"), list):
        return {}, None
    since = previous.get("updated") if isinstance(previous.get("updated"), str) else None
    built = {}
    for line in previous["lines"]:
        found = line.get("found") if isinstance(line, dict) else None
        if isinstance(found, dict) and found.get("source") in ("record", "archive", "card") \
                and isinstance(line.get("key"), str) \
                and line.get("state") in DELIVERED_STATES:
            built[line["key"]] = line
    return built, since


def kept_line(line: dict, attention: object, since: str | None, *, row: int,
              release: dict | None = None) -> tuple[dict, dict]:
    """A line kept as it was last built, since its folder gives nothing now, and the sheet's reading of it: its found,
    state, stops, release and parties as built. A closed line stays final, with no marks, but takes `release`, the
    forge's reading now, when there is one: On main or In QA as it says, else Closed or Ended as built, but a line
    built On main stays there unless a ship pull request is open, as one that landed by its record alone; its parties,
    its release's, end once it reads On main. Any other line is `stale` since it was built. Its needs and parties' times are the ones the last build's attention list held for
    its row. An earlier build's Running reads Idle."""
    state = "Idle" if line["state"] in program_state.LEGACY_STATES else line["state"]
    closed = state in program_state.CLOSED_STATES
    if closed and release is not None and not (
            state == "On main" and release.get("state") is None and not release.get("waiting")):
        state = release["state"] if release.get("state") in ("On main", "In QA") else (
            "Ended" if line["state"] == "Ended" else "Closed")
        line = {**line, "release": release}
    marks = [] if closed else [{"kind": "stale", **({"since": since} if since else {})}]
    said = attention if isinstance(attention, dict) else {}
    parties = [] if state == "On main" else [who for who in line.get("waitingOn") or [] if isinstance(who, str)]
    held_since = {wait.get("party"): wait.get("since") for wait in said.get("waiting") or []
                  if isinstance(wait, dict) and line.get("row") in (wait.get("rows") or [])}
    needs = [] if closed else [{"text": need["text"], "kind": need.get("kind"), "since": need.get("since"),
                                "waitingOn": "lead" if need.get("waitingOn") == "lead" else "operator",
                                **({"entry": need["entry"]} if type(need.get("entry")) is int else {})}
                               for need in said.get("needs") or []
                               if isinstance(need, dict) and isinstance(need.get("text"), str)
                               and line.get("row") in (need.get("rows") or []) and need.get("kind") != program_state.SHIP_KIND]
    release = line.get("release") if isinstance(line.get("release"), dict) else None
    kept = {"found": dict(line["found"]), "state": state, "marks": marks, "stops": list(line.get("stops") or [0, 0]),
            "waitingOn": whom(parties), "release": dict(release) if release else None}
    read = {"row": row, "state": state, "marks": [dict(mark) for mark in marks], "stops": kept["stops"],
            "needs": needs, "waits": [{"party": who, "since": held_since.get(who)} for who in parties],
            "waitingOn": parties, "release": kept["release"]}
    return kept, read


def sheet_line(read: dict, delivered: bool) -> dict:
    """What a line takes from the state sheet's reading of it: its state, health marks, stops (a delivered line's
    alone) and the parties it waits on."""
    return {"state": read["state"], "marks": [dict(mark) for mark in read["marks"]],
            "stops": read["stops"] if delivered else None, "waitingOn": whom(read["waitingOn"])}


def attention(sheet: list[dict]) -> dict:
    """The program's closed count and attention list from the sheet's lines, each word cut to what the contract
    holds."""
    found = program_state.attention(sheet)
    return {"closed": program_state.closed_count(sheet),
            "attention": {"needs": [{"rows": need["rows"], "text": sheet_words(need["text"], MAX_TEXT) or "",
                                     "kind": sheet_words(need["kind"], MAX_KIND),
                                     "since": sheet_words(need["since"], MAX_SINCE),
                                     "waitingOn": "lead" if need.get("waitingOn") == "lead" else "operator",
                                     **({"entry": need["entry"]} if type(need.get("entry")) is int else {})}
                                    for need in found["needs"]
                                    if sheet_words(need["text"], MAX_TEXT)],
                          "waiting": [{"party": party, "rows": row["rows"], "since": sheet_words(row["since"], MAX_SINCE)}
                                      for row in found["waiting"] if (party := sheet_words(row["party"], MAX_WHO))]}}


def sheet_words(value: object, limit: int) -> str | None:
    """A line's words from the state sheet, one line of at most `limit` characters; None when it says nothing."""
    return short(value, limit) or None if isinstance(value, str) and value.strip() else None


def whom(values: object) -> list[str] | None:
    """Whom a line waits on, each once and at most MAX_WAITING of them, as the sheet names them; None for none."""
    said = []
    for value in values if isinstance(values, list) else []:
        word = sheet_words(value, MAX_WHO)
        if word and word not in said:
            said.append(word)
    return said[:MAX_WAITING] or None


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
    program = _keys(doc["program"], "$.program", ("name", "plan", "folder", "default", "state", "headline", "note"),
                    ("repository", "closed", "attention", "membership", "ready"))
    _text(program["name"], "$.program.name", 200)
    _text(program["plan"], "$.program.plan", 600)
    _text(program["folder"], "$.program.folder", 200)
    _text(program["default"], "$.program.default", 255)
    _need(program["state"] in program_state.PROGRAM_STATES, "$.program.state",
          f"must be one of {', '.join(program_state.PROGRAM_STATES)}")
    _text(program["headline"], "$.program.headline", MAX_TEXT)
    _need(program["note"] is None or isinstance(program["note"], str) and 0 < len(program["note"]) <= MAX_TEXT,
          "$.program.note", "must be null or a non-empty string")
    _need(program.get("repository") is None or isinstance(program["repository"], str)
          and bool(re.fullmatch(REPOSITORY, program["repository"])), "$.program.repository",
          "must be null or a repository's name")
    lines = doc["lines"]
    _need(isinstance(lines, list) and len(lines) <= MAX_LINES, "$.lines", f"must be a list of at most {MAX_LINES}")
    rows, keys = set(), set()
    for i, line in enumerate(lines):
        where = f"$.lines[{i}]"
        _keys(line, where, ("row", "key", "title", "plan", "scope", "dependsOn", "cutFrom", "member", "found", "state",
                            "stops", "release", "from", "dashed"),
              ("planFile", "reviewAligned", "repository", "hosted", "group", "waitingOn", "marks", "flags", "asks",
               "listed", "followUp"))
        _need("listed" not in line or line["listed"] is False, f"{where}.listed",
              "is false on a line no Epics row names, and absent otherwise")
        listed = "listed" not in line
        repository, page = line.get("repository"), line.get("hosted")
        _need(repository is None or isinstance(repository, str) and bool(re.fullmatch(REPOSITORY, repository)),
              f"{where}.repository", "must be null or a repository's name")
        _need(page is None or isinstance(page, str) and len(page) <= 2048 and bool(HOSTED_PAGE.match(page)),
              f"{where}.hosted", "must be null or a hosted delivery page")
        _need(page is None or repository is not None, f"{where}.hosted",
              "only a member from another repository links its hosted page")
        _need(line.get("group") is None or isinstance(line["group"], str) and 0 < len(line["group"]) <= MAX_GROUP
              and line["group"].strip() == line["group"], f"{where}.group", "must be null or a group's name")
        waits = line.get("waitingOn")
        _need(waits is None or isinstance(waits, list) and 0 < len(waits) <= MAX_WAITING and all(
            isinstance(who, str) and 0 < len(who) <= MAX_WHO for who in waits) and len(set(waits)) == len(waits),
              f"{where}.waitingOn", "must be null or whom it waits on, each once")
        states = program_state.STATES + program_state.LEGACY_STATES
        _need(line["state"] in states, f"{where}.state", f"must be one of {', '.join(states)}")
        _need(line.get("waitingOn") is None or line["state"] != "On main", f"{where}.waitingOn",
              "a line on main waits on nobody")
        if "followUp" in line:
            _follow_up(line["followUp"], line["state"], f"{where}.followUp")
        marks = line.get("marks")
        _need(marks is None or isinstance(marks, list) and all(
            isinstance(mark, dict) and mark.get("kind") in program_state.MARKS
            and set(mark) <= ({"kind", "since", "why"} if mark.get("kind") == "page" else
                              {"kind", "why"} if mark.get("kind") in SAID_MARKS else {"kind", "since"})
            and (mark.get("since") is None and "since" not in mark or isinstance(mark.get("since"), str)
                 and 0 < len(mark["since"]) <= MAX_SINCE)
            and ("why" not in mark or isinstance(mark["why"], str) and 0 < len(mark["why"]) <= (
                MAX_TEXT if mark.get("kind") in SAID_MARKS else MAX_KIND))
            and (mark.get("kind") not in SAID_MARKS or "why" in mark)
            for mark in marks)
              and [mark["kind"] for mark in marks] == sorted({mark["kind"] for mark in marks},
                                                             key=program_state.MARKS.index),
              f"{where}.marks", f"must list marks from {', '.join(program_state.MARKS[:-1])} and "
                                f"{program_state.MARKS[-1]}, each once, in that order")
        kinds = [mark["kind"] for mark in marks or []]
        _need(("unlisted" in kinds) is not listed, f"{where}.marks",
              "a line no Epics row names is unlisted, and only such a line")
        kinds = [kind for kind in kinds if kind != "unlisted"]
        _need(not kinds or line["state"] in program_state.RUNNING_STATES and "unfound" not in kinds
              or line["state"] in PLAN_STATES and kinds in (["stale"], ["unfound"])
              or line["state"] in program_state.CLOSED_STATES and kinds == ["page"],
              f"{where}.marks", "only a running line carries health marks, but for a plan-side line whose record "
              "can't be read, stale, a plan-side member not seen yet, unfound, and a closed line whose final cut "
              "isn't published, page")
        # What an earlier build wrote beside a line's state, read and never written.
        flags = line.get("flags")
        _need(flags is None or isinstance(flags, list) and all(flag in program_state.LEGACY_FLAGS for flag in flags)
              and len(set(flags)) == len(flags), f"{where}.flags",
              "must list flags from Needs you, Waiting, Quiet and Out of date, each once")
        _need(line.get("asks") is None or isinstance(line["asks"], str) and 0 < len(line["asks"]) <= MAX_TEXT,
              f"{where}.asks", "must be null or what the line needs")
        _need(line["from"] is None or isinstance(line["from"], int) and not isinstance(line["from"], bool)
              and line["from"] != line["row"], f"{where}.from", "must be null or another line's row")
        _need(isinstance(line["dashed"], bool), f"{where}.dashed", "must be a boolean")
        stops = line["stops"]
        _need(stops is None or isinstance(stops, list) and len(stops) == 2 and all(
            isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in stops) and stops[0] <= stops[1],
              f"{where}.stops", "must be null or [done, planned]")
        release = line["release"]
        if release is not None:
            _keys(release, f"{where}.release", ("state", "branch", "waiting"))
            _need(release["state"] in (None, "On main", "In QA"), f"{where}.release.state",
                  "must be null, On main or In QA")
            _need(release["branch"] is None if release["state"] != "In QA" else
                  isinstance(release["branch"], str) and 0 < len(release["branch"]) <= 255,
                  f"{where}.release.branch", "names the dev-alt branch of an In QA release, and is null otherwise")
            _need(isinstance(release["waiting"], bool), f"{where}.release.waiting", "must be a boolean")
        if line["state"] in ("On main", "In QA"):
            _need(release is not None, f"{where}.release", "an On main or In QA line holds the release that says so")
            _need(release["state"] == line["state"], f"{where}.release.state", "must be the line's state")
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
        if found["source"] in ("record", "archive", "hosted", "preview"):
            _keys(found, f"{where}.found", ("source", "path"))
            _text(found["path"], f"{where}.found.path", 4096)
        elif found["source"] == "card":
            _keys(found, f"{where}.found", ("source", "phase", "page"), ("path",))
            _need(found["phase"] in CARD_PHASES, f"{where}.found.phase", f"must be one of {', '.join(CARD_PHASES)}")
            _need(found["page"] is None or isinstance(found["page"], str) and len(found["page"]) <= 2048
                  and bool(HOSTED_PAGE.match(found["page"])), f"{where}.found.page", "must be null or a hosted page")
            if "path" in found:
                _text(found["path"], f"{where}.found.path", 4096)
        else:
            _keys(found, f"{where}.found", ("source",))
        _need("unfound" not in kinds or found["source"] == "none" and line["member"] is True, f"{where}.marks",
              "only a member found nowhere is unfound")
        if line["key"] is None and listed:
            _need(line["plan"] is None and line["member"] is False and found["source"] == "none"
                  and line.get("state") == "Proposed" and "planFile" not in line and "reviewAligned" not in line
                  and stops is None and release is None and page is None, where,
                  "a row without a key is a Proposed line, no member, with no plan, release or hosted page")
            continue
        if line["key"] is not None:
            _need(isinstance(line["key"], str) and bool(KEY.match(line["key"])) and line["key"] not in keys,
                  f"{where}.key", "must be null or an issue key, unique among lines")
            keys.add(line["key"])
        _need(line["member"] is True, f"{where}.member", "a keyed line, or one no row names, is a member")
        _need(isinstance(line.get("planFile"), bool) and isinstance(line.get("reviewAligned"), bool), where,
              "a member says whether its plan file exists and whether its review record is aligned")
        if repository is not None and line["plan"] is None:  # a member from another repository
            _need(found["source"] in ("hosted", "card", "plan", "none"), f"{where}.found",
                  "a member from another repository is found by its card, on its hosted page, or not at all")
            _need(found["source"] != "hosted" or page is not None, f"{where}.found",
                  "a hosted copy needs the hosted page it was read from")
            _need(line["reviewAligned"] is False, f"{where}.reviewAligned",
                  "no review record is read from another repository")
        elif line["plan"] is None:  # a row that names its key but links no plan
            _need(listed and line["state"] == "Proposed" and found["source"] == "none" and kinds == ["unfound"]
                  and line["planFile"] is False and line["reviewAligned"] is False and page is None, where,
                  "a row naming its key but linking no plan is a Proposed member, unfound")
        else:
            _text(line["plan"], f"{where}.plan", 600)
            _need(not listed or posixpath.dirname(line["plan"]) == posixpath.dirname(program["plan"]),
                  f"{where}.plan", "must sit in the program plan's folder, or the line names its repository")
            _need(found["source"] != "hosted" and page is None, f"{where}.found",
                  "only a member from another repository is found on a hosted page")
        held = delivered(found)
        _need((line["state"] in DELIVERED_STATES) == held and (stops is not None) == held, f"{where}.state",
              "a record, an archive, a hosted copy or a card decides the state of its line, which alone counts stops")
        if not held:
            _need(line["state"] == plan_state(line["planFile"] or planning(found), line["reviewAligned"]),
                  f"{where}.state", "must follow from the plan file, a preview or planning card, and its review record")
        _need(not (found["source"] == "plan" and not line["planFile"]), f"{where}.found",
              "a plan source needs the plan file")
    for i, line in enumerate(lines):
        _need(all(n in rows for n in line["dependsOn"]), f"$.lines[{i}].dependsOn", "must name rows among the lines")
        _need(line["from"] is None or line["from"] in rows, f"$.lines[{i}].from", "must name a row among the lines")
    closed = program.get("closed")
    _need(closed is None or closed == [sum(1 for line in lines if line["state"] in program_state.CLOSED_STATES),
                                       len(lines)], "$.program.closed", "must be [closed lines, lines]")
    if "attention" in program:
        _attention(program["attention"], rows)
    if "membership" in program:
        _membership(program["membership"], lines)
    if "ready" in program:
        _ready(program["ready"])
    warnings = doc["warnings"]
    _need(isinstance(warnings, list) and len(warnings) <= MAX_WARNINGS, "$.warnings",
          f"must be a list of at most {MAX_WARNINGS}")
    for i, warning in enumerate(warnings):
        _text(warning, f"$.warnings[{i}]", MAX_TEXT)
    size = len((json.dumps(doc, indent=2) + "\n").encode("utf-8"))
    _need(size <= PROGRAM_LIMIT_BYTES, "$", f"holds {size} bytes, over the 1 MiB a program document may hold")
    return doc


def _follow_up(value: object, state: str, where: str) -> None:
    """A closed line's follow-up: its key, how many of its pull requests merged of how many, and its state."""
    _need(state in program_state.CLOSED_STATES, where, "only a closed line names its follow-up")
    follow = _keys(value, where, ("key", "merged", "total", "state"))
    _need(isinstance(follow["key"], str) and bool(KEY.match(follow["key"])), f"{where}.key", "must be an issue key")
    total = follow["total"]
    _need(type(total) is int and 0 < total <= MAX_FOLLOW_UP, f"{where}.total",
          f"must count its pull requests, at most {MAX_FOLLOW_UP}")
    _need(type(follow["merged"]) is int and 0 <= follow["merged"] <= total, f"{where}.merged",
          "must count those merged, of its total")
    _need(follow["state"] in program_state.FOLLOW_UP_STATES and (follow["state"] == "merged") == (
        follow["merged"] == total and follow["state"] != "stopped"), f"{where}.state",
          "must be waiting, merged once every one merged, or stopped")


def _rows_named(value: object, where: str, rows: set) -> None:
    _need(isinstance(value, list) and 0 < len(value) <= MAX_LINES and len(set(value)) == len(value) and all(
        isinstance(n, int) and not isinstance(n, bool) and n in rows for n in value), where,
          "must name rows among the lines, each once")


def _since(value: object, where: str) -> None:
    _need(value is None or isinstance(value, str) and 0 < len(value) <= MAX_SINCE, where, "must be null or a time")


def _membership(value: object, lines: list[dict]) -> None:
    """The program's membership: counts that agree with its lines' marks, the reads that failed, and the earliest
    evidence a running line was read from; complete only with nothing unlisted, unfound or stale and no problem."""
    where = "$.program.membership"
    held = _keys(value, where, ("complete", "listed", "unlisted", "unfound", "stale", "problems", "oldest"))
    kinds = [[mark.get("kind") for mark in line.get("marks") or []] for line in lines if line["member"]]
    counts = {"listed": sum(1 for line in lines if line["member"] and "listed" not in line),
              **{kind: sum(1 for marks in kinds if kind in marks) for kind in ("unlisted", "unfound", "stale")}}
    for name, count in counts.items():
        _need(held[name] == count and type(held[name]) is int, f"{where}.{name}",
              f"must count the member lines that are {name}")
    problems = held["problems"]
    _need(isinstance(problems, list) and len(problems) <= MAX_WARNINGS, f"{where}.problems",
          f"must be a list of at most {MAX_WARNINGS}")
    for i, problem in enumerate(problems):
        at = f"{where}.problems[{i}]"
        _keys(problem, at, ("cause",), ("key", "plan"))
        _text(problem["cause"], f"{at}.cause", MAX_TEXT)
        _need("key" not in problem or isinstance(problem["key"], str) and bool(KEY.match(problem["key"])),
              f"{at}.key", "must be an issue key")
        if "plan" in problem:
            _text(problem["plan"], f"{at}.plan", 600)
    _need(held["complete"] is (not any(counts[name] for name in ("unlisted", "unfound", "stale")) and not problems),
          f"{where}.complete", "is true only with no unlisted, unfound or stale line and no problem")
    _need(held["oldest"] is None or isinstance(held["oldest"], str) and bool(TIMESTAMP.match(held["oldest"])),
          f"{where}.oldest", "must be null or a UTC timestamp")


def _ready(value: object) -> None:
    """The program's readiness for release: what program-ready found, as program_state.readiness reads it."""
    where = "$.program.ready"
    ready = _keys(value, where, ("state", "base", "default", "behind", "at", "items", "resolved"))
    state = ready["state"]
    _need(state in program_state.READY_STATES, f"{where}.state",
          f"must be one of {', '.join(program_state.READY_STATES)}")
    for name in ("base", "default"):
        _need(ready[name] is None if state == "unchecked" else isinstance(ready[name], str) and 0 < len(ready[name]) <= 255,
              f"{where}.{name}", "must be a branch's name, and null only when unchecked")
    _need(ready["behind"] is None or type(ready["behind"]) is int and ready["behind"] >= 0, f"{where}.behind",
          "must be null or a count of commits")
    _need(ready["at"] is None or isinstance(ready["at"], str) and bool(TIMESTAMP.match(ready["at"])), f"{where}.at",
          "must be null or a UTC timestamp")
    items, resolved = ready["items"], ready["resolved"]
    _need(isinstance(items, list) and len(items) <= program_state.READY_ITEMS, f"{where}.items",
          f"must be a list of at most {program_state.READY_ITEMS}")
    for i, item in enumerate(items):
        at = f"{where}.items[{i}]"
        _keys(item, at, ("kind", "name", "why"))
        _need(item["kind"] in ("conflict", "build", "suite"), f"{at}.kind", "must be conflict, build or suite")
        _text(item["name"], f"{at}.name", program_state.READY_WORDS)
        _need(item["why"] is None or isinstance(item["why"], str) and 0 < len(item["why"]) <= program_state.READY_WORDS,
              f"{at}.why", "must be null or a non-empty string")
    _need(isinstance(resolved, list) and len(resolved) <= program_state.READY_ITEMS, f"{where}.resolved",
          f"must be a list of at most {program_state.READY_ITEMS}")
    for i, path in enumerate(resolved):
        _text(path, f"{where}.resolved[{i}]", program_state.READY_WORDS)
    _need((state == "ready") <= (not items) and (state == "failing") <= bool(items), f"{where}.items",
          "are empty when ready, and name what failed when failing")
    _need(state != "unchecked" or (not items and not resolved and ready["behind"] is None and ready["at"] is None),
          where, "holds nothing more when unchecked")


def _attention(value: object, rows: set) -> None:
    """The program's attention list: the operator's needs, then the named parties lines wait on."""
    attention = _keys(value, "$.program.attention", ("needs", "waiting"))
    needs, waiting = attention["needs"], attention["waiting"]
    limit = program_state.MAX_ATTENTION
    _need(isinstance(needs, list) and len(needs) <= limit, "$.program.attention.needs",
          f"must be a list of at most {limit}")
    for i, need in enumerate(needs):
        where = f"$.program.attention.needs[{i}]"
        _keys(need, where, ("rows", "text", "kind", "since"), ("waitingOn", "entry"))
        _need("entry" not in need or type(need["entry"]) is int and need["entry"] > 0, f"{where}.entry",
              "must be the journal entry the need came from")
        _need(need.get("waitingOn", "operator") in ("lead", "operator"), f"{where}.waitingOn",
              "must be the lead or the operator")
        _rows_named(need["rows"], f"{where}.rows", rows)
        _text(need["text"], f"{where}.text", MAX_TEXT)
        _need(need["kind"] is None or isinstance(need["kind"], str) and 0 < len(need["kind"]) <= MAX_KIND,
              f"{where}.kind", "must be null or the item's kind")
        _since(need["since"], f"{where}.since")
    _need(isinstance(waiting, list) and len(waiting) <= limit, "$.program.attention.waiting",
          f"must be a list of at most {limit}")
    parties = set()
    for i, row in enumerate(waiting):
        where = f"$.program.attention.waiting[{i}]"
        _keys(row, where, ("party", "rows", "since"))
        _text(row["party"], f"{where}.party", MAX_WHO)
        _need(row["party"] not in parties, f"{where}.party", "names a party once")
        parties.add(row["party"])
        _rows_named(row["rows"], f"{where}.rows", rows)
        _since(row["since"], f"{where}.since")


MEMBERS_SPEC = "program-members/1"
MEMBERS_SECONDS = 600


def current_members(root: str | Path, plan: str | Path) -> dict:
    """The program's members as its hub reads them now: {complete, members, problems}, each member {key, plan, slug,
    stage, revision, source, marks}. A fresh read on every call, with no cache: this release's `run_delivery.py
    program-members --plan PLAN` run in `root`, which builds the hub's document as program-view does, fetching cards,
    without writing the hub's folder or publishing. A read that fails gives {complete: false, members: [], problems:
    [{cause}]} and never raises."""
    script = Path(__file__).resolve().parents[2] / "run-delivery/scripts/run_delivery.py"
    try:
        done = subprocess.run([sys.executable, "-B", str(script), "program-members", "--plan", str(plan)], cwd=str(root),
                              capture_output=True, text=True, timeout=MEMBERS_SECONDS, stdin=subprocess.DEVNULL)
        said = json.loads(done.stdout[done.stdout.index("{"):])
        if not isinstance(said, dict) or said.get("spec") != MEMBERS_SPEC or not isinstance(said.get("members"), list) \
                or not isinstance(said.get("problems"), list) or not isinstance(said.get("complete"), bool):
            raise ValueError(f"program-members answered no {MEMBERS_SPEC} document (exit {done.returncode})")
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as error:
        return {"complete": False, "members": [],
                "problems": [{"cause": f"{type(error).__name__}: {' '.join(str(error).split())[:400]}"}]}
    return {"complete": said["complete"] and not said["problems"], "members": said["members"],
            "problems": said["problems"]}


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
