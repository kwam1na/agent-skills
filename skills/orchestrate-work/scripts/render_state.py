#!/usr/bin/env python3
"""Render a delivery's validated state into its views, then publish it.

Run with ``python3 -B``. The state and journal are validated first; when
either is invalid nothing runs. A renderer is any argv that reads the
validated ``{state, journal, stats}`` document on stdin and writes one view on
stdout. A publisher is any argv that receives the same document and puts it
somewhere a view reads. The wrapper only reads the state: views are pure
functions of it, so one can be replaced without touching the state. The two
built-in views, markdown and static-page, run inside the wrapper instead of as
commands: they are held to the same view limit, and a timeoutSeconds given for
one is not used.

Exit codes: 0 when every renderer succeeded, 1 when a renderer failed, 2 when
the state, the journal or the configuration was refused. A failing publisher
is recorded in the result and never changes the exit code.

All input and output is byte-exact and independent of the platform: the
document reaches renderers and publishers as UTF-8, views are written as the
bytes a renderer produced, configuration is read as UTF-8, and the result on
stdout is ASCII JSON, so any console encoding can carry it.

Every command is bounded. Its output is read in chunks and at most
``VIEW_LIMIT_BYTES`` is kept; a renderer that writes more is recorded as
truncated and its view is not written. A command is finished when its process
exits, not when its output closes; afterwards its pipes get ``DRAIN_SECONDS``
to empty, so a child it left behind cannot hold the wrapper; a command can
therefore take up to its timeout plus ``DRAIN_SECONDS``. A renderer whose
stdout is still open then fails, because its view may be incomplete; a
publisher's output is not used, so the same does not fail it.

Each command runs in its own process group. One that outlives its timeout is
stopped together with its children, and so is every running command when the
wrapper is interrupted or terminated. Stopping is best-effort: a child that
leaves the group escapes it, a wrapper killed outright cannot stop anything,
and on Windows the children of a command that has already exited are no longer
reachable through it.

An interrupt, termination or hangup ends the wrapper non-zero and stops every
running command; it never reports an interrupted render as a success:

- from the script's first statement until its result is printed, it exits
  with 128 plus the signal number and an ``interrupted`` result;
- after the result is printed, the result stands but the exit code is still
  128 plus the signal number, or the signal itself ends the wrapper.

A signal the parent set to be ignored, as for a command started in the
background, stays ignored. A signal during the interpreter's own startup,
before this script's first statement runs, is outside the wrapper's reach.

Only the first signal unwinds the work; a second one, such as a repeated
interrupt, is recorded and never interrupts the stopping of commands.
"""

from __future__ import annotations

import signal
import sys

sys.dont_write_bytecode = True

# Run as the wrapper process, record a terminating signal from this point on,
# before the imports below, so a signal arriving while they load is never
# swallowed by Python's default handling. A signal the parent set to be
# ignored, such as an interrupt for a command started in the background, stays
# ignored. Nothing here changes for a caller that imports this module.
_received: list[int] = []
_ignored: set[int] = set()


def _record(number: int, frame: object) -> None:
    if not _received:
        _received.append(number)


if __name__ == "__main__":
    for _name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, _name):
            _number = getattr(signal, _name)
            if signal.getsignal(_number) is signal.SIG_IGN:
                _ignored.add(_number)
            else:
                signal.signal(_number, _record)
    import os as _os

    _step = _os.environ.get("ORCHESTRATE_RENDER_INTERRUPT_AT", "")
    if _step.startswith("loading:"):
        for _signal_name in _step.partition(":")[2].split(","):
            _os.kill(_os.getpid(), getattr(signal, _signal_name))

import argparse
import contextlib
import datetime
import html
import hmac
import http.server
import importlib.util
import ipaddress
import json
import os
import re
import secrets
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from delivery_state import (  # noqa: E402
    CHANGES_FILE, JOURNAL_FILE, OUTBOX_DIRECTORY, PUBLISHED_FILE, QUEUE_LOCK, RECOVERY_FILE,
    RECOVERY_QUARANTINE, STATE_FILE, STATE_LOCK, StateError,
    dumps, file_lock, load_schema, machine_reading, merge_slot_path, show, slot_holder, waited_on, waits,
)
import narrator  # noqa: E402


DEFAULT_RENDERERS = (
    {"id": "markdown", "builtin": "markdown", "output": "delivery.md"},
    {"id": "static-page", "builtin": "static-page", "output": "delivery.html"},
)
# The files the state tool and the runner own; no view may replace them.
RESERVED = (STATE_FILE, JOURNAL_FILE, CHANGES_FILE, STATE_LOCK, QUEUE_LOCK, PUBLISHED_FILE, OUTBOX_DIRECTORY,
            RECOVERY_FILE, RECOVERY_QUARANTINE)
DEFAULT_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 600
# How long the live server waits for the run inventory it reads once at start, when the binding gives no bound.
INVENTORY_TIMEOUT_SECONDS = 10
# What every live view is given on stdin while the state directory holds no record.
ABSENT_SPEC = "delivery-state-absent/1"
# Tells each view the live server renders, when the binding names liveRuns, whether the run store is being watched.
RUNS_FLAG = "DELIVERY_LIVE_RUNS"
# Gives the liveRuns renderer the plan previews this repository's live servers serve, as JSON: a list of at most
# PREVIEW_LIMIT {title?, plan, live, hosted?}, ``live`` the server's address, or empty while there is none.
PREVIEWS_FLAG = "DELIVERY_PLAN_PREVIEWS"
PREVIEW_FILE = "preview.json"
PREVIEW_LIMIT = 20
# The most of a preview's preview.json that is read, and of any one string taken from it.
PREVIEW_BYTES = 64 * 1024
PREVIEW_TEXT_LIMIT = 2000
# How much of a failing command's stderr the result keeps, in characters, and
# the bytes held to produce it.
ERROR_LIMIT = 500
ERROR_BYTES = ERROR_LIMIT * 4
# The most of one command's stdout the wrapper holds: one view's size.
VIEW_LIMIT_BYTES = 16 * 1024 * 1024
# How long a command's pipes may stay open after its process exits.
DRAIN_SECONDS = 2.0
CHUNK_BYTES = 64 * 1024


# The built-in markdown view. State text is shown as text: links, markup and
# raw HTML are neutralised. Only characters that can change what a CommonMark
# or GitHub-flavoured renderer shows are escaped, so the raw file stays readable.

# Anywhere in a value: escapes, code, emphasis, strikethrough, links, raw HTML,
# entities, tables and GitHub's math. Their presence also covers block quotes
# and tables at the start of a line.
_MARKDOWN_INLINE = frozenset("\\`*_~[]<>&|$")
# At the start of a value, which may start a line or a list item's content:
# headings and list markers, only when a space follows or the value ends there,
# since only then do they open a block.
_MARKDOWN_MARKER_START = frozenset("#-+")
_THEMATIC_DASHES = re.compile(r"-(?:[ \t]*-){2,}[ \t]*")


def _markdown_escape(text: str) -> str:
    out = []
    for index, character in enumerate(text):
        after = text[index + 1 : index + 2]
        if (
            character in _MARKDOWN_INLINE
            or (index == 0 and character in _MARKDOWN_MARKER_START and _opens_block(text, _run(text, character)))
            # A value of dashes alone would be a thematic break on its own line.
            or (index == 0 and character == "-" and _THEMATIC_DASHES.fullmatch(text) is not None)
            # An image opener; its bracket is escaped too.
            or (character == "!" and after == "[")
            # GitHub's bare autolinks: a scheme's "://", "www." and e-mail.
            or (character == ":" and after == "/")
            or (character == "." and text[max(0, index - 3) : index].lower() == "www")
            or character == "@"
        ):
            out.append("\\" + character)
        else:
            out.append(character)
    escaped = "".join(out)
    # An ordered-list marker: digits and "." or ")" at the start.
    digits = len(text) - len(text.lstrip("0123456789"))
    if 0 < digits and text[digits : digits + 1] in {".", ")"} and _opens_block(text, digits + 1):
        escaped = text[:digits] + "\\" + escaped[digits:]
    # A trailing run of "#" after a space would close a heading and vanish.
    run = len(escaped) - len(escaped.rstrip("#"))
    if run and (run == len(escaped) or escaped[-run - 1] in " \t"):
        escaped = escaped[:-run] + "\\" + escaped[-run:]
    return escaped


def _run(text: str, character: str) -> int:
    """The length of a heading's "#" run; other markers are one character."""
    return len(text) - len(text.lstrip("#")) if character == "#" else 1


def _opens_block(text: str, index: int) -> bool:
    """A block marker ending before ``index`` is followed by space or nothing.

    Any Unicode space or format character counts: some renderers accept one.
    """
    return (
        index >= len(text)
        or text[index].isspace()
        or unicodedata.category(text[index]) in {"Zs", "Cf"}
    )


def _markdown_text(value: object) -> str:
    """One inert line of Markdown for a state value."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    # A line break in state text cannot start a new block; leading space
    # cannot open an indented code block.
    flat = "".join(
        " " if unicodedata.category(character) in {"Cc", "Zl", "Zp"} else character for character in raw
    ).strip()
    return _markdown_escape(flat) or "none"


def _markdown_number(value: object) -> str:
    """A record's own number, written so no renderer renumbers it as a list."""
    return f"{_markdown_text(value)}\\."


def _planned_words(item: dict) -> str:
    """Where planned work stands: a story settled with no change is closed, and one handed off so waits for the lead."""
    if item.get("stage") == "settled":
        return "closed, no change needed"
    if isinstance(item.get("noChange"), dict):
        return "handed off, no change needed, waiting for the lead"
    return str(item.get("stage"))


def _no_change_text(no_change: dict) -> str:
    return f"Evidence, run at base {str(no_change.get('baseHead', ''))[:10]}: {no_change.get('evidence', '')}"


def _markdown_section(title: str, rows: list[str], empty: str) -> list[str]:
    return [f"## {title}", "", *(rows or [empty]), ""]


def _duration(seconds: object) -> str:
    """A stat's duration for people; the page's program writes it the same way."""
    if not isinstance(seconds, int) or isinstance(seconds, bool):
        return "unknown"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    if seconds < 86400:
        return f"{seconds // 3600}h {seconds // 60 % 60:02d}m"
    return f"{seconds // 86400}d {seconds // 3600 % 24:02d}h"


def _elapsed(start: object, end: object) -> int | None:
    """Whole seconds between two record timestamps, or None when either is missing."""
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    # Whole seconds of each timestamp, as the page counts them.
    moments = [datetime.datetime.strptime(text.rstrip("Z").partition(".")[0], "%Y-%m-%dT%H:%M:%S") for text in (start, end)]
    return max(0, int((moments[1] - moments[0]).total_seconds()))


# A check's title is cut short past a line's worth; the page's program cuts at the same length.
TITLE_SHOWN = 80


def _check_name(title: object, name: object) -> str:
    """A check's readable title, cut short, or its id when it has none."""
    if isinstance(title, str) and title:
        return title if len(title) <= TITLE_SHOWN else title[:TITLE_SHOWN - 1] + "…"
    return str(name)


def _step_text(step: dict, as_of: str) -> str:
    """A check step with its timing, as of the record's last write; the page counts on from its own clock."""
    text = f"{_check_name(step.get('title'), step['label'])}: {step['state']}"
    if step["state"] == "reused" and "reusedFrom" in step:
        return text + f" · reused from the lane's run at {step['reusedFrom']}"
    if "finishedAt" in step and "startedAt" in step:
        return text + f" · took {_duration(_elapsed(step['startedAt'], step['finishedAt']))}"
    if step["state"] == "running" and "startedAt" in step:
        elapsed = _elapsed(step["startedAt"], as_of)
        expected = step.get("expectedSeconds")
        if not isinstance(expected, int):
            return text + f" · {_duration(elapsed)}, no expected time yet"
        over = ", over the expected time" if elapsed is not None and elapsed > expected else ""
        return text + f" · {_duration(elapsed)} of an expected {_duration(expected)}{over}"
    return text


def _check_text(check: dict) -> str:
    """A queue row's check with its failing tests and log; the page's program writes the same line."""
    text = f"{_check_name(check.get('title'), check['id'])}: {check['state']}"
    if check["state"] == "reused" and "reusedFrom" in check:
        text += f" · reused from the lane's run at {check['reusedFrom']}"
    if check.get("failures"):
        text += " · failing " + ", ".join(check["failures"])
    if check.get("log"):
        text += f" · log {check['log']}"
    if "node" in check:
        text += f" · Node {check['node']}" if isinstance(check["node"], str) else " · no node on its PATH"
        if check.get("nodeBelowMinimum") is True:
            text += ", below the runtime's nodeMinimum"
    return text


def _estimate_text(estimate: dict) -> str:
    """A waiting candidate's place in the queue; the page's program writes the same line."""
    start = estimate.get("expectedStart")
    when = f"expected to start around {start}" if start else "start time unknown"
    return f"position {estimate['position']} · {when} (an estimate)"


def _stats_text(stats: dict) -> str:
    """One line of a candidate's stats; the page's program writes the same line."""
    rounds = stats.get("rounds")
    if rounds is None:
        review = "rounds unknown"
    elif stats.get("roundsSource") == "reported":
        review = f"{rounds} {'round' if rounds == 1 else 'rounds'} (reported)"
    else:
        findings = stats.get("findings") or {}
        counts = "/".join(str(findings.get(severity, "?")) for severity in ("P0", "P1", "P2", "P3"))
        review = f"{rounds} {'round' if rounds == 1 else 'rounds'}, findings P0/P1/P2/P3 {counts}"
    chosen = " · checks selected by the lead" if stats.get("checksSelectedBy") == "lead" else ""
    return (f"build {_duration(stats.get('buildSeconds'))} · review {_duration(stats.get('reviewSeconds'))}"
            f" · {review} · wait {_duration(stats.get('waitSeconds'))}"
            f" · check to merge {_duration(stats.get('checkToMergeSeconds'))} · total {_duration(stats.get('totalSeconds'))}"
            f"{chosen}")


def _selection_texts(item: dict) -> list[str]:
    """Whose choice a queue row's checks are, and the lead's selection waiting for the runner; the page's program writes the same lines."""
    texts = []
    used = item.get("checkSelection")
    chosen = item.get("leadSelection")
    if isinstance(used, dict) and used.get("by") == "lead":
        texts.append(f"checks selected by the lead at {used.get('head')}, not the provider · why: {used.get('reason')}")
    elif isinstance(used, dict) and used.get("by") == "provider" and used.get("outcome") == "provider_refused":
        texts.append(f"the provider refused its checks, and it is held until the lead selects them · {used.get('detail')}")
    elif isinstance(used, dict) and used.get("by") == "provider" and isinstance(used.get("fallback"), list) \
            and used["fallback"]:
        names = ", ".join(str(name) for name in used["fallback"])
        texts.append(f"checking on the fallback, {names}: the lead selected no checks")
    elif isinstance(used, dict) and used.get("by") == "provider":
        texts.append("checks selected by the provider")
    if isinstance(chosen, dict) and not (isinstance(used, dict) and used.get("by") == "lead"
                                         and used.get("head") == chosen.get("head")):
        names = ", ".join(str(check.get("id")) for check in chosen.get("checks", []) if isinstance(check, dict))
        text = f"lead selection for {chosen.get('head')}: {names} · why: {chosen.get('reason')}"
        if chosen.get("head") != item.get("head"):
            text += f" · void: the reviewed head is now {item.get('head')}"
        texts.append(text)
    return texts


def _status_text(status: object) -> str | None:
    """The status line; the page's program writes the same line."""
    if not isinstance(status, dict) or not isinstance(status.get("text"), str):
        return None
    if status.get("source") == "override":
        return f"Status: {status['text']} (set by the lead, until {status.get('expiresAt')})"
    return f"Status: {status['text']}"


def _status_lines(status: object) -> list[str]:
    text = _status_text(status)
    return [] if text is None else [_markdown_text(text), ""]


def _machine_module():
    """The machine ledger's module, imported when a view first reads it."""
    import machine
    return machine


# What a view says of a ledger whose lock another process holds: it tries once and never waits for it.
LEDGER_BUSY = "another process holds its lock"


def _view_ledger():
    """The machine's ledger as a view reads it: its lock is tried once, so a held one never holds up a render."""
    machine = _machine_module()

    class ViewLedger(machine.Ledger):
        @contextlib.contextmanager
        def locked(self, *, patient: bool = True):
            self.prepare()
            stack = contextlib.ExitStack()
            try:
                stack.enter_context(file_lock(self.directory / machine.LEDGER_LOCK, 0.0))
            except StateError as error:
                said = LEDGER_BUSY if error.code == "lock_timeout" else str(error)
                raise machine.LedgerUnavailable(said) from None
            with stack:
                yield

    return ViewLedger()


def _machine_name() -> str | None:
    """This machine's own name, without its network's: None when it says none."""
    try:
        return socket.gethostname().split(".")[0] or None
    except OSError:
        return None


# How old a wait's lease may be and still count as live, and how far ahead of this clock its stamp may read: the same
# as run-delivery's own reading of it.
LEASE_LIVE_SECONDS = 180
LEASE_AHEAD_SECONDS = 60


def wait_limits(directory: Path, cores: object) -> dict | None:
    """The limits the lead's live wait reports in its lease, as the figures they hold: the load over which it wakes the
    lead, and the swap in use. ``limits`` in the lease holds ``loadMultiple``, ``swapGrowthBytes`` and
    ``swapBaselineBytes``, what the wait was started with and the swap it measures growth from. None without a live
    lease or a limit it can give."""
    def number(value: object) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < float("inf")

    try:
        lease = json.loads((directory / LEAD_WAIT_FILE).read_text(encoding="utf-8"))
        said = lease["limits"]
        updated = datetime.datetime.fromisoformat(lease["updatedAt"].replace("Z", "+00:00")).timestamp()
        if not isinstance(said, dict) or not -LEASE_AHEAD_SECONDS <= time.time() - updated < LEASE_LIVE_SECONDS \
                or not _pid_runs(lease["pid"]):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    limits = {}
    if number(said.get("loadMultiple")) and number(cores):
        limits["load"] = said["loadMultiple"] * cores
    if number(said.get("swapGrowthBytes")) and number(said.get("swapBaselineBytes")):
        limits["swapBytes"] = said["swapBaselineBytes"] + said["swapGrowthBytes"]
    return limits or None


def machine_view(directory: Path | None = None) -> dict | None:
    """The machine ledger as the views show it, read live at render time: the machine's name, capacity, the running
    claims, the waiters in order and the last five overrides, with the machine's pressure and, for the record in
    ``directory``, the limits its lead's live wait reports; ``{name, unavailable}`` when it can't be read, after one try
    at its lock; and None, for no section, when no claim is live and the history holds no override. The one function
    any view reads the ledger through."""
    ledger = _view_ledger()
    if not os.path.lexists(ledger.directory):
        return None
    try:
        reading = ledger.reading()
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        reading = {"unavailable": f"it can't be read ({type(error).__name__})"}
    if "unavailable" in reading:
        return {"name": _machine_name(), "unavailable": reading["unavailable"]}
    if not (reading["running"] or reading["waiting"] or reading["overrides"]):
        return None
    probe = ledger.directory if ledger.directory.is_dir() else Path.cwd()
    view = {**reading, "name": _machine_name(), "pressure": machine_reading(probe)}
    limits = wait_limits(Path(directory), view["pressure"].get("cores")) if directory is not None else None
    return {**view, "limits": limits} if limits else view


def _repository_name(repository: object) -> str:
    """A claim's repository as a reader knows it: the folder its git directory belongs to."""
    if not isinstance(repository, str) or not repository:
        return "no repository"
    path = PurePosixPath(repository.replace("\\", "/"))
    return path.parent.name if path.name == ".git" and path.parent.name else path.name


def _slots(count: object) -> str:
    return f"{count} slot" if count == 1 else f"{count} slots"


def machine_lines(reading: dict) -> tuple[str, list[str], list[str], list[str]]:
    """The section's words: its capacity line, then the running claims, the waiters in order and the overrides."""
    if "unavailable" in reading:
        return f"The machine ledger is unavailable: {reading['unavailable']}", [], [], []
    setting = reading.get("capacitySetting")
    source = f"set {setting.get('setAt')}: {setting.get('why')}" if isinstance(setting, dict) else "unset, the core count"
    pressure = reading.get("pressure") or {}
    load = pressure.get("load5")
    head = (f"Capacity {_slots(reading['capacity'])} ({source}); {reading['used']} in use; "
            f"load {load if load is not None else 'unknown'} on {pressure.get('cores') or 'unknown'} cores")

    def described(claim: dict) -> str:
        return (f"{claim.get('label')} · {_repository_name(claim.get('repository'))} · "
                f"{claim.get('delivery') or 'no delivery'} · {_slots(claim.get('slots'))}")

    running = [f"{described(claim)} · since {claim.get('startedAt')} · expected end "
               f"{claim.get('expectedEnd') or 'not yet measured'}" for claim in reading["running"]]
    waiting = [f"{described(claim)} · waiting since {claim.get('enqueuedAt')}" for claim in reading["waiting"]]
    how = {"now": "admitted now", "admit": "admitted by hand"}
    overrides = [f"{entry.get('label')} · {how.get(entry.get('admittedBy'), 'admitted')} at {entry.get('at')}: "
                 f"{entry.get('why')}" for entry in reading["overrides"]]
    return head, running, waiting, overrides


def machine_markdown(reading: dict | None) -> list[str]:
    """The markdown's Machine section, or nothing for no reading."""
    if reading is None:
        return []
    head, running, waiting, overrides = machine_lines(reading)
    lines = ["## Machine", "", _markdown_text(head), ""]
    for title, rows, numbered in (("Running", running, False), ("Waiting", waiting, True), ("Overrides", overrides, False)):
        if rows:
            lines += [f"{title}:", ""]
            # A waiter's place shows as text: the view never opens a Markdown ordered list.
            lines += [f"- {position}\\. {_markdown_text(row)}" if numbered else f"- {_markdown_text(row)}"
                      for position, row in enumerate(rows, start=1)]
            lines.append("")
    return lines


def machine_markup(reading: dict | None) -> str:
    """The built-in page's Machine section, or nothing for no reading."""
    if reading is None:
        return ""
    head, running, waiting, overrides = machine_lines(reading)
    parts = [f'<section id="machine">\n<h2>Machine</h2>\n<p>{html.escape(head)}</p>\n']
    for title, rows, tag in (("Running", running, "ul"), ("Waiting", waiting, "ol"), ("Overrides", overrides, "ul")):
        if rows:
            items = "".join(f"<li>{html.escape(row)}</li>\n" for row in rows)
            parts.append(f"<h3>{title}</h3>\n<{tag}>\n{items}</{tag}>\n")
    return "".join(parts) + "</section>\n"


def render_markdown(document: dict, machine: dict | None = None) -> str:
    document = with_across(with_waits(document))
    waiting, holding = _waits_by(document, "waits"), _waits_by(document, "waitedOn")
    state = document["state"]
    meta = state["meta"]
    siblings = document.get("across") or {}
    lines = [
        f"# {_markdown_text(meta['headline'])}",
        "",
        *_status_lines(document.get("status")),
        *([_markdown_text(" ".join(siblings["partDone"])), ""] if siblings.get("partDone") else []),
        *[f"- {_markdown_text(text)}" for text in [*waiting.get("lead", []), *holding.get("lead", [])]],
        *([""] if waiting.get("lead") or holding.get("lead") else []),
        f"Updated {_markdown_text(meta['updatedAt'])} · state version {_markdown_text(state['version'])}",
        f"Base head {_markdown_text(meta['baseHead'])} · released head {_markdown_text(meta['releasedHead'])}",
        "",
    ]

    tickets = state.get("tickets") or {}

    def ticket(keys: tuple, title: str) -> tuple[str, str | None]:
        """The tracker's title and summary for work, by the first key it has a ticket for; else the record's title."""
        for key in keys:
            if key is not None and isinstance(tickets.get(key), dict):
                return tickets[key]["title"], tickets[key].get("summary")
        return title, None

    def summary_row(summary: str | None, indent: str) -> list[str]:
        # A blank summary is none, however it was written.
        return [] if summary is None or not summary.strip() else [f"{indent}- summary: {_markdown_text(summary)}"]

    checking = meta["checking"]
    rows = []
    if checking["now"] is not None:
        now = checking["now"]
        rows.append(f"- Now: {_markdown_text(now['subject'])}, {_markdown_text(ticket((now['subject'],), now['title'])[0])}, since {_markdown_text(now['startedAt'])}")
        rows.extend(f"  - {_markdown_text(_step_text(step, meta['updatedAt']))}" for step in now["steps"])
    if checking["next"]:
        rows.append("- Next: " + ", ".join(_markdown_text(subject) for subject in checking["next"]))
    lines += _markdown_section("Checking", rows, "Nothing is being checked.")

    stats = document.get("stats") or {}
    estimates = document.get("estimates") or {}

    def change_request(item: dict) -> str:
        reference = item.get("changeRequest")
        return "" if reference is None else f" · change request {_markdown_text(reference)}"

    def stats_row(item: dict, indent: str) -> list[str]:
        found = stats.get(item["subject"])
        return [f"{indent}- stats: {_markdown_text(_stats_text(found))}"] if isinstance(found, dict) else []

    rows = []
    for item in sorted(state["queue"], key=lambda entry: (entry["order"], entry["subject"])):
        title, summary = ticket((item["subject"],), item["title"])
        # A bullet, not an ordered list: the order is the record's, not Markdown's.
        rows.append(
            f"- {_markdown_number(item['order'])} {_markdown_text(item['subject'])}: {_markdown_text(title)}, {_markdown_text(item['stage'])}"
            f" · lane {_markdown_text(item['lane'])} · head {_markdown_text(item['head'])}{change_request(item)}"
        )
        rows.extend(summary_row(summary, "  "))
        rows.extend(stats_row(item, "  "))
        if isinstance(estimates.get(item["subject"]), dict):
            rows.append(f"  - {_markdown_text(_estimate_text(estimates[item['subject']]))}")
        rows.extend(f"  - {_markdown_text(text)}" for text in _selection_texts(item))
        rows.extend(f"  - {_markdown_text(_check_text(check))}" for check in item["checks"])
        rows.extend(f"  - {_markdown_text(text)}" for text in [*waiting.get(item["subject"], []),
                                                               *holding.get(item["subject"], [])])
    lines += _markdown_section("Queue", rows, "The queue is empty.")

    rows = []
    for item in state.get("planned", []):
        title, summary = ticket((item["subject"],), item["title"])
        rows.append(f"- {_markdown_text(item['subject'])}: {_markdown_text(title)}, {_markdown_text(_planned_words(item))}"
                    f" · lane {_markdown_text(item['lane'])}{change_request(item)}")
        rows.extend(summary_row(summary, "  "))
        if isinstance(item.get("noChange"), dict):
            rows.append(f"  - {_markdown_text(_no_change_text(item['noChange']))}")
        rows.extend(f"  - {_markdown_text(text)}" for text in [*waiting.get(item["subject"], []),
                                                               *holding.get(item["subject"], [])])
        rows.extend(stats_row(item, "  "))
    lines += _markdown_section("Planned", rows, "Nothing planned outside the queue.")
    lines += _markdown_across(document)

    derived = document.get("focus") or {}

    def lane_focus(lane: dict) -> str:
        if not lane["focus"] and isinstance(derived.get(lane["id"]), str):
            return _markdown_text(derived[lane["id"]]) + " (derived)"
        return _markdown_text(lane["focus"])

    rows = []
    for lane in state["lanes"]:
        rows.append(f"- {_markdown_text(lane['id'])}: {_markdown_text(lane['title'])}, {_markdown_text(lane['state'])}"
                    f" · focus {lane_focus(lane)} · waiting on {_markdown_text(lane['waitingOn'])} · since {_markdown_text(lane['since'])}")
        rows.extend(f"  - {_markdown_text(text)}" for text in waiting.get(lane["id"], []))
    lines += _markdown_section("Lanes", rows, "No lanes.")

    rows = [f"- {'met' if item['met'] else 'open'}: {_markdown_text(item['text'])}" for item in state["finish"]]
    lines += _markdown_section("Finish line", rows, "No finish line recorded.")

    rows = []
    for item in state["followups"]:
        title, summary = ticket((item["reference"], item["id"]), item["title"])
        rows.append(f"- {_markdown_text(title)} · {_markdown_text(item['reference'])}")
        rows.extend(summary_row(summary, "  "))
    lines += _markdown_section("Follow-ups", rows, "No follow-ups.")

    rows = [f"- {_markdown_text(lease['id'])}: {_markdown_text(lease['holder'])} since {_markdown_text(lease['since'])}" for lease in state["leases"]]
    lines += _markdown_section("Leases", rows, "No leases held.")

    lines += _markdown_story(document)
    lines += [""] + machine_markdown(machine) if machine is not None else []
    return "\n".join(lines).rstrip("\n") + "\n"


def _markdown_across(document: dict) -> list[str]:
    """The sibling deliveries' stories, a group each, then the outside children no sibling holds: nothing for a record
    with neither."""
    siblings = document.get("across") or {}
    lines: list[str] = []
    if siblings.get("groups"):
        rows = []
        for group in siblings["groups"]:
            rows.append(f"- {_markdown_text(group['name'])}" + (f" · {_markdown_text(group['link'])}" if group.get("link") else "")
                        + f" · {_markdown_text(group['words'])}")
            rows.extend(f"  - {_markdown_text(story['subject'])}: {_markdown_text(story.get('title') or story['subject'])}, "
                        f"{_markdown_text(story['stage'])}" for story in group["stories"])
        lines += _markdown_section("Across repositories", rows, "")
    held = siblings.get("held") or {}
    outside = [item for item in document["state"].get("outside") or []
               if isinstance(item, dict) and item.get("subject") not in held]
    if outside:
        parent = document["state"]["meta"].get("trackerParent")
        rows = [f"- {_markdown_text(item['subject'])}: {_markdown_text(item.get('title') or item['subject'])}, "
                f"{_markdown_text(item.get('status') or item.get('state'))}" for item in outside]
        lines += _markdown_section(f"Elsewhere in {_markdown_text(parent)}" if parent else "Elsewhere", rows, "")
    return lines


# The list a beat folds under it, by kind, as the line map's FOLDED_LISTS names it.
FOLDED_LISTS = {"check.selected": "checks", "handoff.checked": "notes"}


def folded_list(entry: object) -> list[str]:
    """The checks a ``check.selected`` chose or the notes a ``handoff.checked`` holds, in full, as the line map's fold
    names them: nothing for any other kind, or for a list holding anything but text. The built-in page's script has
    the same function."""
    field = FOLDED_LISTS.get(entry.get("kind")) if isinstance(entry, dict) else None
    data = entry.get("data") if field else None
    named = data.get(field) if isinstance(data, dict) else None
    return list(named) if isinstance(named, list) and all(isinstance(name, str) for name in named) else []


def _markdown_story(document: dict) -> list[str]:
    """The story's beats, chapter by chapter, newest first: what the narrator says, not what the journal stores."""
    story = _told(document).get("story")
    if not isinstance(story, dict):
        return _markdown_section("Story", [], "The story could not be told from this record.")
    digest = story["digest"]["words"]
    lines = ["## Story", "", _markdown_text(digest["head"]) + ((" " + _markdown_text(digest["line"])) if digest["line"] else ""), ""]
    beats = {beat["id"]: beat for beat in story["beats"]}
    threads = {thread["id"]: thread for thread in story["threads"]}
    entries = {entry.get("id"): entry for entry in document.get("journal") or [] if isinstance(entry, dict)}
    if not story["chapters"]:
        lines += ["The journal is empty.", ""]
    for chapter in reversed(story["chapters"]):
        words = chapter["words"]
        lines += [f"### {_markdown_text(words['head'])} · {_markdown_text(chapter['at'])}", ""]
        if words["line"]:
            lines += [_markdown_text(words["line"]), ""]
        rows = [f"- {_markdown_text(standing['text'])}" + (f", until {_markdown_text(standing['until'])}" if standing["until"] else "")
                for standing in words["standing"]]
        for beat in reversed([beats[name] for name in chapter["beats"]]):
            if beat["form"] == "thread":
                thread = threads[beat["thread"]]
                cost = f", cost {_duration(thread['cost'])}" if thread["cost"] is not None else ", still standing"
                rows.append(f"- {_markdown_text(beat['at'])} **{_markdown_text(beat['words']['head'])}**{cost}: {_markdown_text(beat['words']['line'])}")
            else:
                said = beat["words"]["line"]
                rows.append(f"- {_markdown_text(beat['at'])} {_markdown_text(beat['words']['head'])}" + (f": {_markdown_text(said)}" if said else ""))
                rows.extend(f"  - {_markdown_text(name)}" for name in folded_list(entries.get(beat["entries"][0])))
        lines += rows + ([""] if rows else [])
    return lines


def _told(document: dict) -> dict:
    """A document given straight to a view, not through the wrapper, with its story told here."""
    if isinstance(document.get("story"), dict) or not isinstance(document.get("journal"), list):
        return document
    try:
        return {**document, "story": narrator.narrate(document["journal"], state=document.get("state"))}
    except (ValueError, KeyError, TypeError):
        return document


def with_waits(document: dict) -> dict:
    """The record with what everything in it waits on, and who waits on each story, as ``waits`` derives them: every
    view prints these sentences and words none of its own. Each is left out when it is empty, and a record they cannot be
    derived from is left without."""
    if isinstance(document.get("waits"), list):
        return document
    try:
        found = waits(document)
        holding = waited_on(document, found)
        # Left out when there are none, so a record that waits on nothing reads as it did.
        return {**document, **({"waits": found} if found else {}), **({"waitedOn": holding} if holding else {})}
    except (OSError, ValueError, KeyError, TypeError):
        return document


# What puts a lane on a story: its assignment, or a run of the story's gate or checks, as after a stop sent it back.
LANE_STORY_KINDS = ("lane.assigned", "lane.run.started")


def with_lane_lines(document: dict) -> dict:
    """The record with ``laneLines``: per lane, its current story and the id of the latest entry about that story, by
    the journal's order and never its clock, whose kind says something about the story's progress; the registry flags
    the kinds that don't (``laneLine: false``). A view says that entry in the story's own words for it. A lane whose
    story another lane has taken, or that was never put on one, has no line, and with none at all the record is left as
    it is."""
    if isinstance(document.get("laneLines"), dict):
        return document
    try:
        kinds = narrator.journal_words.load_registry()["kinds"]
        story_of, lane_of, latest = {}, {}, {}
        for entry in document["journal"]:
            kind, lane, subject = entry.get("kind"), entry.get("lane"), entry.get("subject")
            if not isinstance(subject, str) or not subject:
                continue
            if kind in LANE_STORY_KINDS and isinstance(lane, str):
                story_of[lane], lane_of[subject] = subject, lane
            if kind in kinds and kinds[kind].get("laneLine") is not False:
                latest[subject] = entry["id"]
        lines = {lane: {"story": story, "entry": latest[story]} for lane, story in story_of.items()
                 if lane_of[story] == lane and story in latest}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return document
    return {**document, "laneLines": lines} if lines else document


def _waits_by(document: dict, name: str) -> dict[str, list[str]]:
    """The sentences of a document's ``waits`` or ``waitedOn``, by the subject they are said under."""
    said: dict[str, list[str]] = {}
    for wait in document.get(name) or []:
        if isinstance(wait, dict) and isinstance(wait.get("subject"), str) and isinstance(wait.get("words"), str):
            said.setdefault(wait["subject"], []).append(wait["words"])
    return said


# Why a sibling isn't read and fresh, by its latest read's outcome; None is a sibling no read has reached yet.
# What a sibling's latest outcome says of it, other than read: each is said "since" the time that outcome began.
SIBLING_REASONS = {
    "stale": "stale",
    "unavailable": "couldn't be read",
    "incompatible": "needs a compatible snapshot",
    "other-epic": "delivers another epic",
}
PART_DONE = "This repository's part is done."


def _sibling_landed(story: dict) -> bool:
    """A sibling story has landed when it merged, or settled as planned work: the record's own test."""
    return story.get("stage") in ("merged", "settled")


def across(document: dict) -> dict | None:
    """What the record's sibling deliveries show, worded once for every view: None for a record with no siblings.

    ``groups`` holds one group per sibling, in the record's order: its name and link, whether it is fresh, its stories
    from its last kept read, and its time. ``readAt`` is the last read that changed the sibling and ``lastAttemptAt``
    when its latest outcome began, so a fresh sibling has had no change since ``readAt``, and any other has been as
    its ``reason`` says since ``lastAttemptAt``; ``since`` is that time. A sibling of another epic draws no stories.
    ``partDone`` is the headline's sentences, present only once every one of this delivery's own stories has landed
    and a same-epic sibling still has work open or can't be shown to have none. ``held`` names the sibling each drawn
    story belongs to, so a view draws a child there rather than elsewhere.
    """
    state = document.get("state") if isinstance(document, dict) else None
    rows = state.get("siblings") if isinstance(state, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    groups, said, held = [], [], {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        outcome, read_at = row.get("lastOutcome"), row.get("readAt")
        fresh = outcome == "read"
        stories = [] if outcome == "other-epic" else [
            {**{name: story[name] for name in ("subject", "title", "stage", "changeRequest") if name in story},
             "landed": _sibling_landed(story)}
            for story in row.get("stories") or [] if isinstance(story, dict) and isinstance(story.get("subject"), str)]
        for story in stories:
            held.setdefault(story["subject"], row["name"])
        reason = SIBLING_REASONS.get(outcome) if outcome and not fresh else None
        since = read_at if fresh else row.get("lastAttemptAt") or read_at if reason else None
        if fresh:
            words = f"no change since {read_at}"
        elif reason:
            words = f"{reason} since {since}" + ("" if read_at else " · never read")
        else:
            words = "never read"
        groups.append({"name": row["name"], "link": row.get("link"), "fresh": fresh, "lastOutcome": outcome,
                       "readAt": read_at, "since": since, "reason": reason, "stories": stories, "words": words})
        if outcome == "other-epic":
            continue
        open_count = sum(1 for story in stories if not story["landed"])
        if open_count:
            said.append(f"{row['name']} has {open_count} open" + ("." if fresh else f", couldn't be read since {since}."))
        elif not read_at:
            said.append(f"{row['name']} couldn't be read (never read).")
        elif not fresh:
            said.append(f"{row['name']} couldn't be read since {since}.")
    # This delivery's own stories have all landed: each queued one merged and each planned one settled.
    own = [(item, landed_as) for name, landed_as in (("queue", "merged"), ("planned", "settled"))
           for item in state.get(name) or [] if isinstance(item, dict)]
    landed = bool(own) and all(item.get("stage") == landed_as for item, landed_as in own)
    found: dict = {"groups": groups, "held": held}
    if landed and said:
        found["partDone"] = [PART_DONE, *said]
    return found


def with_across(document: dict) -> dict:
    """The record with what its siblings show, as ``across`` words it; a record with no siblings is left as it was."""
    if isinstance(document.get("across"), dict):
        return document
    try:
        found = across(document)
    except (ValueError, KeyError, TypeError, AttributeError):
        return document
    return document if found is None else {**document, "across": found}


# What this delivery waits on in the other deliveries on its base, and theirs on it: written beside the record by each
# supervisor pass, and added to the record's own waits only while it is fresh.
PEER_WAITS_FILE = "peer-waits.json"
PEER_WAITS_LIMIT_BYTES = 256 * 1024


def fresh_peer_waits(directory: Path, *, clock: object = None) -> dict | None:
    """``peer-waits.json``'s waits and waitedOn while the file is fresh, or None for no file, a stale one or one that
    can't be read."""
    path = directory / PEER_WAITS_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > PEER_WAITS_LIMIT_BYTES:
            return None
        written = json.loads(path.read_text(encoding="utf-8"))
        stale = datetime.datetime.strptime(written["staleAfter"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
        moment = clock() if callable(clock) else datetime.datetime.now(datetime.timezone.utc)
        if written.get("spec") != "delivery-peer-waits/1" or stale <= moment:
            return None
        return {name: [wait for wait in written.get(name) or [] if isinstance(wait, dict)
                       and isinstance(wait.get("subject"), str) and isinstance(wait.get("words"), str)]
                for name in ("waits", "waitedOn")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def with_peer_waits(document: dict, directory: Path, *, clock: object = None) -> dict:
    """The record with the waits on other deliveries ``peer-waits.json`` holds added to its own, while the file is
    fresh. With no file, a stale one or one that can't be read, it is the record as it was: it says nothing about other
    deliveries."""
    said = fresh_peer_waits(directory, clock=clock)
    if said is None:
        return document
    added = {name: [*(document.get(name) or []), *said[name]] for name in said if said[name]}
    return {**document, **added}


def with_story(shown: dict, directory: Path) -> dict:
    """The record with its story, as every view and the live stream carry it. A story that cannot be told is left out."""
    plan = None
    try:
        read = json.loads((directory / PLAN_FILE).read_text(encoding="utf-8"))
        plan = read if isinstance(read, dict) else None
    except (OSError, ValueError):
        pass
    shown = with_across(with_peer_waits(with_waits(shown), directory))
    try:
        return {**shown, "story": narrator.narrate(shown["journal"], state=shown["state"], plan=plan)}
    except (ValueError, KeyError, TypeError):
        return shown


# The built-in static page. It embeds the state as escaped JSON and draws it
# through text content only, making no external loads.

_PAGE_ESCAPES = {
    "<": "\\u003c",
    ">": "\\u003e",
    "&": "\\u0026",
    "\u2028": "\\u2028",
    "\u2029": "\\u2029",
}

_PAGE_STYLE = """
:root { color-scheme: light dark; --ink: #1d1d1f; --muted: #6e6e73; --line: #d2d2d7; --page: #ffffff; --soft: #f5f5f7; }
@media (prefers-color-scheme: dark) {
  :root { --ink: #f5f5f7; --muted: #a1a1a6; --line: #3a3a3c; --page: #161617; --soft: #222224; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink); font: 15px/1.5 system-ui, sans-serif; }
main { max-width: 960px; margin: 0 auto; padding: 32px 16px 64px; overflow-wrap: anywhere; }
h1 { font-size: 28px; line-height: 1.2; margin: 0 0 8px; }
h2 { font-size: 13px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); margin: 32px 0 8px; }
ul, ol { list-style: none; margin: 0; padding: 0; }
li { border-top: 1px solid var(--line); padding: 10px 0; }
.meta, .detail, .empty { color: var(--muted); font-size: 13px; }
.note { background: var(--soft); border-radius: 6px; padding: 8px 12px; margin: 16px 0 0; font-size: 13px; }
.tag { display: inline-block; border: 1px solid var(--line); border-radius: 999px; padding: 0 8px; margin-left: 8px; font-size: 12px; }
.steps li { border: 0; padding: 2px 0 2px 16px; }
.status { position: fixed; top: 8px; right: 12px; margin: 0; font-size: 12px; color: var(--muted); }
.status.down { color: var(--ink); }
""".strip()

# The page's program. It never parses markup: every value reaches the page
# through textContent on elements it creates itself.
_PAGE_PROGRAM = """
(function () {
  "use strict";
  var embedded = JSON.parse(document.getElementById("delivery-state").textContent);
  var app = document.getElementById("app");

  function el(tag, text, className) {
    var element = document.createElement(tag);
    if (className) { element.className = className; }
    if (text !== undefined) { element.textContent = text; }
    return element;
  }
  function show(value) {
    if (value === null || value === undefined) { return "none"; }
    if (typeof value === "string") { return value; }
    if (typeof value === "boolean") { return value ? "yes" : "no"; }
    if (typeof value === "number" && Number.isInteger(value)) {
      /* A whole number in full, never in exponent form, however large. */
      return value === 0 ? "0" : value.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: 0 });
    }
    return JSON.stringify(value);
  }
  function list(tag, items, empty, draw) {
    if (!items.length) { return el("p", empty, "empty"); }
    var element = el(tag);
    items.forEach(function (item) { element.appendChild(draw(item)); });
    return element;
  }
  /* Blank as the state tool reads it: only the characters Python counts as whitespace. */
  var BLANK = /^[\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]*$/;
  function row(title, detail, tag, summary) {
    var item = el("li");
    var head = el("div", title);
    if (tag !== undefined) { head.appendChild(el("span", show(tag), "tag")); }
    item.appendChild(head);
    if (typeof summary === "string" && !BLANK.test(summary)) { item.appendChild(el("div", summary, "summary")); }
    if (detail) { item.appendChild(el("div", detail, "detail")); }
    return item;
  }
  function duration(seconds) {
    if (typeof seconds !== "number" || Math.floor(seconds) !== seconds) { return "unknown"; }
    function two(value) { return (value < 10 ? "0" : "") + value; }
    if (seconds < 60) { return seconds + "s"; }
    if (seconds < 3600) { return Math.floor(seconds / 60) + "m " + two(seconds % 60) + "s"; }
    if (seconds < 86400) { return Math.floor(seconds / 3600) + "h " + two(Math.floor(seconds / 60) % 60) + "m"; }
    return Math.floor(seconds / 86400) + "d " + two(Math.floor(seconds / 3600) % 24) + "h";
  }
  function seconds(text) { return Math.floor(Date.parse(text) / 1000); }
  function elapsed(start, end) {
    if (typeof start !== "string" || typeof end !== "string") { return null; }
    var span = seconds(end) - seconds(start);
    return isNaN(span) ? null : Math.max(0, span);
  }
  /* A live page counts a running step on from its own clock, never from before the record's last write. */
  function liveNow(asOf) {
    var at = new Date(Math.max(Date.now(), Date.parse(asOf) || 0));
    return isNaN(at.getTime()) ? asOf : at.toISOString();
  }
  /* A check's readable title, cut short past a line's worth, or its id when it has none. */
  function checkName(title, name) {
    if (typeof title === "string" && title) { return title.length <= 80 ? title : title.slice(0, 79) + "\u2026"; }
    return show(name);
  }
  function stepText(step, asOf) {
    var text = checkName(step.title, step.label) + ": " + show(step.state);
    if (step.state === "reused" && typeof step.reusedFrom === "string") {
      return text + " \\u00b7 reused from the lane's run at " + step.reusedFrom;
    }
    if (typeof step.finishedAt === "string" && typeof step.startedAt === "string") {
      return text + " \\u00b7 took " + duration(elapsed(step.startedAt, step.finishedAt));
    }
    if (step.state === "running" && typeof step.startedAt === "string") {
      var spent = elapsed(step.startedAt, asOf);
      if (typeof step.expectedSeconds !== "number") {
        return text + " \\u00b7 " + duration(spent) + ", no expected time yet";
      }
      return text + " \\u00b7 " + duration(spent) + " of an expected " + duration(step.expectedSeconds) +
        (spent !== null && spent > step.expectedSeconds ? ", over the expected time" : "");
    }
    return text;
  }
  function checkText(check) {
    var text = checkName(check.title, check.id) + ": " + show(check.state);
    if (check.state === "reused" && typeof check.reusedFrom === "string") { text += " \\u00b7 reused from the lane's run at " + check.reusedFrom; }
    if (isArray(check.failures) && check.failures.length) { text += " \\u00b7 failing " + check.failures.map(show).join(", "); }
    if (typeof check.log === "string") { text += " \\u00b7 log " + check.log; }
    if (Object.prototype.hasOwnProperty.call(check, "node")) {
      text += typeof check.node === "string" ? " \\u00b7 Node " + check.node : " \\u00b7 no node on its PATH";
      if (check.nodeBelowMinimum === true) { text += ", below the runtime's nodeMinimum"; }
    }
    return text;
  }
  /* The median of the last five runs, or null with none: no history means no estimate, never a guess. */
  function medianSeconds(values) {
    var recent = values.slice(-5).filter(function (value) { return typeof value === "number"; })
      .sort(function (a, b) { return a - b; });
    if (!recent.length) { return null; }
    var middle = Math.floor(recent.length / 2);
    return recent.length % 2 ? recent[middle] : Math.floor((recent[middle - 1] + recent[middle]) / 2);
  }
  /* Each waiting candidate's position and expected start, as the state tool folds them, from the page's own clock. */
  function queueEstimates(state, asOf) {
    var moment = Date.parse(asOf);
    var history = isObject(state.meta.checkHistory) && isArray(state.meta.checkHistory.runs) ? state.meta.checkHistory.runs : [];
    var expected = medianSeconds(history);
    var current = state.meta.checking.now;
    var remaining = 0;
    if (isObject(current) && expected !== null) {
      var spent = Math.trunc((moment - Date.parse(current.startedAt)) / 1000);
      remaining = isNaN(spent) ? expected : Math.min(expected, Math.max(0, expected - spent));
    }
    /* Ties in order go by subject, code point by code point, as the state tool sorts them. */
    function bySubject(a, b) {
      var left = Array.from(a), right = Array.from(b);
      for (var index = 0; index < Math.min(left.length, right.length); index += 1) {
        var difference = left[index].codePointAt(0) - right[index].codePointAt(0);
        if (difference) { return difference; }
      }
      return left.length - right.length;
    }
    var waiting = state.queue.filter(function (item) { return item.stage === "queued"; }).sort(function (a, b) {
      return a.order - b.order || bySubject(a.subject, b.subject);
    });
    var estimates = {};
    waiting.forEach(function (item, index) {
      var start = null;
      if (expected !== null && !isNaN(moment)) {
        var at = new Date(Math.floor((moment + (remaining + index * expected) * 1000) / 1000) * 1000);
        /* Past the calendar the state tool writes, the start is unknown there too. */
        start = isNaN(at.getTime()) || at.getUTCFullYear() > 9999 ? null : at.toISOString().replace(".000Z", "Z");
      }
      estimates[item.subject] = { position: index + 1, expectedStart: start };
    });
    return estimates;
  }
  function estimateText(estimate) {
    var when = typeof estimate.expectedStart === "string" ? "expected to start around " + estimate.expectedStart : "start time unknown";
    return "position " + show(estimate.position) + " \\u00b7 " + when + " (an estimate)";
  }
  function statsText(stats) {
    var review;
    if (stats.rounds === null || stats.rounds === undefined) {
      review = "rounds unknown";
    } else if (stats.roundsSource === "reported") {
      review = show(stats.rounds) + (stats.rounds === 1 ? " round" : " rounds") + " (reported)";
    } else {
      var findings = isObject(stats.findings) ? stats.findings : {};
      review = show(stats.rounds) + (stats.rounds === 1 ? " round" : " rounds") + ", findings P0/P1/P2/P3 " + ["P0", "P1", "P2", "P3"].map(function (severity) {
        return severity in findings ? show(findings[severity]) : "?";
      }).join("/");
    }
    return "build " + duration(stats.buildSeconds) + " \\u00b7 review " + duration(stats.reviewSeconds) +
      " \\u00b7 " + review + " \\u00b7 wait " + duration(stats.waitSeconds) +
      " \\u00b7 check to merge " + duration(stats.checkToMergeSeconds) + " \\u00b7 total " + duration(stats.totalSeconds) +
      (stats.checksSelectedBy === "lead" ? " \\u00b7 checks selected by the lead" : "");
  }
  function selectionTexts(item) {
    var texts = [];
    var used = isObject(item.checkSelection) ? item.checkSelection : null;
    var chosen = isObject(item.leadSelection) ? item.leadSelection : null;
    var byLead = used !== null && used.by === "lead";
    if (byLead) {
      texts.push("checks selected by the lead at " + show(used.head) + ", not the provider \\u00b7 why: " + show(used.reason));
    } else if (used !== null && used.by === "provider" && used.outcome === "provider_refused") {
      texts.push("the provider refused its checks, and it is held until the lead selects them \\u00b7 " + show(used.detail));
    } else if (used !== null && used.by === "provider" && isArray(used.fallback) && used.fallback.length) {
      texts.push("checking on the fallback, " + used.fallback.map(show).join(", ") + ": the lead selected no checks");
    } else if (used !== null && used.by === "provider") {
      texts.push("checks selected by the provider");
    }
    if (chosen !== null && !(byLead && used.head === chosen.head)) {
      var names = (isArray(chosen.checks) ? chosen.checks : []).filter(isObject).map(function (check) { return show(check.id); }).join(", ");
      var text = "lead selection for " + show(chosen.head) + ": " + names + " \\u00b7 why: " + show(chosen.reason);
      if (chosen.head !== item.head) { text += " \\u00b7 void: the reviewed head is now " + show(item.head); }
      texts.push(text);
    }
    return texts;
  }
  function isArray(value) { return Array.isArray(value); }
  function isObject(value) { return value !== null && typeof value === "object" && !isArray(value); }

  function usable(candidate) {
    return isObject(candidate) && isObject(candidate.state) && isArray(candidate.journal) &&
      candidate.state.schemaVersion === embedded.state.schemaVersion &&
      isObject(candidate.state.meta) && isObject(candidate.state.meta.checking) &&
      isArray(candidate.state.meta.checking.next) &&
      ["lanes", "queue", "finish", "followups", "leases"].every(function (key) { return isArray(candidate.state[key]); });
  }

  function build(doc, note) {
    var state = doc.state;
    var meta = state.meta;
    var parts = [];
    var tickets = isObject(state.tickets) ? state.tickets : {};
    /* The tracker's own title and summary for work, by the first key it has a ticket for. */
    function ticket(keys, title) {
      for (var index = 0; index < keys.length; index += 1) {
        var key = keys[index];
        if (typeof key === "string" && Object.prototype.hasOwnProperty.call(tickets, key) && isObject(tickets[key])) {
          return { title: tickets[key].title, summary: tickets[key].summary };
        }
      }
      return { title: title, summary: undefined };
    }
    parts.push(el("h1", show(meta.headline)));
    parts.push(el("p", "Updated " + show(meta.updatedAt) + " \\u00b7 state version " + show(state.version) +
      " \\u00b7 base " + show(meta.baseHead) + " \\u00b7 released " + show(meta.releasedHead), "meta"));
    if (note) { parts.push(el("p", note, "note")); }
    if (isObject(doc.status) && typeof doc.status.text === "string") {
      parts.push(el("p", "Status: " + doc.status.text +
        (doc.status.source === "override" ? " (set by the lead, until " + show(doc.status.expiresAt) + ")" : ""), "status"));
    }
    /* Every own story has landed while a sibling delivery's part is open or unread: the state tool's sentences. */
    var across = isObject(doc.across) ? doc.across : null;
    if (across && isArray(across.partDone)) { parts.push(el("p", across.partDone.join(" "), "status across")); }
    /* What the lead waits on in another delivery, and what waits on the lead: the state tool's sentences. */
    ["waits", "waitedOn"].forEach(function (name) {
      (isArray(doc[name]) ? doc[name] : []).forEach(function (wait) {
        if (isObject(wait) && wait.subject === "lead" && typeof wait.words === "string") { parts.push(el("p", wait.words, "wait")); }
      });
    });

    parts.push(el("h2", "Checking"));
    var now = meta.checking.now;
    if (now) {
      var current = el("div");
      current.appendChild(el("div", show(now.subject) + ": " + show(ticket([now.subject], now.title).title)));
      current.appendChild(el("div", "Since " + show(now.startedAt), "detail"));
      var steps = list("ul", now.steps, "No steps yet.", function (step) {
        return el("li", stepText(step, liveNow(meta.updatedAt)));
      });
      if (now.steps.length) { steps.className = "steps"; }
      current.appendChild(steps);
      parts.push(current);
    } else {
      parts.push(el("p", "Nothing is being checked.", "empty"));
    }
    if (meta.checking.next.length) {
      parts.push(el("p", "Next: " + meta.checking.next.map(show).join(", "), "detail"));
    }

    /* Stats are derived by the state tool; a live document without them still draws. */
    var stats = isObject(doc.stats) ? doc.stats : {};
    /* Worked out here, from the page's own clock: a quiet record never shows a start already past. */
    var estimates = queueEstimates(state, liveNow(meta.updatedAt));
    function changeRequest(item) {
      return item.changeRequest === undefined || item.changeRequest === null ? "" : " \\u00b7 change request " + show(item.changeRequest);
    }
    function withStats(entry, item) {
      var found = Object.prototype.hasOwnProperty.call(stats, item.subject) ? stats[item.subject] : null;
      if (isObject(found)) { entry.appendChild(el("div", statsText(found), "detail")); }
      return entry;
    }
    /* What each thing waits on, and who waits on it: the state tool's sentences, printed as they are. */
    function said(name, subject) {
      return (isArray(doc[name]) ? doc[name] : []).filter(function (wait) {
        return isObject(wait) && wait.subject === subject && typeof wait.words === "string";
      }).map(function (wait) { return wait.words; });
    }
    function withWaits(entry, subject, names) {
      names.forEach(function (name) {
        said(name, subject).forEach(function (words) { entry.appendChild(el("div", words, "detail wait")); });
      });
      return entry;
    }

    var queue = state.queue.slice().sort(function (a, b) { return a.order - b.order; });
    parts.push(el("h2", "Queue"));
    parts.push(list("ol", queue, "The queue is empty.", function (item) {
      var checks = item.checks.map(function (check) { return checkName(check.title, check.id) + " " + show(check.state); }).join(", ");
      var known = ticket([item.subject], item.title);
      var entry = withStats(row(show(item.order) + ". " + show(item.subject) + ": " + show(known.title),
        "Lane " + show(item.lane) + " \\u00b7 head " + show(item.head) + changeRequest(item) + (checks ? " \\u00b7 " + checks : ""),
        item.stage, known.summary), item);
      var estimate = Object.prototype.hasOwnProperty.call(estimates, item.subject) ? estimates[item.subject] : null;
      if (isObject(estimate)) { entry.appendChild(el("div", estimateText(estimate), "detail")); }
      selectionTexts(item).forEach(function (text) { entry.appendChild(el("div", text, "detail")); });
      withWaits(entry, item.subject, ["waits", "waitedOn"]);
      item.checks.forEach(function (check) {
        if ((isArray(check.failures) && check.failures.length) || typeof check.log === "string" ||
            typeof check.reusedFrom === "string" || Object.prototype.hasOwnProperty.call(check, "node")) {
          entry.appendChild(el("div", checkText(check), "detail"));
        }
      });
      return entry;
    }));

    parts.push(el("h2", "Planned"));
    parts.push(list("ul", isArray(state.planned) ? state.planned : [], "Nothing planned outside the queue.", function (item) {
      var known = ticket([item.subject], item.title);
      var noChange = isObject(item.noChange) ? item.noChange : null;
      var words = item.stage === "settled" ? "closed, no change needed"
        : noChange ? "handed off, no change needed, waiting for the lead" : item.stage;
      var entry = withStats(row(show(item.subject) + ": " + show(known.title), "Lane " + show(item.lane) + changeRequest(item),
        words, known.summary), item);
      if (noChange) {
        entry.appendChild(el("div", "Evidence, run at base " + show(String(noChange.baseHead || "").slice(0, 10)) + ": " +
          show(noChange.evidence), "detail"));
      }
      return withWaits(entry, item.subject, ["waits", "waitedOn"]);
    }));

    /* The sibling deliveries' stories, a group each, folded shut; then the outside children no sibling holds. */
    if (across && isArray(across.groups) && across.groups.length) {
      parts.push(el("h2", "Across repositories"));
      var fold = el("details");
      fold.appendChild(el("summary", across.groups.length + (across.groups.length === 1 ? " sibling delivery" : " sibling deliveries")));
      fold.appendChild(list("ul", across.groups, "", function (group) {
        var entry = row(show(group.name), (typeof group.link === "string" ? group.link + " \u00b7 " : "") + show(group.words));
        if (group.stories.length) {
          entry.appendChild(list("ul", group.stories, "", function (story) {
            return row(show(story.subject) + ": " + show(story.title || story.subject), "", story.stage);
          }));
        }
        return entry;
      }));
      parts.push(fold);
    }
    var heldBy = across && isObject(across.held) ? across.held : {};
    var outside = (isArray(state.outside) ? state.outside : []).filter(function (item) {
      return isObject(item) && !Object.prototype.hasOwnProperty.call(heldBy, item.subject);
    });
    if (outside.length) {
      parts.push(el("h2", typeof meta.trackerParent === "string" ? "Elsewhere in " + meta.trackerParent : "Elsewhere"));
      var away = el("details");
      away.appendChild(el("summary", outside.length + (outside.length === 1 ? " piece another delivery holds" : " pieces other deliveries hold")));
      away.appendChild(list("ul", outside, "", function (item) {
        return row(show(item.subject) + ": " + show(item.title || item.subject), "", item.status || item.state);
      }));
      parts.push(away);
    }

    parts.push(el("h2", "Lanes"));
    var derivedFocus = isObject(doc.focus) ? doc.focus : {};
    parts.push(list("ul", state.lanes, "No lanes.", function (lane) {
      var focus = !lane.focus && typeof derivedFocus[lane.id] === "string" ? derivedFocus[lane.id] + " (derived)" : show(lane.focus);
      return withWaits(row(show(lane.id) + ": " + show(lane.title),
        "Focus " + focus + " \\u00b7 waiting on " + show(lane.waitingOn) + " \\u00b7 since " + show(lane.since), lane.state),
        lane.id, ["waits"]);
    }));

    parts.push(el("h2", "Finish line"));
    parts.push(list("ul", state.finish, "No finish line recorded.", function (item) {
      return row(show(item.text), "", item.met ? "met" : "open");
    }));

    parts.push(el("h2", "Follow-ups"));
    parts.push(list("ul", state.followups, "No follow-ups.", function (item) {
      var known = ticket([item.reference, item.id], item.title);
      return row(show(known.title), show(item.reference), undefined, known.summary);
    }));

    parts.push(el("h2", "Leases"));
    parts.push(list("ul", state.leases, "No leases held.", function (lease) {
      return row(show(lease.id) + ": " + show(lease.holder), "Since " + show(lease.since));
    }));

    parts.push(el("h2", "Story"));
    var story = isObject(doc.story) ? doc.story : null;
    if (!story) {
      parts.push(el("p", "The story could not be told from this record.", "empty"));
      return parts;
    }
    parts.push(el("p", show(story.digest.words.head) + (story.digest.words.line ? " " + show(story.digest.words.line) : "")));
    var beats = {};
    story.beats.forEach(function (beat) { beats[beat.id] = beat; });
    var entries = {};
    doc.journal.forEach(function (entry) { if (isObject(entry)) { entries[entry.id] = entry; } });
    /* The list a beat folds under it, as the line map's fold and folded_list in render_state.py name it. */
    var FOLDED_LISTS = { "check.selected": "checks", "handoff.checked": "notes" };
    function folded_list(entry) {
      var field = isObject(entry) ? FOLDED_LISTS[entry.kind] : undefined;
      var named = field && isObject(entry.data) ? entry.data[field] : undefined;
      return isArray(named) && named.every(function (name) { return typeof name === "string"; }) ? named : [];
    }
    if (!story.chapters.length) { parts.push(el("p", "The journal is empty.", "empty")); }
    story.chapters.slice().reverse().forEach(function (chapter) {
      parts.push(el("h3", show(chapter.words.head) + " \\u00b7 " + show(chapter.at)));
      if (chapter.words.line) { parts.push(el("p", show(chapter.words.line))); }
      var told = chapter.words.standing.map(function (standing) {
        return { words: { head: show(standing.text) + (standing.until ? ", until " + show(standing.until) : ""), line: "" }, at: "", label: "Still standing" };
      }).concat(chapter.beats.map(function (name) { return beats[name]; }).reverse());
      parts.push(list("ol", told, "Nothing more happened in this chapter.", function (beat) {
        var item = row(show(beat.words.head), (beat.at ? show(beat.at) : "") + (beat.words.line ? (beat.at ? " \\u00b7 " : "") + show(beat.words.line) : ""),
          beat.label !== beat.words.head ? beat.label : undefined);
        var named = beat.form === "entry" ? folded_list(entries[beat.entries[0]]) : [];
        if (named.length) { item.appendChild(list("ul", named, "", function (name) { return row(name, ""); })); }
        return item;
      }));
    });
    return parts;
  }

  var shown = null;
  function draw(doc, source, note) {
    app.replaceChildren.apply(app, build(doc, note));
    app.setAttribute("data-source", source);
    shown = { doc: doc, source: source, note: note };
  }
  /* The answer to one live document: "shown", "unusable" (a different state
     version or shape), or "failed" (it passed the checks but could not be
     drawn). Every failure leaves the embedded state on screen. */
  function drawLive(doc) {
    try {
      if (!usable(doc)) { return "unusable"; }
      draw(doc, "live");
      return "shown";
    } catch (error) {
      return "failed";
    }
  }
  var notes = {
    unusable: "Showing the saved state: the live store did not match this page's state version.",
    failed: "Showing the saved state: the live store's answer could not be shown.",
    unread: "Showing the saved state: the live store could not be read."
  };
  function fallBack(reason) { draw(embedded, "embedded", notes[reason]); }

  draw(embedded, "embedded");
  /* Drawn again each half minute from what is shown, so running times and
     expected starts follow the page's clock on a quiet record. */
  if (typeof setInterval === "function") {
    setInterval(function () {
      try { draw(shown.doc, shown.source, shown.note); } catch (error) { /* the last drawing stays */ }
    }, 30000);
  }
  var store = globalThis.deliveryStateStore;
  /* A live store says whether its stream is connected; the page says so quietly. */
  var indicator = document.getElementById("live-status");
  if (isObject(store) && typeof store.onStatus === "function" && indicator) {
    store.onStatus(function (connected) {
      indicator.hidden = false;
      indicator.className = connected ? "status live" : "status down";
      indicator.textContent = connected ? "Live" : "Disconnected: showing the last state received";
    });
  }
  if (isObject(store) && typeof store.read === "function") {
    /* A pushed update is newer than whatever read() returns, so once one is
       shown the read's answer is ignored. */
    var pushed = false;
    Promise.resolve().then(function () { return store.read(); }).then(function (doc) {
      if (pushed) { return; }
      var result = drawLive(doc);
      if (result !== "shown") { fallBack(result); }
    }, function () {
      if (!pushed) { fallBack("unread"); }
    });
    /* A store that cannot subscribe still serves the read above. */
    try {
      if (typeof store.subscribe === "function") {
        store.subscribe(function (doc) {
          if (drawLive(doc) === "shown") { pushed = true; }
        });
      }
    } catch (error) {
      /* Nothing to undo: a document already pushed stays shown. */
    }
  }
})();
""".strip()


def _page_embed(document: object) -> str:
    """The document as JSON that cannot close or break out of its script element."""
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for raw, escaped in _PAGE_ESCAPES.items():
        text = text.replace(raw, escaped)
    return text


# The live adapter: the same page, fed by the live command's event stream. It
# loads nothing from anywhere but the server that served the page.
_LIVE_ADAPTER = """
(function () {
  "use strict";
  var grant = typeof location === "object" && /^#local-models=([0-9]+-[a-f0-9]{64})$/.exec(location.hash);
  if (grant) { history.replaceState(null, "", location.pathname); }
  var listeners = [];
  var statuses = [];
  var runs = [];
  function status(connected) { statuses.forEach(function (fn) { fn(connected); }); }
  var source = new EventSource("/events");
  source.addEventListener("document", function (event) {
    var doc;
    try { doc = JSON.parse(event.data); } catch (error) { return; }
    status(true);
    listeners.forEach(function (fn) { fn(doc); });
  });
  source.addEventListener("runs", function (event) {
    var said;
    try { said = JSON.parse(event.data); } catch (error) { return; }
    status(true);
    runs.forEach(function (fn) { fn(said); });
  });
  source.addEventListener("error", function () { status(false); });
  globalThis.deliveryStateStore = {
    read: function () { return fetch("/document").then(function (answer) { return answer.json(); }); },
    subscribe: function (fn) { listeners.push(fn); },
    onStatus: function (fn) { statuses.push(fn); },
    onRuns: function (fn) { runs.push(fn); }
  };
  if (grant) {
    /* Keep the bearer in this closure only. Never send it to a redirected URL. */
    var store = globalThis.deliveryStateStore, clear = [], request = 0, connected = true;
    var expires = Number(grant[1].split("-")[0]) * 1000;
    function revoke() {
      if (!grant) { return; }
      grant = null;
      clear.forEach(function (fn) { fn(); });
    }
    function current() {
      if (Date.now() >= expires) { revoke(); }
      return connected && Boolean(grant);
    }
    store.onLocalAccessLost = function (fn) { if (!current()) { fn(); } clear.push(fn); };
    store.localAccess = current;
    store.readLocalPage = function () {
      var number = ++request;
      return fetch(location.pathname, { cache: "no-store", mode: "same-origin", redirect: "error",
        headers: current() ? { "X-Local-Models": grant[1] } : {} }).then(function (answer) {
          if (number === request && (answer.status === 401 || answer.status === 403)) { revoke(); }
          return answer;
        });
    };
    /* Drop the old cut synchronously, even if no more requests complete. */
    statuses.push(function (live) {
      connected = live;
      if (!live) { clear.forEach(function (fn) { fn(); }); }
    });
    window.addEventListener("pagehide", revoke);
    document.addEventListener("visibilitychange", current);
    setTimeout(current, Math.min(2147483647, Math.max(0, expires - Date.now())));
    function update() { runs.forEach(function (fn) { fn({}); }); }
    document.addEventListener("DOMContentLoaded", update);
    setInterval(update, 10000);
  }
})();
""".strip()


def render_static_page(document: dict, *, live: bool = False, flags: tuple[str, ...] = (),
                       banner: str | None = None, machine: dict | None = None) -> str:
    """The page. `banner` is the supervisor's banner markup, given only when the view reads a status file."""
    adapter = f"<script>\n{_LIVE_ADAPTER}\n</script>\n" if live else ""
    document = with_across(with_waits(_told(document)))
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Delivery state</title>\n"
        f"<style>\n{_PAGE_STYLE}\n</style>\n"
        "</head>\n"
        "<body>\n"
        + "".join(f'<p role="alert"><strong>{html.escape(flag)}</strong></p>\n' for flag in flags)
        + (banner or "") + machine_markup(machine) +
        '<main id="app" data-source="embedded"></main>\n'
        '<p id="live-status" class="status" hidden></p>\n'
        f'<script type="application/json" id="delivery-state">{_page_embed(document)}</script>\n'
        f"{adapter}"
        f"<script>\n{_PAGE_PROGRAM}\n</script>\n"
        "</body>\n"
        "</html>\n"
    )


BUILTINS = {
    "markdown": render_markdown,
    "static-page": render_static_page,
}


class ConfigError(Exception):
    pass


def _fold(name: str) -> str:
    # Filesystems may ignore case and normalise Unicode, so compare names
    # the way the most permissive of them would.
    return unicodedata.normalize("NFC", name).casefold()


RESERVED_FOLDED = frozenset(_fold(name) for name in RESERVED)


def _safe_output(value: object) -> bool:
    if not isinstance(value, str) or not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    windows = PureWindowsPath(value)
    return (
        not path.is_absolute()
        and path.as_posix() == value
        and ".." not in path.parts
        and "." not in path.parts
        and not windows.drive
        and not windows.is_absolute()
        and _fold(path.parts[0]) not in RESERVED_FOLDED
        # Malformed recovery intents are set aside under numbered names too.
        and not _fold(path.parts[0]).startswith(_fold(RECOVERY_QUARANTINE))
    )


def _view_name(requested: str) -> str | None:
    """The output a ``/view/`` path names, each segment percent-decoded once, or None when a segment
    decodes to a separator: an encoded ``/`` is part of no output's name. Only a configured output
    is ever served, so anything else a path decodes to is refused when it is matched."""
    names = [urllib.parse.unquote(segment) for segment in requested.split("/")]
    return None if any("/" in name for name in names) else "/".join(names)


def _view_target(directory: Path, output: str) -> Path:
    """Where a view may be written, or a refusal when a link would carry it
    out of the state directory or onto a file the state tool owns.

    A view replaces its target, so a link at the target itself is replaced,
    never followed; only the folders above it and the target's identity matter.
    """
    root = directory.resolve()
    target = directory / output
    parent = target.parent.resolve()
    if parent != root and root not in parent.parents:
        raise OSError(f"{output} is outside the state directory")
    # A link back to the state directory must not create a reserved file
    # that does not exist yet, such as the runner's queue lock.
    if parent == root and _fold(target.name) in RESERVED_FOLDED:
        raise OSError(f"{output} is a name the state tool owns")
    if target.exists():
        for name in RESERVED:
            reserved = directory / name
            if reserved.exists() and os.path.samefile(target, reserved):
                raise OSError(f"{output} is the state tool's {name}")
    return target


def _argv(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(part, str) and part for part in value):
        raise ConfigError(f"{where}: argv must be a non-empty array of strings")
    return list(value)


def _timeout(entry: dict, where: str) -> int:
    value = entry.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_TIMEOUT_SECONDS:
        raise ConfigError(f"{where}: timeoutSeconds must be a whole number from 1 to {MAX_TIMEOUT_SECONDS}")
    return value


def _entries(config: dict, name: str) -> list[dict]:
    value = config.get(name, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ConfigError(f"{name} must be an array of objects")
    ids = [item.get("id") for item in value]
    for index, identifier in enumerate(ids):
        if not isinstance(identifier, str) or not identifier:
            raise ConfigError(f"{name}[{index}]: id must be a non-empty string")
    if len(ids) != len(set(ids)):
        raise ConfigError(f"{name}: ids must be unique")
    return value


def parse_config(config: object) -> tuple[list[dict], list[dict]]:
    """The renderers and publishers a ``state`` configuration declares."""
    if not isinstance(config, dict):
        raise ConfigError("the state configuration must be an object")
    # The binding schema is the one list of state fields, so a field it gains is never refused here.
    allowed = set(load_schema("orchestration-binding/1")["properties"]["state"]["properties"])
    unknown = sorted(set(config) - allowed)
    if unknown:
        raise ConfigError(f"unknown state configuration fields: {', '.join(unknown)}")
    age = config.get("snapshotMaxAgeSeconds")
    if age is not None and (not isinstance(age, int) or isinstance(age, bool) or age < 1):
        raise ConfigError("snapshotMaxAgeSeconds must be a whole number of seconds, at least 1")
    renderers = []
    outputs: set[str] = set()
    for index, entry in enumerate(_entries(config, "renderers")):
        where = f"renderers[{index}]"
        unknown = sorted(set(entry) - {"id", "builtin", "argv", "output", "timeoutSeconds"})
        if unknown:
            raise ConfigError(f"{where}: unknown fields: {', '.join(unknown)}")
        if ("builtin" in entry) == ("argv" in entry):
            raise ConfigError(f"{where}: give exactly one of builtin and argv")
        builtin = entry.get("builtin")
        if "builtin" in entry:
            if builtin not in BUILTINS:
                raise ConfigError(f"{where}: builtin must be one of {', '.join(sorted(BUILTINS))}")
            argv = None
        else:
            argv = _argv(entry["argv"], where)
        output = entry.get("output")
        if not _safe_output(output):
            raise ConfigError(f"{where}: output must be a relative path inside the state directory")
        if output in outputs:
            raise ConfigError(f"{where}: output {output} is already written by another renderer")
        outputs.add(output)
        renderers.append({"id": entry["id"], "argv": argv, "builtin": builtin, "output": output,
                          "timeout": _timeout(entry, where)})
    home = config.get("liveHome")
    # A built-in renderer's file never opts in to the live stream: the front page would be a 404.
    if home is not None and not any(renderer["id"] == home and renderer["argv"] is not None
                                    and renderer["output"].endswith(".html") for renderer in renderers):
        raise ConfigError("liveHome must be the id of a declared argv renderer whose output is an .html file")
    _parse_live_runs(config.get("liveRuns"), renderers)
    publishers = []
    for index, entry in enumerate(_entries(config, "publishers")):
        where = f"publishers[{index}]"
        if "kind" in entry and "argv" not in entry:
            # A publisher that runs nothing, which an earlier generation kept for the lead to post by hand.
            raise ConfigError(f"{where}: a publisher is an argv; one with a kind and no argv runs nothing; fix: name "
                              "the tracker publisher instead (run-delivery's lead-setup adds it)")
        unknown = sorted(set(entry) - {"id", "argv", "timeoutSeconds"})
        if unknown:
            raise ConfigError(f"{where}: unknown fields: {', '.join(unknown)}")
        publishers.append({"id": entry["id"], "argv": _argv(entry.get("argv"), where), "timeout": _timeout(entry, where)})
    return renderers, publishers


def _parse_live_runs(value: object, renderers: list[dict]) -> dict | None:
    """The runs page and the inventory command ``liveRuns`` declares, or None without it."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError("liveRuns must be an object with renderer and inventory")
    unknown = sorted(set(value) - {"renderer", "inventory"})
    if unknown:
        raise ConfigError(f"liveRuns: unknown fields: {', '.join(unknown)}")
    renderer = value.get("renderer")
    # As liveHome: the page it names is served live, so it is an argv renderer's HTML view.
    if not any(entry["id"] == renderer and entry["argv"] is not None and entry["output"].endswith(".html")
               for entry in renderers):
        raise ConfigError("liveRuns.renderer must be the id of a declared argv renderer whose output is an .html file")
    inventory = value.get("inventory")
    if not isinstance(inventory, dict):
        raise ConfigError("liveRuns.inventory must be an object with argv")
    unknown = sorted(set(inventory) - {"argv", "timeoutSeconds"})
    if unknown:
        raise ConfigError(f"liveRuns.inventory: unknown fields: {', '.join(unknown)}")
    if "argv" not in inventory:
        raise ConfigError("liveRuns.inventory: argv is required")
    argv = _argv(inventory["argv"], "liveRuns.inventory")
    timeout = _timeout({"timeoutSeconds": inventory.get("timeoutSeconds", INVENTORY_TIMEOUT_SECONDS)},
                       "liveRuns.inventory")
    output = next(entry["output"] for entry in renderers if entry["id"] == renderer)
    return {"renderer": renderer, "output": output, "argv": argv, "timeout": timeout}


def live_runs(config: object) -> dict | None:
    """The binding's ``liveRuns``, parsed, or None when it names none or the configuration is invalid."""
    try:
        renderers, _ = parse_config(config)
        return _parse_live_runs(config.get("liveRuns"), renderers) if isinstance(config, dict) else None
    except ConfigError:
        return None


@dataclass
class Outcome:
    """What one command did: its exit code (None when it never finished),
    the output kept, and whether anything was cut or left open."""

    exit_code: int | None
    stdout: bytes
    stderr: bytes
    truncated: bool
    stdout_open_after_exit: bool
    error: str | None


class _Capture(threading.Thread):
    """Drain one pipe, keeping at most ``limit`` bytes: the first ones, or the
    last ones when ``tail`` is set. Everything beyond is read and dropped, so
    the command never blocks on a full pipe and the wrapper's memory stays
    bounded."""

    def __init__(self, stream, limit: int, *, tail: bool = False) -> None:
        super().__init__(daemon=True)
        self.stream = stream
        self.limit = limit
        self.tail = tail
        self.kept = bytearray()
        self.truncated = False

    def run(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            while True:
                chunk = self.stream.read1(CHUNK_BYTES)
                if not chunk:
                    self.stream.close()
                    return
                if self.tail:
                    self.kept += chunk
                    if len(self.kept) > self.limit:
                        self.truncated = True
                        del self.kept[: len(self.kept) - self.limit]
                elif len(self.kept) < self.limit:
                    room = self.limit - len(self.kept)
                    self.kept += chunk[:room]
                    self.truncated = self.truncated or len(chunk) > room
                else:
                    self.truncated = True


def _feed(stream, document: bytes) -> None:
    # A command may exit, or never read its input; neither is an error here.
    with contextlib.suppress(OSError, ValueError):
        stream.write(document)
    with contextlib.suppress(OSError, ValueError):
        stream.close()


# The signals that end the wrapper. Each is recorded when it arrives, and while
# work is in progress it also unwinds that work, so running commands stop.
# How long a command is waited for between checks for a recorded signal.
WAIT_SLICE_SECONDS = 0.2
TERMINATING = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name))
_unwinding = True
# A test seam: "<point>:<SIGNAME>[,<SIGNAME>...][;<point>:...]" delivers those
# signals to the wrapper itself at each named point, so every interrupt window
# can be tested without relying on timing; "<SIGNAME>!" records one without
# raising, as when a raise is swallowed. Unset, it does nothing.
INTERRUPT_SEAM = "ORCHESTRATE_RENDER_INTERRUPT_AT"


class Interrupted(BaseException):
    """A terminating signal arrived while work was in progress."""

    def __init__(self, number: int) -> None:
        super().__init__(number)
        self.number = number


def _on_signal(number: int, frame: object) -> None:
    global _unwinding
    if not _received:
        _received.append(number)
    if _unwinding:
        # Only the first signal unwinds, so a second one never lands inside
        # the stopping of commands the first one started.
        _unwinding = False
        raise Interrupted(number)


def _defer() -> None:
    """Hold unwinding back while a step that cannot be interrupted runs.

    Only on the main thread, where signals land: a helper thread's step must
    never stop the main thread from unwinding. A helper thread learns of a
    signal from the recorded one, when it next waits.
    """
    global _unwinding
    if threading.current_thread() is threading.main_thread():
        _unwinding = False


def _resume() -> None:
    """Unwind now if a signal arrived while unwinding was held back."""
    global _unwinding
    if threading.current_thread() is not threading.main_thread():
        return
    _unwinding = True
    if _received:
        _unwinding = False
        raise Interrupted(_received[0])


def _seam(point: str) -> None:
    for step in os.environ.get(INTERRUPT_SEAM, "").split(";"):
        named, _, signal_names = step.partition(":")
        if named == point:
            for name in (signal_names or "SIGINT").split(","):
                if name.endswith("!"):
                    # A raise swallowed where Python cannot raise: the signal
                    # is recorded and nothing unwinds.
                    _record(getattr(signal, name[:-1]), None)
                else:
                    os.kill(os.getpid(), getattr(signal, name))


def _process_group() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _stop(process: subprocess.Popen) -> None:
    """Stop a command and every process it started."""
    _seam("stopping")
    with contextlib.suppress(OSError):
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        process.kill()


def _execute(argv: list[str], document: bytes, timeout: int, *, needs_stdout: bool = False,
             env: dict[str, str] | None = None) -> Outcome:
    """Run one argv with the document on stdin, bounded in time and memory.

    With ``needs_stdout``, a command whose stdout is still open after it exits
    is stopped with its group, since nothing more of its output will be used.
    """
    # A signal inside Popen, once the child is forked, would escape with the
    # child running and never stopped, so unwinding waits until it is known.
    _defer()
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, **env} if env else None, **_process_group()
        )
        # The child exists but nothing stops it yet: the window a signal
        # inside Popen falls into.
        _seam("spawning")
    except OSError as error:
        _resume()
        return Outcome(None, b"", b"", False, False, f"could not start: {error.strerror or error}")
    try:
        _resume()
        _seam("spawn")
        stdout = _Capture(process.stdout, VIEW_LIMIT_BYTES)
        # Enough bytes that the last ERROR_LIMIT characters survive decoding.
        stderr = _Capture(process.stderr, ERROR_BYTES, tail=True)
        feeder = threading.Thread(target=_feed, args=(process.stdin, document), daemon=True)
        for thread in (stdout, stderr, feeder):
            thread.start()
        try:
            _seam("wait")
            code = _wait(process, timeout)
        except subprocess.TimeoutExpired:
            _stop(process)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(DRAIN_SECONDS)
            return Outcome(None, bytes(stdout.kept), bytes(stderr.kept), stdout.truncated, False,
                           f"timed out after {timeout}s")
        # The process has exited; its output may still be in flight, or held
        # open by a child it left behind. Wait a bounded time for the rest.
        _seam("drain")
        deadline = time.monotonic() + DRAIN_SECONDS
        for thread in (stdout, stderr):
            thread.join(max(0.0, deadline - time.monotonic()))
        stdout_open = stdout.is_alive()
        if stdout_open and needs_stdout:
            _stop(process)
    except BaseException:
        # Interrupted or terminated at any point: the command is in its own
        # group, so the signal never reached it. Stop it before giving up.
        _stop(process)
        raise
    kept_err = bytes(stderr.kept)
    error = None
    if code != 0:
        detail = kept_err.decode("utf-8", errors="replace").strip()[-ERROR_LIMIT:]
        error = detail or f"exited with {code}"
    return Outcome(code, bytes(stdout.kept), kept_err, stdout.truncated, stdout_open, error)


def _wait(process: subprocess.Popen, timeout: float) -> int:
    """Wait for a command, checking between short slices for a recorded signal.

    A signal's raise can be swallowed where Python cannot raise, such as in a
    finalizer; the recorded signal still ends the wait at the next slice.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            return process.wait(max(0.0, min(WAIT_SLICE_SECONDS, deadline - time.monotonic())))
        except subprocess.TimeoutExpired:
            if _received:
                raise Interrupted(_received[0]) from None
            if time.monotonic() >= deadline:
                raise


def _write_atomically(path: Path, contents: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def _render_builtin(name: str, document: bytes) -> Outcome:
    """Draw a built-in view in this process, held to the same view limit."""
    try:
        # The Machine section is read live, as each view is drawn.
        view = BUILTINS[name](json.loads(document.decode("utf-8")), machine=machine_view()).encode("utf-8")
    except Exception as error:  # noqa: BLE001 - a view must never stop the others
        return Outcome(None, b"", b"", False, False, f"the built-in {name} view failed: {error}")
    if len(view) > VIEW_LIMIT_BYTES:
        return Outcome(0, view[:VIEW_LIMIT_BYTES], b"", True, False, None)
    return Outcome(0, view, b"", False, False, None)


def render(directory: Path, config: object, *, absent: bool = False,
           env: dict[str, str] | None = None, env_for: dict[str, dict[str, str]] | None = None) -> tuple[int, dict]:
    """Render every view and run every publisher. With ``absent``, the live server's call while the state
    directory holds no record, each argv view is given exactly the absent document and nothing else runs: a
    built-in view draws only a record, and there is nothing to publish. ``env`` is added to each argv view's
    environment, and ``env_for`` to the named renderer's alone."""
    try:
        renderers, publishers = parse_config(config)
    except ConfigError as error:
        return 2, {"ok": False, "code": "config_invalid", "error": str(error)}
    if absent:
        document = dumps({"spec": ABSENT_SPEC}).encode("utf-8")
        renderers = [renderer for renderer in renderers if renderer["argv"] is not None]
        publishers = []
    else:
        try:
            shown = with_story(show(directory), directory)
            document = dumps(shown).encode("utf-8")
        except StateError as error:
            return 2, {"ok": False, "code": error.code, "error": str(error)}

    rendered = []
    for renderer in renderers:
        if renderer["builtin"] is not None:
            outcome = _render_builtin(renderer["builtin"], document)
        else:
            argv = [part.replace("{stateDirectory}", str(directory.resolve())) for part in renderer["argv"]]
            own = {**(env or {}), **(env_for or {}).get(renderer["id"], {})}
            outcome = _execute(argv, document, renderer["timeout"], needs_stdout=True, env=own or None)
        error = outcome.error
        entry: dict = {"id": renderer["id"], "output": renderer["output"]}
        if outcome.truncated:
            # A cut view is a broken view: keep the previous one.
            entry["truncated"] = True
            error = error or f"the view exceeded {VIEW_LIMIT_BYTES} bytes and was not written"
        elif error is None and outcome.stdout_open_after_exit:
            error = (f"the renderer's output was still open {DRAIN_SECONDS:g}s after it exited, "
                     "so the view may be incomplete and was not written")
        entry["ok"] = error is None
        if error is None:
            try:
                _write_atomically(_view_target(directory, renderer["output"]), outcome.stdout)
            except OSError as failure:
                error = f"could not write the view: {failure.strerror or failure}"
                entry["ok"] = False
        if error is not None:
            entry["error"] = error
        rendered.append(entry)

    published = []
    for publisher in publishers:
        # A publisher's output is not used; a child it leaves holding the
        # output does not change how its exit is judged.
        # A publisher that keeps its own ledger keeps it beside the record it publishes.
        argv = [part.replace("{stateDirectory}", str(directory.resolve())) for part in publisher["argv"]]
        outcome = _execute(argv, document, publisher["timeout"])
        entry = {"exitCode": outcome.exit_code, "id": publisher["id"], "ok": outcome.error is None}
        if outcome.error is not None:
            entry["error"] = outcome.error
        published.append(entry)

    ok = all(entry["ok"] for entry in rendered)
    return (0 if ok else 1), {"ok": ok, "publishers": published, "renderers": rendered}


def emit(value: object) -> None:
    """Write ``value`` to stdout as ASCII JSON, whatever the console encoding."""
    text = json.dumps(value, indent=2, ensure_ascii=True, sort_keys=True) + "\n"
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("ascii"))
    sys.stdout.buffer.flush()


def _utf8(data: bytes, what: str) -> str:
    # A leading byte-order mark, as some Windows writers add, is accepted.
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ConfigError(f"{what} is not UTF-8") from None


def _load_config(args: argparse.Namespace) -> object:
    if args.binding is not None:
        try:
            binding = json.loads(_utf8(args.binding.read_bytes(), "the binding"))
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigError(f"could not read the binding: {error}") from None
        if not isinstance(binding, dict) or "state" not in binding:
            raise ConfigError("the binding declares no state member")
        return binding["state"]
    if args.state_config is not None:
        if args.state_config == "-":
            text = _utf8(sys.stdin.buffer.read(), "the state configuration on stdin")
        else:
            text = args.state_config
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise ConfigError(f"the state configuration is not JSON: {error}") from None
    return {"renderers": [dict(entry) for entry in DEFAULT_RENDERERS], "publishers": []}


def _interrupted(number: int) -> tuple[int, dict]:
    return 128 + number, {"code": "interrupted", "ok": False, "signal": signal.Signals(number).name}


def _watched() -> tuple[int, ...]:
    """The terminating signals the wrapper acts on: not those the parent ignored.

    An ignored signal is never blocked or read as pending, since some systems
    keep a blocked one pending even while it is ignored.
    """
    return tuple(number for number in TERMINATING if number not in _ignored)


def _pending() -> int | None:
    """A terminating signal held back by the block, if one arrived."""
    if not hasattr(signal, "sigpending"):
        return None
    pending = signal.sigpending()
    return next((number for number in _watched() if number in pending), None)


def _let_handlers_run() -> None:
    # CPython runs a pending Python-level handler when a function is entered
    # (and at loop iterations), so a signal another thread took just before
    # the block has its handler run by this call, where it only records it.
    for _ in range(2):
        pass


# ---------------------------------------------------------------------------
# The live view: re-render on every record write, and push to open pages

PLAN_FILE = "plan.json"  # The line map's plan chapter reads it; the record never names it.
# A running lead-suite's progress, which its fullHealth replaces as each unit finishes: a change redraws the line map.
SUITE_PROGRESS_FILE = "suite-progress.json"
# The folder beside the record holding each story's run as it goes, `<KEY>.json`: run-delivery's `gate` and `check` write it.
LANE_RUNS_FOLDER = "lane-runs"
LIVE_POLL_SECONDS = 0.25
# How often, at most, what moves without the record, the machine's claims, redraws the views.
LEDGER_PACE_SECONDS = 5.0
# The lease the lead's wait keeps beside the record while it runs.
LEAD_WAIT_FILE = "lead-wait.json"
LIVE_KEEPALIVE_SECONDS = 15.0
# An HTML view opts in to the live stream with this in its head.
LIVE_OPT_IN = '<meta name="delivery-state-live">'
# How often an open page asks whether the supervisor is still up, when the view reads a status file.
SUPERVISOR_POLL_MS = 5000

# The banner's own script: it asks the view for the banner and shows or clears it, so an open page follows the
# supervisor without a reload. Loaded only when the view reads a status file.
_SUPERVISOR_WATCH = """
(function () {
  "use strict";
  function show(text) {
    var banner = document.getElementById("supervisor-banner");
    if (!banner) { return; }
    banner.textContent = text || "";
    banner.hidden = !text;
  }
  function ask() {
    fetch("/supervisor", { cache: "no-store" })
      .then(function (answer) { return answer.json(); })
      .then(function (said) { show(said.banner); })
      .catch(function () {});
  }
  setInterval(ask, %d);
})();
""".strip() % SUPERVISOR_POLL_MS


def _pid_runs(pid: object) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# Why updates stopped, as a person reads it, by the reason the status file records. The status file's own `said` is
# the lead's wording and may name a command, so the banner never shows it; a reason it doesn't know is left unsaid.
BANNER_REASONS = {"close": "the delivery closed", "replaced": "a new record replaced this one",
                  "held": "the lead stopped them to close the delivery", "upgrade": "they're restarting on a newer version",
                  "signal": "they were stopped from outside"}


def banner_moment(at: object) -> str:
    """When updates stopped, as a person says it ("on Nov 11 at 10:05 UTC"); the recorded text when it isn't a time."""
    if not isinstance(at, str) or not at:
        return ""
    try:
        moment = datetime.datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(datetime.timezone.utc)
    except ValueError:
        return f" at {at}"
    return f" on {moment.strftime('%b')} {moment.day} at {moment.strftime('%H:%M')} UTC"


def supervisor_banner(status_file: Path | None) -> str | None:
    """What the page says of the supervisor, from the status file it writes, in a person's words: nothing while the file
    says `running` and its pid runs; that updates stopped, when and, for a reason it knows, why, once it says `stopped`;
    and that they stopped without warning when it says `running` for a pid that no longer runs. People never restart it
    by hand, so where it can restart the banner says the lead does, and names neither the command nor the pid."""
    if status_file is None:
        return None
    try:
        status = json.loads(Path(status_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(status, dict):
        return None
    restart = status.get("restart")
    why = status.get("why")
    # A stop on the way to closing the delivery doesn't come back, so only other stops say the lead restarts them.
    tail = " The lead restarts them." if isinstance(restart, str) and restart and why not in ("close", "held") else ""
    if status.get("state") == "running":
        if _pid_runs(status.get("pid")):
            return None
        return "Updates stopped without warning." + tail
    if status.get("state") == "stopped":
        reason = BANNER_REASONS.get(why) if isinstance(why, str) else None
        return f"Updates stopped{banner_moment(status.get('at'))}" + (f": {reason}." if reason else ".") + tail
    return None


def _banner_markup(status_file: Path | None) -> str:
    """The banner element and its script; empty without a status file, so such a page is as it was."""
    if status_file is None:
        return ""
    text = supervisor_banner(status_file)
    hidden = "" if text else " hidden"
    return (f'<p role="alert" id="supervisor-banner" style="font-weight:bold"{hidden}>{html.escape(text or "")}</p>\n'
            f"<script>\n{_SUPERVISOR_WATCH}\n</script>\n")


def _common_directory(repository: Path) -> Path | None:
    """The repository's git common directory, shared by all its worktrees, or None outside a repository."""
    try:
        found = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=repository, capture_output=True,
                               text=True, check=False)
    except OSError:
        return None
    if found.returncode != 0 or not found.stdout.strip():
        return None
    common = Path(found.stdout.strip())
    return (common if common.is_absolute() else Path(repository) / common).resolve()


def _registry(repository: Path) -> Path | None:
    """The folder deliveries on this machine register in, beside the repository's git common directory."""
    common = _common_directory(repository)
    return None if common is None else common / "agent-skills" / "deliveries"


def _peer_words(entry: dict) -> str:
    """A registered peer as the page lists it: its supervisor, its lead checkout, and what its queue is checking and
    has queued, read from its record."""
    pid = entry.get("pid")
    status = ("no supervisor" if pid is None else f"live, pid {pid}" if _pid_runs(pid)
              else f"stale: its supervisor, pid {pid}, isn't running")
    said = f"{entry['key']} ({status}; led from {entry.get('lead')})"
    try:
        state = json.loads((Path(entry["state"]) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict):
        return f"{said}: its record {entry['state']} can't be read"
    current = ((state.get("meta") or {}).get("checking") or {}).get("now")
    checking = current.get("subject") if isinstance(current, dict) else None
    queued = [item.get("subject") for item in state.get("queue") or [] if isinstance(item, dict)
              and item.get("stage") in ("queued", "syncing", "synced", "checked") and item.get("subject") != checking]
    return f"{said}: checking {checking or 'nothing'}; queued {', '.join(queued) or 'nothing'}"


def peer_lines(directory: Path, repository: Path | None) -> tuple[str | None, list[str], str | None]:
    """This record's base, the deliveries registered on it other than this one (an entry that can't be read is
    named as unreadable), and its merge slot's holder and since when while the holder's pid runs. This record's own
    entry, the one naming its folder, says which base: none, and nothing is listed."""
    folder = _registry(repository) if repository is not None else None
    if folder is None or not folder.is_dir():
        return None, [], None
    entries, unreadable = [], []
    for path in sorted(folder.glob("*.json")):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            entry = None
        if not (isinstance(entry, dict) and all(isinstance(entry.get(name), str) and entry[name]
                                                for name in ("key", "base", "state"))
                and (entry.get("pid") is None or (isinstance(entry["pid"], int) and not isinstance(entry["pid"], bool)))):
            unreadable.append(f"{path.name}: unreadable")
            continue
        entries.append(entry)
    own = Path(directory).resolve()
    mine = next((entry for entry in entries if Path(entry["state"]).resolve() == own), None)
    if mine is None:
        return None, [], None
    base = mine["base"]
    lines = [_peer_words(entry) for entry in entries if entry is not mine and entry["base"] == base] + unreadable
    holder = None
    try:
        said = slot_holder(merge_slot_path(repository, base))
    except StateError:
        said = None
    if said and _pid_runs(said.get("pid")):
        holder = (f"held by {said.get('delivery') or 'an unnamed delivery'} (pid {said['pid']}, since "
                  f"{said.get('since') or 'an unrecorded time'})")
    return base, lines, holder


def peers_markup(directory: Path, repository: Path | None) -> str:
    """The peers section of the built-in page: empty for a delivery alone on its base whose merge slot is free."""
    base, lines, holder = peer_lines(directory, repository)
    if base is None or not (lines or holder):
        return ""
    rows = "".join(f"<li>{html.escape(line)}</li>\n" for line in lines) or "<li>no other delivery</li>\n"
    slot = f"{base}'s merge slot is " + (holder or "free")
    return (f'<section id="peers">\n<h2>Deliveries on {html.escape(base)}</h2>\n<ul>\n{rows}</ul>\n'
            f"<p>{html.escape(slot)}</p>\n</section>\n")


def _model_grant(secret: bytes, name: str, expires: int) -> str:
    signature = hmac.digest(secret, f"{expires}:{name}".encode(), "sha256")
    return f"{expires}-{signature.hex()}"


def _model_link(common: Path, page: Path) -> dict:
    """Only an owner can read a server's key. Use the address it recorded, never a caller's URL."""
    page = page.resolve(strict=True)
    for entry in verified_entries(common):
        folder = Path(entry["stateDirectory"])
        if not page.is_relative_to(folder) or not _is_loopback(entry["host"]):
            continue
        path = Path(entry["entry"]).with_suffix(".models")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                continue
            server = json.load(stream)
        if not all(server[k] == entry[k] for k in ("pid", "host", "port", "stateDirectory")):
            continue
        name = page.relative_to(folder).as_posix()
        address = _address(server["host"], server["port"])
        grant = _model_grant(bytes.fromhex(server["key"]), name, int(time.time()) + 1800)
        url = urllib.parse.urlsplit("http://localhost/")._replace(
            netloc=address, path="/view/" + urllib.parse.quote(name), fragment="local-models=" + grant)
        return {"local": url.geturl()}
    raise ValueError("No local server")


def _consultations(common, observer, deliveries):
    folder = common / "model-selection"
    if not deliveries or folder.is_symlink():
        return
    for path in sorted(folder.glob("consult-*.json")):
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 262144:
                continue
            data = json.loads(path.read_bytes())
            binding = data["binding"]
            delivery, story = binding["delivery"], observer.token(binding["story"])
            if delivery not in deliveries or data["phase"] not in ("pending", "closed"):
                continue
            outcome = "pending"
            if data["phase"] == "closed":
                outcome = observer.choice(data.get("outcome", "unknown"),
                                          "unknown advice timeout failed disagreement interrupted unqualified stale no-stronger-pair")
                if "endedAt" in data and observer.integer(data["endedAt"]) <= time.time_ns() // 1000000 - observer.MONTH:
                    continue
            decision = data.get("decision", {})
            yield dict(delivery=delivery, story=story, obligation=observer.token(binding["obligation"]),
                       assessment=observer.choice(decision.get("assessment", "unknown"), observer.CLASSES + " unknown"),
                       outcome=outcome)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            continue


def _local_models(common: Path, page: str) -> dict:
    """The live response only. The record, rendered files, run summaries and archive never hold this block."""
    def embedded(name):
        match = re.search('<script type="application/json" id="delivery-' + name + '">([^<]*)</script>', page)
        return json.loads(match[1]) if match else {}

    state = embedded("state").get("state", {})
    meta = state.get("meta", {})
    shared = meta.get("collab")
    parent = meta.get("trackerParent") or (shared.get("key") if isinstance(shared, dict) else None)
    run_ids = {row.get("runId") for row in embedded("run-page").get("runs", [])}
    if state:
        run_ids.update(embedded("runs"))
        for key in ("planned", "queue", "lanes"):
            run_ids.update(row.get("runId") for row in state.get(key, []))
    run_ids.discard(None)
    if not (parent or run_ids or isinstance(shared, dict)):
        return {}
    spec = importlib.util.spec_from_file_location("model_observation", Path(__file__).resolve().parents[2]
                                                 / "compound-delivery-kernel/scripts/model_observation.py")
    observer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(observer)
    rows = {}
    try:
        directory = os.open(common / "model-observations", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        pass
    else:
        try:
            observer.private(directory, observer.stat.S_ISDIR)
            rows = observer.read_store(directory)
        finally:
            os.close(directory)
    cutoff = time.time_ns() // 1000000 - observer.MONTH
    attempts = []
    for row in rows.values():
        if row["receipt"] and row["receipt"]["endedAt"] <= cutoff:
            continue
        if state and row.get("delivery"):
            if parent != row["delivery"]:
                continue
        elif row.get("run") not in run_ids:
            continue
        attempts.append(row)
    pairs = {(row.get("delivery"), row.get("story") or row["subject"]) for row in attempts}
    deliveries = {parent} if parent else {delivery for delivery, _ in pairs if delivery}
    advice = [row for row in _consultations(common, observer, deliveries)
              if parent or (row["delivery"], row["story"]) in pairs]
    if not attempts and not advice and not isinstance(shared, dict):
        return {}
    return dict(**observer.evidence(attempts), consultations=advice, delivery=parent, coverage="incomplete")


def _with_local_models(common: Path | None, page: str) -> str:
    if common is not None and ('id="delivery-run-page"' in page or 'id="delivery-runs"' in page):
        try:
            models = _local_models(common, page)
            if models:
                encoded = json.dumps(models, ensure_ascii=True).replace("<", "\\u003c")
                block = f'<script type="application/json" id="delivery-models">{encoded}</script>'
                return page.replace("</head>", block + "\n</head>", 1)
        except Exception:  # Optional evidence must never prevent a live page from opening.
            pass
    return page


class LiveView:
    """The latest valid document, re-read and re-rendered when the record or the run store changes."""

    def __init__(self, directory: Path, config: object, status_file: Path | None = None,
                 repository: Path | None = None, common: Path | None = None, binding: Path | None = None) -> None:
        self.directory = Path(directory)
        self.config = config
        # The supervisor's status file, re-read on every page served; None leaves the pages as they were.
        self.status_file = status_file
        # The repository whose registry lists this record's peers, read on every page served; None lists none.
        self.repository = repository
        self.changed = threading.Condition()
        self.generation = 0
        self.document: dict | None = None
        self.encoded = b""
        self.fingerprint: bytes | None = None
        self.plan_seen: object = None
        # The binding's liveRuns, and the store its inventory named at start: None while not watched.
        self.live_runs = live_runs(config)
        self.runs_dir: Path | None = None
        self.runs_generation = 0
        self.store_seen: object = None
        # The git common directory whose entries name the plan previews the runs page lists; None lists none.
        self.common = common
        self.model_key = secrets.token_bytes(32)
        self.previews_seen: list | None = None
        # What a program member's crumb was last drawn from (`program_key`).
        self.program_seen: object = None
        # The binding the server was started with, which the program route passes on; None reads the main checkout's.
        self.binding = Path(binding).resolve() if binding is not None else None
        self._programs: Path | None = None
        # Whether the views were last drawn with no record, so a record that goes is drawn once as absent.
        self.absent_drawn = False
        self.refreshed = False
        # What the views were last drawn from that moves without the record, and when: it redraws them at its own pace.
        self.paced_seen: object = None
        self.paced_at = float("-inf")
        self.clock = time.monotonic
        self.stopping = threading.Event()

    def watch_runs(self) -> None:
        """Read the store's folder from the inventory, once: bounded by its timeout, and never fatal."""
        if self.live_runs is not None:
            self.runs_dir = runs_directory(self.live_runs)

    def record_key(self) -> tuple:
        keys = []
        for name in (CHANGES_FILE, STATE_FILE, JOURNAL_FILE, PEER_WAITS_FILE, PLAN_FILE, SUITE_PROGRESS_FILE):
            if name == PLAN_FILE:
                # The waits on other deliveries go when their file goes stale, though nothing writes it.
                keys.append(fresh_peer_waits(self.directory) is not None)
            try:
                stat = (self.directory / name).stat()
                keys.append((stat.st_size, stat.st_mtime_ns))
            except OSError:
                keys.append(None)
        return tuple(keys)

    def store_key(self) -> object:
        """The run store as sizes and times: its folder, every folder in it and their files, never opened.
        None without liveRuns; "unwatched" while the inventory named no store or its folder can't be read."""
        if self.live_runs is None:
            return None
        if self.runs_dir is None:
            return "unwatched"
        try:
            top = self.runs_dir.stat()
        except OSError:
            return "unwatched"
        keys = [("", top.st_size, top.st_mtime_ns)]
        for folder, folders, files in os.walk(self.runs_dir):
            folders.sort()
            for name in [*folders, *sorted(files)]:
                path = os.path.join(folder, name)
                try:
                    stat = os.stat(path, follow_symlinks=False)
                except OSError:
                    continue  # gone between the listing and the look: the next tick sees it
                keys.append((os.path.relpath(path, self.runs_dir), stat.st_size, stat.st_mtime_ns))
        return tuple(keys)

    def previews_key(self) -> object:
        """The live servers' entries as names, sizes, times and whether each one's pid runs, with each preview's
        preview.json as size and time: what moves when a preview starts, stops, dies or is rebuilt. None without
        liveRuns or entries."""
        folder = _entries_folder(self.common) if self.live_runs is not None else None
        if folder is None:
            return None
        keys = []
        try:
            paths = sorted(folder.glob("*.json"))
        except OSError:
            return ()
        for path in paths:
            try:
                stat = path.stat()
                entry = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                keys.append((path.name, None))
                continue
            if not isinstance(entry, dict):
                keys.append((path.name, None))
                continue
            key = [path.name, stat.st_size, stat.st_mtime_ns, _pid_runs(entry.get("pid"))]
            if entry.get("preview") is True and isinstance(entry.get("stateDirectory"), str):
                try:
                    said = (Path(entry["stateDirectory"]) / PREVIEW_FILE).stat()
                    key.append((said.st_size, said.st_mtime_ns))
                except OSError:
                    key.append(None)
            keys.append(tuple(key))
        return tuple(keys)

    def previews(self) -> list[dict]:
        """The plan previews the runs page lists: none without liveRuns."""
        return plan_previews(self.common) if self.live_runs is not None else []

    def watch_key(self) -> tuple:
        return (*self.record_key(), self.store_key(), self.previews_key())

    def ledger_key(self) -> tuple:
        """The machine's live claims as their files' names, sizes and times, and its capacity setting's: what moves when
        a claim starts, ends or changes. A file nobody holds is a claim whose process died, so it counts as gone. The
        files are only looked at: `machine_view` alone reads them, under the ledger's lock."""
        machine = _machine_module()
        folder = machine.machine_directory()
        keys: list = []
        try:
            paths = sorted((folder / machine.CLAIMS).glob("*.json"))
        except OSError:
            paths = []
        for path in [*paths, folder / machine.CAPACITY_FILE]:
            try:
                stat = path.stat()
            except OSError:
                continue
            if path.name == machine.CAPACITY_FILE or machine._held(path):
                keys.append((path.name, stat.st_size, stat.st_mtime_ns))
        return tuple(keys)

    def lane_runs_key(self) -> tuple:
        """The files that say where each lane's run is, as names, sizes and times: what moves when a run starts, gets
        further or ends. Never opened here; the lock beside each says nothing."""
        keys = []
        for path in sorted((self.directory / LANE_RUNS_FOLDER).glob("*.json")):
            with contextlib.suppress(OSError):
                stat = path.stat()
                keys.append((path.name, stat.st_size, stat.st_mtime_ns))
        return tuple(keys)

    def paced_key(self) -> tuple:
        """Everything that moves without the record and redraws the views at most once every `LEDGER_PACE_SECONDS`: the
        ledger's claims, the limits a live wait reports, for one core as only their moving matters, and the lanes' runs.
        A further such source joins this tuple, and nothing else."""
        return self.ledger_key(), wait_limits(self.directory, 1), self.lane_runs_key()

    def paced_due(self) -> bool:
        return self.clock() - self.paced_at >= LEDGER_PACE_SECONDS and self.paced_key() != self.paced_seen

    def drew_a_busy_ledger(self) -> bool:
        """Whether a view just drawn says another process held the ledger, which no claim's file shows the end of. Read
        from what draws the machine alone, the built-in views' section and the line map's block, whose own marks no
        text of the record's can hold: each view escapes them."""
        busy = {"unavailable": LEDGER_BUSY}
        said = (machine_markup(busy).encode(), "\n".join(["", *machine_markdown(busy)]).encode())
        block = re.compile(rb'<script type="application/json" id="delivery-machine">[^<]*"unavailable":"'
                           + re.escape(LEDGER_BUSY.encode()) + rb'"[^<]*</script>')
        for renderer in _live_renderers(_views_only(self.config)):
            with contextlib.suppress(OSError):
                drawn = _view_target(self.directory, renderer["output"]).read_bytes()
                if block.search(drawn) or any(words in drawn for words in said):
                    return True
        return False

    def runs_watched(self, store: object) -> bool:
        return store is not None and store != "unwatched"

    def read(self) -> dict | None:
        """The record, or None while it cannot be read: half-written, unreadable, or not yet there."""
        try:
            # An open page takes each lane's line from here. A drawn line map works out its own, and the built-in views
            # say none, so the document they are given has no `laneLines`.
            return with_lane_lines(with_story(show(self.directory), self.directory))
        except (StateError, OSError, ValueError):
            return None

    def absent(self) -> bool:
        """Whether the state directory holds no record at all, as against one caught half-written."""
        return not (self.directory / STATE_FILE).exists()

    def programs(self) -> Path | None:
        """The folder of the hubs program-view keeps, as delivery-views resolves it from the binding the program route
        passes: this server's, or the main checkout's own. Resolved once; None without a git common directory."""
        if self.common is None:
            return None
        if self._programs is None:
            binding = self.binding or self.common.parent / ".agents/orchestration.json"
            try:
                read = json.loads(binding.read_bytes().decode("utf-8-sig"))
            except (OSError, UnicodeError, ValueError, RecursionError):
                read = {}
            self._programs = _views_common().programs_folder(self.common.parent, read)
        return self._programs

    def program_key(self) -> object:
        """What a program member's crumb is drawn from, as sizes and times, never opened: the hubs program-view keeps
        in the one programs folder, and the live servers' entries, which name its neighbours' addresses. None without
        a git common directory."""
        if self.common is None:
            return None
        keys = []
        folder = _entries_folder(self.common)
        programs = self.programs()
        try:
            paths = (sorted(programs.glob("*/program.json")) if programs is not None else []) + sorted(folder.glob("*.json"))
        except OSError:
            return None
        for path in paths:
            try:
                stat = path.stat()
                keys.append((str(path), stat.st_size, stat.st_mtime_ns))
            except OSError:
                keys.append((str(path), None))
        return tuple(keys)

    def refresh(self) -> bool | None:
        """Re-render the views when the record, the run store or, at its own pace, the machine moved, then push: the
        record to open pages, or that what they read of the runs or the machine moved. None when a record is there but
        could not be read."""
        shown = self.read()
        absent = shown is None and self.absent()
        if shown is None and not absent:
            return None
        encoded = (json.dumps(shown, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
                   if shown is not None else None)
        # The whole document, so a record replaced at the same version still counts as moved.
        record_moved = encoded != self.fingerprint if not absent else not self.absent_drawn
        plan = self.record_key()[-1]
        store = self.store_key()
        store_moved = self.refreshed and store != self.store_seen
        previews = self.previews()
        previews_moved = self.refreshed and previews != self.previews_seen
        program = self.program_key()
        paced = self.paced_key()
        paced_moved = self.refreshed and not absent and paced != self.paced_seen
        if (self.refreshed and not record_moved and not store_moved and not previews_moved and plan == self.plan_seen
                and program == self.program_seen and not (paced_moved and self.paced_due())):
            if absent:
                # With no record no view draws the machine, so its claims are taken as seen.
                self.paced_seen, self.paced_at = paced, self.clock()
            return False
        self.refreshed, self.plan_seen, self.store_seen, self.absent_drawn = True, plan, store, absent
        self.previews_seen, self.program_seen = previews, program
        # Views first, then the pushes: a page told of a change finds the views that show it.
        env = ({RUNS_FLAG: "watched" if self.runs_watched(store) else "unwatched"}
               if self.live_runs is not None else None)
        if self.common is not None and not absent:
            # The live servers up now, as the hub's route names them, so a program member's crumb links its neighbours'
            # live views. Empty, rather than unset, while there is none.
            servers = [{"stateDirectory": entry["stateDirectory"], "live": _address(entry["host"], entry["port"])}
                       for entry in verified_entries(self.common) if isinstance(entry.get("stateDirectory"), str)]
            env = {**(env or {}), LIVE_SERVERS_FLAG: json.dumps(servers, ensure_ascii=True, sort_keys=True) if servers else ""}
        # Empty, rather than unset, while there is none, so nothing the server inherited stands in for the list.
        env_for = ({self.live_runs["renderer"]: {PREVIEWS_FLAG: json.dumps(previews, ensure_ascii=True,
                                                                           sort_keys=True) if previews else ""}}
                   if self.live_runs is not None else None)
        with contextlib.suppress(Exception):
            render(self.directory, _views_only(self.config), absent=absent, env=env, env_for=env_for)
        # Drawn while another process held the ledger, the views are drawn again as soon as the pace allows.
        self.paced_seen, self.paced_at = None if self.drew_a_busy_ledger() else paced, self.clock()
        with self.changed:
            if absent and self.document is not None:
                # A record that went: the front page is the runs page again, and no page is sent it.
                self.document, self.encoded, self.fingerprint = None, b"", None
            elif record_moved and not absent:
                self.document, self.encoded, self.fingerprint = shown, encoded, encoded
                self.generation += 1
            if store_moved or previews_moved or paced_moved:
                # The runs page lists the previews, and the line map draws the machine: a page showing either reads
                # itself again.
                self.runs_generation += 1
            self.changed.notify_all()
        return True

    def look(self, seen: object) -> object:
        """One look at everything watched, drawing what moved since `seen`; what the next look compares with."""
        key = self.watch_key()
        try:
            if key == seen and not self.paced_due():
                return seen
            # Settled only once the record read cleanly, or is not there; otherwise look again next tick.
            return key if self.refresh() is not None else seen
        except Exception:  # noqa: BLE001 - the watcher outlives any one bad read
            return seen

    def watch(self) -> None:
        seen = None
        try:
            _seam("watch-start")
            while not self.stopping.wait(LIVE_POLL_SECONDS):
                seen = self.look(seen)
        except BaseException:
            # Interrupted: stop serving with it, rather than leave pages on a dead stream.
            self.stop()
            raise

    def stop(self) -> None:
        self.stopping.set()
        with self.changed:
            self.changed.notify_all()


def runs_directory(declared: dict) -> Path | None:
    """The run store's folder, as the inventory names it in ``runsDir``: None when the inventory fails, passes its
    timeout, prints no such folder, or names one that can't be read."""
    outcome = _execute([*declared["argv"], "list", "--json"], b"", declared["timeout"], needs_stdout=True)
    if outcome.error is not None or outcome.truncated:
        return None
    try:
        named = json.loads(outcome.stdout.decode("utf-8")).get("runsDir")
    except (ValueError, AttributeError):
        return None
    if not isinstance(named, str) or not named:
        return None
    # A relative store is the server's own folder's: it never changes folder, so this is where it stays.
    folder = Path(named).absolute()
    try:
        os.listdir(folder)
    except OSError:
        return None
    return folder


def _live_handler(view: LiveView, accepts: Callable[[str], bool], flags: tuple[str, ...] = (),
                  health: dict | None = None) -> type:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
            return

        def _plain(self, code: int, body: bytes, kind: str = "text/plain; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - the base class's name
            # The record is only for pages on the host and port it serves: a
            # page from anywhere else that renamed itself to reach it is refused.
            if not accepts(self.headers.get("Host") or ""):
                self._plain(403, b"refused: this view serves only its own host and port\n")
                return
            path = self.path.split("?", 1)[0]
            home = _live_home(view.config)
            with view.changed:
                recorded = view.document is not None
            if path in ("/", "/index.html") and not recorded and view.live_runs is not None:
                # No record: the runs page is the front page until one reads cleanly.
                self._view(view.live_runs["output"])
            elif path in ("/", "/index.html") and home is not None:
                self._view(home)
            elif path in ("/", "/index.html"):
                with view.changed:
                    document = view.document
                if document is None:
                    self._plain(503, b"the record is not readable yet\n")
                    return
                page = render_static_page(document, live=True, flags=flags,
                                          banner=_banner_markup(view.status_file)
                                          + peers_markup(view.directory, view.repository),
                                          machine=machine_view()).encode("utf-8")
                self._plain(200, page, "text/html; charset=utf-8")
            elif path == "/document":
                with view.changed:
                    encoded = view.encoded
                self._plain(200 if encoded else 503, encoded or b"{}", "application/json")
            elif path == "/events":
                self._events()
            elif path == "/health":
                self._plain(200, json.dumps(health or {}, ensure_ascii=True, sort_keys=True).encode("ascii"),
                            "application/json")
            elif path == "/supervisor" and view.status_file is not None:
                said = json.dumps({"banner": supervisor_banner(view.status_file)}, ensure_ascii=True)
                self._plain(200, said.encode("ascii"), "application/json")
            elif path.startswith("/program/"):
                # A program's hub, drawn on request by delivery-views' render.py from the program.json program-view
                # keeps in the main checkout, each member's state read from its record as it is now. Only a plain
                # folder name is matched. The page checks back with the tag of what it was drawn from: a 304 while
                # program.json, every member's record and the minute stand still.
                name = urllib.parse.unquote(path[len("/program/"):].rstrip("/"))
                drawer = Path(__file__).resolve().parents[2] / "delivery-views" / "scripts" / "render.py"
                if view.common is None or not drawer.is_file() or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", name):
                    self._plain(404, b"not found\n")
                    return
                servers = json.dumps([{"stateDirectory": entry["stateDirectory"], "live": _address(entry["host"], entry["port"])}
                                      for entry in verified_entries(view.common) if isinstance(entry.get("stateDirectory"), str)])
                ask = [sys.executable, "-B", str(drawer), "program", "--folder", name,
                       *(["--binding", str(view.binding)] if view.binding is not None else [])]
                env = {**os.environ, "DELIVERY_LIVE_SERVERS": servers}
                try:
                    tagged = subprocess.run([*ask, "--stamp"], cwd=view.common.parent, env=env, capture_output=True,
                                            timeout=30, check=False)
                    tag = f'"{tagged.stdout.decode("ascii", "replace").strip()}"' if tagged.returncode == 0 else None
                    if tag is not None and self.headers.get("If-None-Match") == tag:
                        self.send_response(304)
                        self.send_header("ETag", tag)
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        return
                    drawn = subprocess.run(ask, cwd=view.common.parent, env=env, capture_output=True, timeout=60,
                                           check=False) if tag is not None else None
                except (OSError, subprocess.SubprocessError):
                    drawn = None
                page = drawn.stdout.decode("utf-8", "replace") if drawn is not None and drawn.returncode == 0 else ""
                if LIVE_OPT_IN not in page:
                    self._plain(503, b"the hub is not built: run-delivery program-view builds it from the program plan\n")
                    return
                body = page.replace(LIVE_OPT_IN, LIVE_OPT_IN + f"\n<script>\n{_LIVE_ADAPTER}\n</script>", 1).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("ETag", tag)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            elif path.startswith("/view/"):
                # A browser encodes an output's name; only a configured output is ever matched.
                name = _view_name(path[len("/view/"):])
                if name is None:
                    self._plain(404, b"not found\n")
                else:
                    self._view(name)
            else:
                self._plain(404, b"not found\n")

        def _view(self, name: str) -> None:
            outputs = {renderer["output"] for renderer in _live_renderers(view.config)}
            if name not in outputs or not name.endswith(".html"):
                self._plain(404, b"not found\n")
                return
            try:
                page = (view.directory / name).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                self._plain(503, b"the view is not rendered yet\n")
                return
            if LIVE_OPT_IN not in page:
                self._plain(404, b"this view does not opt in to the live stream\n")
                return
            page = page.replace(LIVE_OPT_IN, LIVE_OPT_IN + f"\n<script>\n{_LIVE_ADAPTER}\n</script>", 1)
            grant = self.headers.get("X-Local-Models", "")
            match = re.fullmatch(r"([0-9]{1,12})-[a-f0-9]{64}", grant)
            if (match and _is_loopback(self.server.server_address[0]) and int(match[1]) > time.time()
                    and hmac.compare_digest(grant, _model_grant(view.model_key, name, int(match[1])))):
                page = _with_local_models(view.common, page)
            banner = _banner_markup(view.status_file)
            if banner:
                opened = re.search(r"<body[^>]*>", page, re.I)
                at = opened.end() if opened else len(page)
                page = page[:at] + "\n" + banner + page[at:]
            self._plain(200, page.encode("utf-8"), "text/html; charset=utf-8")

        def _events(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            sent = -1
            # A page that connects reads the runs itself: it is told only of a move after it connected.
            with view.changed:
                runs_sent = view.runs_generation
            try:
                while not view.stopping.is_set():
                    with view.changed:
                        if (view.generation == sent or not view.encoded) and view.runs_generation == runs_sent:
                            view.changed.wait(LIVE_KEEPALIVE_SECONDS)
                        generation, encoded, runs = view.generation, view.encoded, view.runs_generation
                    if view.stopping.is_set():
                        break
                    said = False
                    if generation != sent and encoded:
                        # Only the latest is sent: a burst of writes reaches a page as one update.
                        self.wfile.write(b"event: document\ndata: " + encoded + b"\n\n")
                        sent, said = generation, True
                    if runs != runs_sent:
                        # Likewise for the runs: a burst of store writes is one move.
                        self.wfile.write(b"event: runs\ndata: " + json.dumps({"generation": runs}).encode("ascii")
                                         + b"\n\n")
                        runs_sent, said = runs, True
                    if not said:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

    return Handler


def _live_flags(directory: Path, config: object, given: bool) -> tuple[str, ...]:
    """What the live view is missing against what this repository configures, in words for its reader."""
    if _live_home(config) is not None:
        return ()
    if given:
        html_views = [renderer["id"] for renderer in _live_renderers(config)
                      if renderer["argv"] is not None and renderer["output"].endswith(".html")]
        if html_views:
            return (f"This live view has no configured home: the binding names no liveHome, so the built-in page is "
                    f"showing instead of {html_views[0]}.",)
        return ()
    for folder in (Path.cwd(), *Path.cwd().parents, directory.resolve(), *directory.resolve().parents):
        try:
            binding = json.loads((folder / ".agents/orchestration.json").read_bytes().decode("utf-8-sig"))
            home = binding["state"]["liveHome"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(home, str) and home:
            return (f"This live view was started without its binding, so the built-in page is showing instead of "
                    f"{home}. Start it with --binding .agents/orchestration.json.",)
    return ()


def _views_only(config: object) -> object:
    """The configuration with no publishers: the live view re-renders views, and publishing stays the lead's."""
    if config is None:
        return {"renderers": [dict(entry) for entry in DEFAULT_RENDERERS], "publishers": []}
    return {**config, "publishers": []} if isinstance(config, dict) else config


def _live_home(config: object) -> str | None:
    """The output of the renderer the binding names as the front page, or None for the built-in page."""
    home = config.get("liveHome") if isinstance(config, dict) else None
    return next((renderer["output"] for renderer in _live_renderers(config) if renderer["id"] == home), None)


def _live_renderers(config: object) -> list[dict]:
    try:
        renderers, _ = parse_config(config)
    except ConfigError:
        return []
    return renderers


class _LiveServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def server_bind(self) -> None:
        # HTTPServer's own bind looks up the address's host name before it listens, and where reverse lookups go
        # unanswered (macOS runners) that takes about 34 seconds. Nothing here reads the name, so take the address.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]


class _LiveServer6(_LiveServer):
    address_family = socket.AF_INET6


def _is_loopback(name: str) -> bool:
    """Whether a host names this machine's loopback: localhost, 127.0.0.0/8, ::1, or ::ffff:127.x."""
    if name.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback


def _is_unspecified(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # Older Python patches, 3.11.9 among them, judge a mapped address as IPv6, so ::ffff:0.0.0.0 reads as a specific one.
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_unspecified or (mapped is not None and mapped.is_unspecified)


def _is_wildcard(name: str) -> bool:
    """Whether a host would listen on every address: empty, or naming or resolving to an unspecified one."""
    if not name.strip():
        return True
    try:
        return _is_unspecified(ipaddress.ip_address(name))
    except ValueError:
        pass
    try:
        found = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return False  # the bind then fails on its own
    return any(_is_unspecified(ipaddress.ip_address(entry[4][0].split("%")[0])) for entry in found)


def _split_host(header: str) -> tuple[str, str] | None:
    """A Host header's host and port, or None when it has no port."""
    if header.startswith("["):
        host, _, rest = header[1:].partition("]")
        return (host, rest[1:]) if rest.startswith(":") else None
    host, colon, port = header.rpartition(":")
    return (host, port) if colon and host else None


def _live_hosts(host: str, port: int) -> Callable[[str], bool]:
    """Which Host headers a request may carry.

    The bound host and port; for a loopback bind, any loopback name on that
    port, so a page opened as localhost or 127.0.0.1 is served alike.
    """
    bound_loopback = _is_loopback(host)

    def accepts(header: str) -> bool:
        parts = _split_host(header.strip())
        if parts is None or parts[1] != str(port):
            return False
        name = parts[0]
        return name.lower() == host.lower() or (bound_loopback and _is_loopback(name))

    return accepts


LIVE_ENTRIES = "delivery-live"
# What a live server's /health says it is, so a check can tell it from any other listener.
LIVE_SERVER = "render_state.py live"
# The live servers up in this repository, as delivery-views' render.py reads them: [{stateDirectory, live}] in JSON.
LIVE_SERVERS_FLAG = "DELIVERY_LIVE_SERVERS"
HEALTH_TIMEOUT_SECONDS = 2.0
STOP_WAIT_SECONDS = 10.0


def _views_common():
    """delivery-views' shared module, from the release this script sits in, loaded once."""
    name = "render_state_views_common"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2]
                                                     / "delivery-views/scripts/views_common.py")
        module = importlib.util.module_from_spec(spec)
        # Registered before it runs: its dataclasses look their module up by name.
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _entries_folder(common: Path | None) -> Path | None:
    return None if common is None else common / LIVE_ENTRIES


def _address(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


HEALTH_LIMIT_BYTES = 64 * 1024


def _health(host: str, port: int) -> object:
    """What the listener at an address says at /health, or None when nothing answers 200 with JSON. Asked over a
    plain socket, straight to the address: nothing the environment names stands in between."""
    request = (f"GET /health HTTP/1.1\r\nHost: {_address(host, port)}\r\nConnection: close\r\n\r\n").encode("ascii")
    answer = b""
    try:
        with socket.create_connection((host, port), timeout=HEALTH_TIMEOUT_SECONDS) as connection:
            connection.sendall(request)
            while len(answer) <= HEALTH_LIMIT_BYTES:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                answer += chunk
    except (OSError, UnicodeError):
        return None
    head, _, body = answer.partition(b"\r\n\r\n")
    # A live server answers in HTTP/1.1, its handler's protocol.
    if not head.startswith(b"HTTP/1.1 200 "):
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        return None


def verified_entries(common: Path | None) -> list[dict]:
    """The live servers this repository's entries name that are still up: each entry's PID alive and its address
    answering /health as a live server for this repository, with that PID. Any other entry is left as it is."""
    folder = _entries_folder(common)
    if folder is None or not folder.is_dir():
        return []
    verified = []
    for path in sorted(folder.glob("*.json")):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(entry, dict):
            continue
        pid, host, port = entry.get("pid"), entry.get("host"), entry.get("port")
        if not (_pid_runs(pid) and isinstance(host, str) and host and isinstance(port, int)
                and not isinstance(port, bool) and 0 < port < 65536):
            continue
        said = _health(host, port)
        if not (isinstance(said, dict) and said.get("server") == LIVE_SERVER and said.get("pid") == pid
                and said.get("repository") == str(common)):
            continue
        verified.append({**entry, "entry": str(path)})
    return verified


def preview_row(entry: dict) -> dict:
    """One verified preview entry as the runs page lists it: its server's address, and its plan, title and hosted
    link as its folder's preview.json names them. A preview.json that can't be read, is over PREVIEW_BYTES or isn't
    an object gives no title and no hosted link, and the plan is then the folder's name. Which links a page may
    follow is the renderer's to judge."""
    folder = Path(entry["stateDirectory"])
    row: dict = {"live": _address(entry["host"], entry["port"]), "plan": folder.name}
    try:
        with (folder / PREVIEW_FILE).open("rb") as source:
            raw = source.read(PREVIEW_BYTES + 1)
        said = json.loads(raw.decode("utf-8")) if len(raw) <= PREVIEW_BYTES else None
    except (OSError, ValueError, RecursionError):
        said = None
    if not isinstance(said, dict):
        return row

    def given(name: str) -> str | None:
        value = said.get(name)
        return value if isinstance(value, str) and value.strip() and len(value) <= PREVIEW_TEXT_LIMIT else None

    if given("plan"):
        row["plan"] = given("plan")
    if given("title"):
        row["title"] = given("title")
    if given("hosted"):
        row["hosted"] = given("hosted")
    return row


def plan_previews(common: Path | None) -> list[dict]:
    """The plan previews this repository's live servers serve: each verified entry marked preview, in the order of
    its state directory, at most PREVIEW_LIMIT, as ``preview_row`` reads it."""
    found = [entry for entry in verified_entries(common)
             if entry.get("preview") is True and isinstance(entry.get("stateDirectory"), str)]
    found.sort(key=lambda entry: (entry["stateDirectory"], entry["port"]))
    return [preview_row(entry) for entry in found[:PREVIEW_LIMIT]]


def serve_live(directory: Path, config: object, *, host: str, port: int, announce: Callable[[str], None],
               flags: tuple[str, ...] = (), status_file: Path | None = None, repository: Path | None = None,
               common: Path | None = None, preview: bool = False, binding: Path | None = None) -> None:
    """Serve the live view until interrupted. Renders on every record change, and with liveRuns on every change of
    the run store; never writes the record. With a status file, every page carries the supervisor's banner, read
    from it as the page is served. With a repository, the built-in page lists the other deliveries registered on
    this record's base and who holds its merge slot. With a git common directory, the server writes its own entry
    under it while it serves, and removes only that entry when it stops. With ``preview``, the entry and /health
    say it serves a plan preview: never the standing server, and listed on the standing server's runs page."""
    view = LiveView(directory, config, status_file, repository, common, binding)
    view.watch_runs()
    view.refresh()
    health = {"server": LIVE_SERVER, "pid": os.getpid(), "repository": str(common) if common else None,
              "stateDirectory": str(Path(directory).resolve()), "liveRuns": view.live_runs is not None,
              **({"preview": True} if preview else {})}
    server = (_LiveServer6 if ":" in host else _LiveServer)(
        (host, port), _live_handler(view, lambda header: False, flags, health))
    if _is_wildcard(str(server.server_address[0])):
        # A name that only resolved to every address once bound: never serve on it.
        server.server_close()
        raise OSError("the live view serves this machine only; bind a loopback address")
    bound = server.server_address[1]
    shown_host = f"[{host}]" if ":" in host else host
    server.RequestHandlerClass = _live_handler(view, _live_hosts(host, bound), flags, health)
    watcher = threading.Thread(target=view.watch, name="live-watch", daemon=True)
    serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="live-serve",
                               daemon=True)
    folder = _entries_folder(common)
    entry = None if folder is None else folder / f"{os.getpid()}.json"
    watcher.start()
    serving.start()
    try:
        if entry is not None:
            with contextlib.suppress(OSError):
                _write_atomically(entry, (json.dumps(
                    {"pid": os.getpid(), "host": host, "port": bound, "stateDirectory": health["stateDirectory"],
                     "liveRuns": health["liveRuns"], **({"preview": True} if preview else {})},
                    indent=2, sort_keys=True) + "\n").encode("utf-8"))
                if _is_loopback(host) and _is_loopback(server.server_address[0]):
                    grant = dict(pid=os.getpid(), host=host, port=bound, stateDirectory=health["stateDirectory"],
                                 key=view.model_key.hex())
                    _write_atomically(entry.with_suffix(".models"), json.dumps(grant).encode())
        # The address alone: a browser opens it as it is.
        announce(f"{shown_host}:{bound}")
        while serving.is_alive() and not view.stopping.is_set():
            serving.join(0.5)
            # A signal whose raise was swallowed is still recorded: unwind on it.
            if _received:
                raise Interrupted(_received[0])
    finally:
        # Its own entry first, so nothing finds a server that is going.
        if entry is not None:
            with contextlib.suppress(OSError):
                entry.unlink()
            with contextlib.suppress(OSError):
                entry.with_suffix(".models").unlink()
        view.stop()
        server.shutdown()
        server.server_close()
        # A view command the watcher started is stopped by it, on the recorded signal, within a wait slice.
        watcher.join(5)


def _live_from_args(argv: list[str]) -> tuple[int, dict]:
    parser = argparse.ArgumentParser(prog="render_state.py live",
                                     description="serve the delivery's views live, re-rendered on every write")
    parser.add_argument("--dir", type=Path, required=True, help="the state directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--binding", type=Path, help="a binding file; its state member is read")
    source.add_argument("--state-config", help="the state configuration as JSON, or - to read it from stdin")
    parser.add_argument("--host", default="127.0.0.1",
                        help="the address to listen on; anything but this machine's loopback must be named")
    parser.add_argument("--port", type=int, default=0, help="the port; 0 picks a free one")
    parser.add_argument("--status-file", type=Path,
                        help="the supervisor's status file, re-read on every page: a banner says when it is down")
    parser.add_argument("--repo", type=Path,
                        help="the repository whose registry lists this record's peers on its base, on every page; "
                             "its git common directory keeps the live servers' entries (the state directory's "
                             "repository when absent)")
    parser.add_argument("--preview", action="store_true",
                        help="mark this server as a plan preview's, in its entry and /health: --if-absent never "
                             "names it, and the standing server's runs page lists it")
    once = parser.add_mutually_exclusive_group()
    once.add_argument("--if-absent", action="store_true",
                      help="print the address of this repository's verified live server, preferring one with "
                           "liveRuns, and exit; serve only when there is none. A plan preview's server is never "
                           "named")
    once.add_argument("--stop", action="store_true",
                      help="stop each verified live server this state directory started, and nothing else")
    args = parser.parse_args(argv)
    # The entries live with the repository the record belongs to, so a state folder outside any repository has none.
    # From the nearest folder that exists: a worktree may not have made its state directory yet.
    near = args.dir.absolute()
    while not near.is_dir() and near.parent != near:
        near = near.parent
    common = _common_directory(args.repo if args.repo is not None else near)
    if args.stop:
        return stop_live(args.dir, common)
    if _is_wildcard(args.host):
        # Every address at once would put the record in front of the network;
        # hosting it beyond this machine is the adopter's to arrange.
        return 2, {"ok": False, "code": "live_refused",
                   "error": "the live view serves this machine only; bind a loopback address"}
    try:
        config = _load_config(args)
        parse_config(config)
    except ConfigError as error:
        return 2, {"ok": False, "code": "config_invalid", "error": str(error)}
    # A verified server is named whatever this checkout's state directory holds, or whether it exists.
    if args.if_absent:
        # A plan preview's server is never the standing one, whichever was written first.
        found = [entry for entry in verified_entries(common) if entry.get("preview") is not True]
        found.sort(key=lambda entry: not entry.get("liveRuns"))
        if found:
            said = {"ok": True, "live": _address(found[0]["host"], found[0]["port"]), "pid": found[0]["pid"],
                    "existing": True}
            sys.stdout.buffer.write((json.dumps(said, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii"))
            sys.stdout.flush()
            return 0, None
    try:
        show(args.dir)
    except StateError as error:
        # No record is not an error: an existing state directory without one is served, its views told so.
        if not (error.code == "state_missing" and args.dir.is_dir()):
            return 2, {"ok": False, "code": error.code, "error": str(error)}

    flags = _live_flags(args.dir, config, args.binding is not None or args.state_config is not None)

    def announce(address: str) -> None:
        said = {"ok": True, "live": address, **({"flags": list(flags)} if flags else {})}
        line = json.dumps(said, ensure_ascii=True, separators=(",", ":")) + "\n"
        sys.stdout.buffer.write(line.encode("ascii"))
        sys.stdout.flush()

    try:
        serve_live(args.dir, config, host=args.host, port=args.port, announce=announce, flags=flags,
                   status_file=args.status_file, repository=args.repo, common=common, preview=args.preview,
                   binding=args.binding)
    except OSError as error:
        return 2, {"ok": False, "code": "live_unavailable",
                   "error": f"cannot listen on {args.host}:{args.port}: {error.strerror or error}"}
    return 0, {"ok": True, "live": "stopped"}


def stop_live(directory: Path, common: Path | None) -> tuple[int, dict]:
    """Stop each verified live server serving this state directory, by the PID its entry records, and wait for it to
    remove its entry. An entry that fails verification is never signalled."""
    own = str(Path(directory).resolve())
    stopped = []
    for entry in verified_entries(common):
        if entry.get("stateDirectory") != own:
            continue
        with contextlib.suppress(ProcessLookupError):
            os.kill(entry["pid"], signal.SIGTERM)
        deadline = time.monotonic() + STOP_WAIT_SECONDS
        while Path(entry["entry"]).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        stopped.append({"pid": entry["pid"], "live": _address(entry["host"], entry["port"]),
                        "entryRemoved": not Path(entry["entry"]).exists()})
    return 0, {"ok": True, "stopped": stopped}


def _render_from_args(argv: list[str] | None) -> tuple[int, dict | None]:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["live"]:
        return _live_from_args(argv[1:])
    if argv[:1] == ["models"]:
        parser = argparse.ArgumentParser(description="Inspect local decisions for a rendered runs page or line map.")
        parser.add_argument("page", type=Path)
        parser.add_argument("--live", action="store_true", help="print a private link for 30 minutes")
        args = parser.parse_args(argv[1:])
        try:
            common = _common_directory(Path.cwd())
            if common:
                if args.live:
                    return 0, _model_link(common, args.page)
                return 0, _local_models(common, args.page.read_text(encoding="utf-8"))
        except Exception:
            pass
        return 2, {"ok": False, "error": "Local model observations unavailable."}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, required=True, help="the state directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--binding", type=Path, help="a binding file; its state member is read")
    source.add_argument("--state-config", help="the state configuration as JSON, or - to read it from stdin")
    args = parser.parse_args(argv)
    try:
        config = _load_config(args)
    except ConfigError as error:
        return 2, {"ok": False, "code": "config_invalid", "error": str(error)}
    code, result = render(args.dir, config)
    _seam("finished")
    return code, result


def main(argv: list[str] | None = None) -> int:
    """Render as a caller in this process would: no signal handling changes."""
    code, result = _render_from_args(argv)
    if result is not None:
        emit(result)
    return code


def _main_process(argv: list[str] | None = None) -> int:
    """Render as the wrapper process, settling the exit code against signals."""
    global _unwinding
    _unwinding = True
    try:
        _seam("start")
        for number in TERMINATING:
            if number in _ignored:
                continue
            with contextlib.suppress(ValueError, OSError):
                signal.signal(number, _on_signal)
        # A signal recorded before the work began ends it before it starts.
        if _received:
            _unwinding = False
            raise Interrupted(_received[0])
        code, result = _render_from_args(argv)
    except Interrupted as error:
        code, result = _interrupted(error.number)
    except KeyboardInterrupt:
        # Python's own handler, before the wrapper's was installed.
        code, result = _interrupted(signal.SIGINT)
    # Settle the exit code. From here a signal no longer unwinds anything: it
    # is recorded, or held back by the block and read from the pending set.
    _unwinding = False
    if hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_BLOCK, _watched())
    _let_handlers_run()
    number = _received[0] if _received else _pending()
    if number is not None:
        code, result = _interrupted(number)
    if result is not None:
        # None: the command already printed all it says.
        emit(result)
    _seam("exit")
    # Checked again here and once more in _exit: either alone catches a signal
    # held back since the block; together they leave no gap before the exit.
    if number is None:
        number = _pending()
        if number is not None:
            code = 128 + number
    return code


def _exit(code: int) -> None:
    """End the process with ``code``, never reporting success after a signal.

    Every terminating signal takes its default action from here on, so one
    arriving now ends the process by the signal. One that arrived before is
    either held back by the block or was taken by another thread, whose
    handler then runs at the next step here and records it; either way it
    turns the exit code non-zero. Only a clean exit unblocks the signals, so a
    signal still pending then ends the process by itself.

    One window remains, nanoseconds wide and only while a helper thread is
    alive: a signal that thread takes during the reset of its own handler can
    be discarded by CPython itself.
    """
    with contextlib.suppress(OSError, ValueError):
        sys.stdout.flush()
        sys.stderr.flush()
    for number in TERMINATING:
        if number in _ignored:
            continue
        with contextlib.suppress(ValueError, OSError):
            signal.signal(number, signal.SIG_DFL)
    _let_handlers_run()
    if code == 0:
        number = _received[0] if _received else _pending()
        if number is not None:
            code = 128 + number
    if code == 0 and hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_UNBLOCK, _watched())
    os._exit(code)


if __name__ == "__main__":
    _exit(_main_process())
