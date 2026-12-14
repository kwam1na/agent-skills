#!/usr/bin/env python3
"""A program's state sheet: each line's state and flags, which line it branches off, and the program's state.

Pure over what program.py finds for each member, what its record or archive holds (`record_facts`), and each member's
release from its ship pull requests: `{"state": "On main" | "In QA" | None, "branch": ..., "waiting": bool}`, where
`waiting` is an open ship pull request. The clock is passed in. Stacking reads the program plan's `Cut from` column and
asks git one question through `check`; `git_check` answers it from a repository's remote branches.

Standard library only.
"""

from __future__ import annotations

import datetime
import json
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path


# A line's state, the first that holds.
STATES = ("Running", "On main", "In QA", "Ended", "Closed", "Ready", "Planning", "Proposed")
PLAN_STATES = ("Ready", "Planning", "Proposed")
FLAGS = ("Needs you", "Waiting", "Quiet", "Out of date")
PROGRAM_STATES = ("Needs you", "Underway", "Releasing", "Drafting", "Complete")
QUIET_SECONDS = 6 * 3600
OUT_OF_DATE_SECONDS = 3600
# Queue stages whose candidate is still with a reviewer or a pipeline.
IN_FLIGHT = ("queued", "syncing", "synced", "checking", "checked", "merging")


def parse_time(value: object) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


def latest(values: Iterable[object]) -> str | None:
    """The latest of the timestamps given, as written; None when none parses."""
    best: tuple[datetime.datetime, str] | None = None
    for value in values:
        parsed = parse_time(value)
        if parsed is not None and (best is None or parsed > best[0]):
            best = (parsed, value)  # type: ignore[assignment]
    return best[1] if best else None


# -- what a record holds -------------------------------------------------------------------------------------------

def need_words(item: dict) -> str:
    """How a "Needs you" item is said in a headline: the supervisor's own headline for it when it words one, since
    the item's text is written for a row and repeats what waits on it; its text otherwise."""
    said = item.get("said")
    headline = said.get("headline") if isinstance(said, dict) else None
    return headline.strip() if isinstance(headline, str) and headline.strip() else item["text"]


def record_facts(state: dict, journal: Iterable[dict], needs: dict | None, *, live: bool) -> dict:
    """What the sheet reads from a member's record (`live`) or its archived or hosted copy: whether it closed, whether
    every finish line is met, its "Needs you" items, its last journal entry, when anything was last heard from it, its
    stops (stories done of planned), whether a candidate sits with a reviewer or a pipeline, whom its lanes are held
    on (`waitingOn`), and its integration branch."""
    state = state if isinstance(state, dict) else {}
    entries = [entry for entry in journal if isinstance(entry, dict)]
    closed = any(entry.get("kind") == "delivery.closed" for entry in entries)
    finish = [line for line in state.get("finish") or [] if isinstance(line, dict)]
    last_entry = latest(entry.get("at") for entry in entries)
    items = []
    if isinstance(needs, dict) and needs.get("running") is not False:
        items = [need_words(item) for item in needs.get("items") or []
                 if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]
    heard = latest([last_entry, needs.get("at") if isinstance(needs, dict) else None])
    planned = [entry for entry in state.get("planned") or [] if isinstance(entry, dict)]
    queue = [entry for entry in state.get("queue") or [] if isinstance(entry, dict)]
    # A story leaves the planned list when it is handed to the queue, so its stops are the stories in either, less a
    # candidate the queue stopped; done are the settled ones and the merged ones.
    total = {entry.get("subject") for entry in planned} | {
        entry.get("subject") for entry in queue if entry.get("stage") != "stopped"}
    done = {entry.get("subject") for entry in planned if entry.get("stage") == "settled"} | {
        entry.get("subject") for entry in queue if entry.get("stage") == "merged"}
    queued = any(entry.get("stage") in IN_FLIGHT and not entry.get("pending") for entry in queue)
    integration = ((state.get("meta") or {}).get("integration") or {}).get("base")
    return {"live": live, "closed": closed, "finishMet": all(line.get("met") is True for line in finish),
            "needsYou": items, "lastEntry": last_entry, "lastHeard": heard,
            "stops": [len(done & total), len(total)], "queued": queued,
            "waitingOn": [] if closed else held_on(state, total),
            "integration": integration if isinstance(integration, str) and integration else None}


def held_on(state: dict, subjects: set) -> list[str]:
    """Whom the delivery's held lanes wait on, each once, in lane order: a lane blocked, or waiting on someone that
    isn't one of the delivery's own stories, as its record says (`waitingOn`), "a blocker" for a blocked lane that
    names nobody. A lane waiting on another story is the plan's order, not a hold."""
    found: list[str] = []
    for lane in state.get("lanes") or []:
        if not isinstance(lane, dict) or lane.get("state") not in ("blocked", "waiting"):
            continue
        who = lane.get("waitingOn")
        who = " ".join(who.split()) if isinstance(who, str) and who.strip() else None
        if who is None and lane.get("state") == "blocked":
            who = "a blocker"
        if who is not None and who not in subjects and who not in found:
            found.append(who)
    return found


NEEDS_FILE = "needs-you.json"


def folder_facts(folder: Path, *, live: bool) -> dict | None:
    """`record_facts` for the record (`live`) or archived copy in `folder`: its state.json, its journal.jsonl (lines
    that aren't JSON are skipped) and its "Needs you" list. None when its state.json can't be read as JSON."""
    folder = Path(folder)
    try:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    journal = []
    try:
        lines = (folder / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
    for text in lines:
        try:
            journal.append(json.loads(text))
        except (ValueError, RecursionError):
            continue
    try:
        needs = json.loads((folder / NEEDS_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        needs = None
    return record_facts(state, journal, needs, live=live)


# -- a line --------------------------------------------------------------------------------------------------------

def line_state(plan_state: str, facts: dict | None, release: dict | None) -> str:
    """The line's state, the first that holds: Running (a record that hasn't closed), On main, In QA, Ended (closed
    without every finish line met), Closed, then the plan-side state V26-4067 decided (Ready, Planning, Proposed).
    An archived copy that never closed is a delivery still running on another machine, so Running too."""
    if facts is None:
        return plan_state
    if not facts.get("closed"):
        return "Running"
    released = (release or {}).get("state")
    if released in ("On main", "In QA"):
        return released
    return "Closed" if facts.get("finishMet") else "Ended"


def line_flags(state: str, facts: dict | None, release: dict | None, now: datetime.datetime) -> list[str]:
    """Needs you (its list isn't empty), Waiting (an open ship pull request, a candidate with a reviewer or a
    pipeline, or a held lane), Quiet (Running, no journal entry for 6 hours) and Out of date (Running, nothing new heard
    for over an hour), in that order."""
    facts = facts or {}
    flags = []
    if facts.get("needsYou"):
        flags.append("Needs you")
    if (release or {}).get("waiting") or facts.get("queued") or facts.get("waitingOn"):
        flags.append("Waiting")
    if state == "Running":
        last = parse_time(facts.get("lastEntry"))
        if last is not None and (now - last).total_seconds() > QUIET_SECONDS:
            flags.append("Quiet")
        heard = parse_time(facts.get("lastHeard"))
        if heard is None or (now - heard).total_seconds() > OUT_OF_DATE_SECONDS:
            flags.append("Out of date")
    return flags


def waiting_on(facts: dict | None, release: dict | None) -> list[str]:
    """Whom a line flagged Waiting waits on, as recorded: whom its record's lanes are held on, else its open ship pull
    request. A candidate with a reviewer or a pipeline flags the line Waiting and names no one: it is in review."""
    facts = facts or {}
    if facts.get("waitingOn"):
        return list(facts["waitingOn"])
    return ["its ship pull request"] if (release or {}).get("waiting") else []


def line(row: int, plan_state: str, facts: dict | None, release: dict | None, now: datetime.datetime) -> dict:
    """One line as the program sheet reads it, with who it waits on and the first thing it needs you for."""
    state = line_state(plan_state, facts, release)
    flags = line_flags(state, facts, release, now)
    needs = list((facts or {}).get("needsYou") or [])
    return {"row": row, "state": state, "flags": flags,
            "stops": list((facts or {}).get("stops") or [0, 0]), "needsYou": needs,
            "release": dict(release) if release and release.get("state") else None,
            "waitingOn": waiting_on(facts, release) if "Waiting" in flags else [],
            "asks": needs[0] if needs else None}


# -- the program -----------------------------------------------------------------------------------------------------

def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _rows(rows: list[int]) -> str:
    said = [str(n) for n in rows]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def program_state(lines: list[dict]) -> dict:
    """The program's state and headline, the first that holds, from its lines in table order, and the note Out of
    date adds beneath it."""
    stale = [entry["row"] for entry in lines if "Out of date" in entry["flags"]]
    note = None
    if stale:
        note = (f"Line {stale[0]} is out of date: nothing new from it for over an hour." if len(stale) == 1 else
                f"Lines {_rows(stale)} are out of date: nothing new from them for over an hour.")
    states = [entry["state"] for entry in lines]
    asking = next((entry for entry in lines if "Needs you" in entry["flags"]), None)
    if asking is not None:
        item = asking["needsYou"][0].strip().rstrip(".")
        return {"state": "Needs you", "headline": f"Line {asking['row']} needs you: {item}.", "note": note}
    running = [entry for entry in lines if entry["state"] == "Running"]
    if running:
        def along(entry: dict) -> tuple[float, int]:
            done, total = entry["stops"]
            return (done / total if total else 0.0, done)
        best = max(running, key=along)  # max keeps the first of equals: the earliest row
        done, total = best["stops"]
        return {"state": "Underway", "headline": f"Line {best['row']} is running: {done} of {total} stops.",
                "note": note}
    closed = sum(1 for state in states if state in ("Closed", "In QA", "On main", "Ended"))
    in_qa = states.count("In QA")
    if "Closed" in states or in_qa:
        return {"state": "Releasing", "headline": f"{_count(closed, 'line', 'lines')} closed; {in_qa} in QA.",
                "note": note}
    if not lines:
        return {"state": "Drafting", "headline": "No lines yet.", "note": note}
    unstarted = next((entry for entry in lines if entry["state"] in PLAN_STATES), None)
    if unstarted is not None:
        return {"state": "Drafting", "headline": f"Planning line {unstarted['row']}.", "note": note}
    ended = states.count("Ended")
    headline = f"Delivered: {_count(states.count('On main'), 'line', 'lines')} on main."
    return {"state": "Complete", "headline": headline + (f" {ended} ended." if ended else ""), "note": note}


# -- stacking ------------------------------------------------------------------------------------------------------

def branches_of(member: dict) -> Callable[[str], bool]:
    """Whether a branch name is one of the member's: its integration branch (recorded, or `integration-<KEY>`),
    `ship/<KEY>`, or `ship/<KEY>-…`."""
    key = member.get("key")
    own = {member.get("integration"), f"integration-{key}" if key else None} - {None}

    def names(branch: str) -> bool:
        return branch in own or bool(key) and (branch == f"ship/{key}" or branch.startswith(f"ship/{key}-"))
    return names


def stacking(members: list[dict], *, default: str,
             check: Callable[[str, str], bool | None]) -> tuple[dict[int, dict], list[str]]:
    """Which line each line branches off, and the warnings stacking raises.

    Each member is {row, key, cutFrom, dependsOn, state, integration}: `integration` is its integration branch, None
    while it has none. A line is drawn off the line whose branch its `Cut from` names, whatever the table order; an
    empty `Cut from`, or the default branch, draws it from the default branch. A `Cut from` naming no line's branch,
    the line's own, or one in a cycle, is drawn from the default branch with a warning. `check(cut, branch)` says
    whether the line's integration branch shares work with the branch its `Cut from` names (False: their merge-base is
    on the default branch; None: it can't tell); it is asked only while the parent isn't On main. A line with no
    integration branch yet is dashed, drawn from its `Cut from` when it has one (the default branch included), else
    from the last line its `Depends on` names; a line with an integration branch and no `Cut from` is drawn from the
    default branch whatever its `Depends on` says."""
    rows = {member["row"]: member for member in members}
    parent: dict[int, int | None] = {}
    warnings: list[str] = []
    for member in members:
        row, cut = member["row"], member.get("cutFrom")
        if not cut or cut == default:
            named = None
            if not cut and member.get("integration") is None:  # a Cut from naming the default branch is drawn so
                named = next((n for n in reversed(member.get("dependsOn") or []) if n in rows and n != row), None)
            parent[row] = named
            continue
        if branches_of(member)(cut):
            warnings.append(f"row {row}'s Cut from, {cut}, names its own branch, so it is drawn from {default}")
            parent[row] = None
            continue
        owner = next((other["row"] for other in members if other["row"] != row and branches_of(other)(cut)), None)
        if owner is None:
            warnings.append(f"row {row}'s Cut from, {cut}, names no line's branch and not {default}, so it is drawn "
                            f"from {default}")
        parent[row] = owner
    # A cycle: following parents from a row comes back to it. Every row on it is drawn from the default branch.
    cycles: list[list[int]] = []
    seen: set[int] = set()
    for start in parent:
        path, row = [], start
        while row is not None and row not in seen and row not in path:
            path.append(row)
            row = parent.get(row)
        if row is not None and row in path:
            cycle = sorted(path[path.index(row):])
            cycles.append(cycle)
        seen.update(path)
    for cycle in cycles:
        for row in cycle:
            parent[row] = None
        warnings.append(f"rows {_rows(cycle)} name each other's branches in Cut from, a cycle, so they are drawn from "
                        f"{default}")
    for member in members:
        row, owner, cut = member["row"], parent[member["row"]], member.get("cutFrom")
        branch = member.get("integration")
        if owner is None or not branch or not cut or rows[owner].get("state") == "On main":
            continue
        if check(cut, branch) is False:
            warnings.append(f"row {row} shares no work with {cut}, which its Cut from names: its integration branch "
                            f"was cut from {default}'s history, so check its Cut from")
    drawn = {member["row"]: {"from": parent[member["row"]], "dashed": member.get("integration") is None}
             for member in members}
    return drawn, warnings


def git_check(root: Path, remote: str, default: str) -> Callable[[str, str], bool | None]:
    """`check` for stacking, from the remote's branches as last fetched in the repository at `root`: True when the
    merge-base of `<remote>/<cut>` and `<remote>/<branch>` isn't reachable from `<remote>/<default>`, False when it
    is (or they share no history), None when a branch isn't there to ask."""
    def git(*argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *argv], cwd=root, capture_output=True, text=True, check=False)

    def ref(name: str) -> str | None:
        full = f"refs/remotes/{remote}/{name}"
        return full if git("rev-parse", "--verify", "--quiet", full).returncode == 0 else None

    def check(cut: str, branch: str) -> bool | None:
        cut_ref, branch_ref, default_ref = ref(cut), ref(branch), ref(default)
        if not (cut_ref and branch_ref and default_ref):
            return None
        base = git("merge-base", cut_ref, branch_ref)
        if base.returncode != 0 or not base.stdout.strip():
            return False
        return git("merge-base", "--is-ancestor", base.stdout.strip(), default_ref).returncode != 0
    return check
