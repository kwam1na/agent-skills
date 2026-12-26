#!/usr/bin/env python3
"""Sync, check and merge one candidate at a time, and run releases.

Run with ``python3 -B``. The runner reads the repository's binding
(``orchestration-binding/1``) from the base, works only in detached temporary
checkouts under the binding's ``workRoot``, calls only ``git`` and the argv the
binding declares, and never runs a shell. Every subcommand writes a
``merge-queue-result/1`` document, journal entries, and only the state fields
the runner owns, through the state tool.

Subcommands: ``sync``, ``check``, ``merge``, ``run`` (sync, check and merge in
order, stopping at the first failure) and ``release``.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import fnmatch
import concurrent.futures
import contextlib
import copy
import functools
import datetime
import hashlib
import json
import math
import os
import platform
import posixpath
import re
import select
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
import weakref
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Callable, Iterable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_failures  # noqa: E402
import delivery_state  # noqa: E402
import machine  # noqa: E402
import region_ownership  # noqa: E402
import render_state  # noqa: E402
from delivery_state import load_schema, validate  # noqa: E402


BINDING_PATH = ".agents/orchestration.json"
RESULT_VERSION = "merge-queue-result/1"
PLACEHOLDERS = frozenset({
    "candidate", "branch", "head", "expectedHead", "base", "baseHead", "treeSha", "ref", "workRoot", "checkMode",
    "scopeFile",
})
PLACEHOLDER = re.compile(r"^\{([A-Za-z]+)\}$")
NAMED_IDS = check_failures.NAMED_IDS
# The longest wait, in seconds, a process wait takes on every platform the runner supports.
FULL_HEALTH_TIMEOUT_MOST = 2147483
# Reasons that stop the whole queue rather than one candidate.
QUEUE_STOPPING = frozenset({"base_broken", "merged_unverified", "batch_tree_mismatch"})
# A forge step that exits 75 (machine.EX_TEMPFAIL) reached no verdict for a transient reason: it is tried again, after
# the first wait doubling to the longest, until forgeRetrySeconds (this default) have passed.
FORGE_RETRY_SECONDS = 300
FORGE_RETRY_MOST = 3600
FORGE_RETRY_FIRST = 5.0
FORGE_RETRY_LONGEST = 60.0
# The requeued stops a pause journals with its cause: nothing was at fault, and serve takes the candidate again.
PAUSES = frozenset({"forge_unavailable", "base_moved"})
REVIEW_PENDING = 4  # a review gate whose wait ended before the review arrived, as pr-review-current exits
# The highest signal number: an exit of 128 plus one up to this reports a run stopped by that signal.
HIGHEST_SIGNAL = signal.NSIG - 1
# Reasons for which the runner attempted nothing and leaves the queue as it was.
REFUSALS = frozenset({
    "queue_locked", "candidate_unknown", "already_merged", "binding_invalid", "not_synced",
    "ref_invalid", "ref_not_on_base", "approval_required",
})
IDENTITY = ("merge-queue", "merge-queue@localhost")
PRIVATE_REF = "refs/merge-queue"
STATE_PATCH_ATTEMPTS = 5
# While a lone candidate's run is checking, how often the queue reads the journal for a check.superseded that ends it.
SUPERSEDE_POLL_SECONDS = 2.0
# How many passing durations, and whole runs, the check history keeps.
HISTORY_LENGTH = 5
# How many failing tests a stop names before it says how many more there are.
STOP_FAILURES = 10
# The skill's renderer wrapper, called after every state write.
RENDER_WRAPPER = Path(__file__).resolve().parent / "render_state.py"
# The installed generation's runtime descriptor, whose nodeMinimum a check's Node is marked against. A generation
# without a runtime, and this source tree, declare none.
RUNTIME_DESCRIPTOR = Path(__file__).resolve().parents[3] / "runtime" / "runtime.json"
RENDER_TIMEOUT_SECONDS = 120
# Settings the runner's own git commands depend on, pinned on every call so a
# user's global or system config cannot change what the runner commits, sees
# or merges. They are pinned rather than isolated: dropping global and system
# config would also drop the sign-in helpers, url rewrites and ssh settings
# that fetch and push need. A pin overrides every config level, the
# repository's own included; settings outside this set, and .gitattributes,
# still apply, and argv the binding declares keeps the user's full config.
PINNED_GIT_CONFIG = (
    # Nothing is signed or required to be signed, so no step fails or waits on a signing prompt.
    "commit.gpgsign=false",
    "push.gpgSign=false",
    "merge.verifySignatures=false",
    # Bytes are committed as tools wrote them, unless the repository's own
    # .gitattributes says otherwise; a global attributes file never applies.
    "core.autocrlf=false",
    "core.safecrlf=false",
    f"core.attributesFile={os.devnull}",
    # A global excludes file never hides an undeclared change from status. Empty, not the
    # null device, which on Windows makes status die with "cannot use nul as an exclude file".
    "core.excludesFile=",
    # Renames are always followed, so a rename never looks like a conflict;
    # a renamed directory never silently moves a file the candidate added there.
    "merge.renames=true",
    "merge.directoryRenames=conflict",
    # A resolution recorded in the repository never resolves a conflict for the runner.
    "rerere.enabled=false",
    "rerere.autoUpdate=false",
    # Defence in depth, for settings no fixture can make bite: diffs follow
    # renames, status reads the files rather than a cache, nothing opens an
    # editor, and nothing reaches into submodules.
    "diff.renames=true",
    "core.fsmonitor=false",
    "core.untrackedCache=false",
    "core.editor=true",
    "submodule.recurse=false",
)
# Folders git keeps in its own directory; workRoot never sits in one of them.
GIT_OWN_DIRECTORIES = frozenset({
    "objects", "refs", "reftable", "worktrees", "hooks", "info", "logs", "modules", "lfs", "rr-cache",
    "branches", "remotes", "rebase-merge", "rebase-apply", "sequencer",
})
# Written into the private git directory of every checkout the runner adds,
# so a later run tells its own leftovers from a worktree someone else owns.
CHECKOUT_MARKER = "merge-queue-checkout"


# The file a lead-suite run writes beside its checkout, naming its pid and when that pid started.
SUITE_OWNER = "owner.json"


def suite_checkout(path: Path, work: Path) -> bool:
    """Whether ``path`` is where a lead-suite run makes its checkout: workRoot/suite/<commit>-<random>/checkout."""
    try:
        parts = folded(path).relative_to(folded(work)).parts
    except ValueError:
        return False
    return len(parts) == 3 and parts[0] == "suite" and parts[2] == "checkout"


def process_started(pid: int) -> str | None:
    """When the process with ``pid`` started, as ps says it in UTC and the C locale, or None when none has it: the words
    a lead-suite run records as its folder's pidStarted."""
    try:
        done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=False,
                              env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    except OSError:
        return None
    return done.stdout.strip() or None


def suite_run_alive(checkout: Path) -> bool:
    """Whether the lead-suite run that made ``checkout`` is alive: its folder's owner file names a pid that runs, held
    by a process that started when the file's pidStarted says. Any other checkout is left behind, as is one an older
    run's folder names without pidStarted."""
    try:
        owner = json.loads((checkout.parent / SUITE_OWNER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(owner, dict):
        return False
    pid, started = owner.get("pid"), owner.get("pidStarted")
    return (type(pid) is int and pid > 1 and isinstance(started, str) and bool(started)
            and delivery_state.pid_alive(pid) and process_started(pid) == started)


def suite_checkout_words(path: Path, work: Path) -> str:
    """What a checkout under workRoot/suite is: one a lead-suite run made and didn't remove, and how to remove it."""
    if not suite_checkout(path, work):
        return ""
    commit = path.parent.name.split("-", 1)[0]
    return (f"; it is a lead-suite checkout of {commit} that its run didn't remove. The supervisor removes it once no "
            f"run uses it; otherwise, once no run uses it, remove it: git worktree remove --force {path}")


# A sealed run's folder in the system's temporary folder: its repository, beside a file naming its owner as a lead-suite
# run's does.
SEALED_PREFIX = "merge-queue-sealed-"


def sealed_folder_left(folder: Path) -> bool:
    """Whether the run that made a sealed folder is gone: the process its owner file names has ended, or another took
    its pid since. A folder whose owner can't be read is not known to be left."""
    try:
        owner = json.loads((folder / SUITE_OWNER).read_text(encoding="utf-8"))
        pid, started = owner["pid"], owner["pidStarted"]
    except (OSError, ValueError, TypeError, KeyError):
        return False
    if type(pid) is not int or pid <= 1:
        return False
    if not delivery_state.pid_alive(pid):
        return True
    # A start neither side could read says nothing against the owner.
    at = process_started(pid)
    return bool(started) and at is not None and at != started


def checkout_above(folder: Path) -> Path | None:
    """The nearest folder, ``folder`` itself included, that is a checkout: a tool searching its parent folders finds
    that checkout's files."""
    return next((path for path in (folder, *folder.parents) if os.path.lexists(path / ".git")), None)


def folded(path: Path) -> PurePath:
    """The path without case or Unicode normal form: a filesystem may name one folder by every such variant."""
    return PurePath(unicodedata.normalize("NFC", str(path)).casefold())


def within(path: Path, parent: Path) -> bool:
    return folded(path).is_relative_to(folded(parent))
# How long a killed process's output is drained before the runner stops waiting.
DRAIN_SECONDS = 5
# How long a timed-out check's group has to stop itself after SIGTERM, before SIGKILL ends whatever is left of it.
STOP_GRACE_SECONDS = 5
# The share of its limit a check's slowest passed run reaches for the check to be said near it before it runs.
NEAR_LIMIT = 0.9
# Inherited variables that would point git somewhere other than the runner's checkouts.
GIT_LOCATION_VARIABLES = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
})
# Variables that change how git reads a pathspec; under any of them the workRoot checks match the wrong paths.
GIT_PATHSPEC_VARIABLES = frozenset({
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
})
# Where the runner's own git finds the user's global and system configuration: always the operator's.
GIT_CONFIG_HOME_VARIABLES = (
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "XDG_CONFIG_HOME",
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
)
# What a check and a prepare step inherit from the runner's environment, whatever the binding says: the session's
# own locations and identity, and its locale. Every other inherited name is dropped unless the binding lists it in
# inherit. Windows needs a few more to start a process at all.
CHECK_BASELINE = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG")
WINDOWS_BASELINE = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE")
# Passed to the check, but left out of its environment digest: they say where, or by whom, a run happens. PATH's
# effect is captured by the tool digests instead.
UNDIGESTED = frozenset({"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", *WINDOWS_BASELINE})
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
# Windows reads environment names without case.
WINDOWS = os.name == "nt"


# What a stop detail never carries from a command's output: the command's own secret-looking environment values,
# common token shapes, and whatever follows a keyword that introduces one. Redacted before the tail is cut.
# "auth" counts only as a whole name segment, so the runner's own GIT_AUTHOR_* identity is not taken for a secret.
SECRET_NAME = re.compile(r"token|secret|passw|api[-_]?key|credent\w*|private[-_]?key|(?:^|[_-])o?auth(?:[_-]|$|orization|key)",
                         re.IGNORECASE)
TOKEN_SHAPE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|glpat-[A-Za-z0-9_-]{16,}|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{20,})")
# An authorization header is redacted to the end of its line, whatever scheme and value follow.
HEADER_VALUE = re.compile(r"(?im)\b(authorization|proxy-authorization)(\s*:\s*)[^\r\n]+")
# A keyword, the separator after it (quoted as JSON writes it, or not), and the value that follows.
KEYED_VALUE = re.compile(
    r'(?i)\b(bearer|token|password|passwd|secret|api[-_]?key)("?\s*[:=]\s*"?|\s+)(?!\[redacted\])([^\s"]+)')
TAIL_LIMIT = 400
CANDIDATE_OUT_LIMIT = 200
# How long the merge waits between candidate reads while a forge catches up with the branch the queue moved.
CANDIDATE_POLL_SECONDS = 0.5


def scrubbed_tail(text: str, environment: dict[str, str], limit: int = TAIL_LIMIT) -> str:
    """The last ``limit`` characters of a command's output, with anything that looks secret redacted first."""
    # Longest first, so a value that contains a shorter one is redacted whole.
    for value in sorted((value for name, value in environment.items() if SECRET_NAME.search(name) and len(value) >= 4),
                        key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    text = TOKEN_SHAPE.sub("[redacted]", text)
    text = HEADER_VALUE.sub(lambda match: f"{match[1]}{match[2]}[redacted]", text)
    text = KEYED_VALUE.sub(lambda match: f"{match[1]}{match[2]}[redacted]", text)
    return text.strip()[-limit:]


SCRIPT_SUFFIX = re.compile(r"\.(?:py|sh|bash|zsh|js|mjs|cjs|ts|rb|pl|php|ps1)$", re.IGNORECASE)
# A program whose first operand is the script it runs.
INTERPRETER = re.compile(r"^(?:python[\d.]*|pypy[\d.]*|py|node|bash|sh|zsh|dash|ruby|perl|php|deno|bun|pwsh|powershell)"
                         r"(?:\.exe)?$", re.IGNORECASE)
# An interpreter flag after which comes code or a module, not a script file, and flags whose value is a separate element.
INLINE_CODE = frozenset({"-c", "-e", "-m", "-p", "--eval", "--print", "--command", "-Command"})
FLAG_VALUE = frozenset({"-X", "-W", "-I", "-r", "--require", "--import", "--loader"})
# Python's own -I is isolated mode, with no value: the script follows it.
PYTHON = re.compile(r"^(?:python[\d.]*|pypy[\d.]*|py)(?:\.exe)?$", re.IGNORECASE)
# An element with whitespace, quotes or shell and jq operators is an expression, never a path.
EXPRESSION = re.compile(r"""[\s'"$|+();&<>`*]""")


def candidate_problems(argv: list[str], present: Callable[[str], bool], path: str | None) -> list[str]:
    """What keeps the binding's candidate step from running, before any subject is resolved: its program not on
    ``path`` or not where its path says, and a script it names that doesn't exist. A script is an interpreter's own
    operand (python3 -B tools/candidate.py), or any element with a script's extension; other values with a slash, such
    as --prefix story/, inline code, and expressions aren't paths. ``present`` answers for a repository-relative path."""
    if not argv:
        return ["the candidate argv is empty"]
    problems = []
    program = argv[0]
    if "{" in program:
        pass
    elif os.path.isabs(program):
        if not os.path.exists(program):
            problems.append(f"its program {program} doesn't exist")
    elif "/" in program or "\\" in program:
        if not present(program):
            problems.append(f"its program {program} isn't in the repository")
    elif shutil.which(program, path=path) is None:
        problems.append(f"its program {program} isn't on PATH")
    interpreter = INTERPRETER.match(os.path.basename(program)) is not None
    value_flags = FLAG_VALUE - {"-I"} if PYTHON.match(os.path.basename(program)) else FLAG_VALUE
    operand_seen, skip = not interpreter, False
    for element in argv[1:]:
        if skip:
            skip = False
            continue
        if element in INLINE_CODE or element in value_flags:
            skip = True
            operand_seen = operand_seen or element in INLINE_CODE
            continue
        if element.startswith("-") or "{" in element or "=" in element or "://" in element or EXPRESSION.search(element):
            continue
        suffixed = SCRIPT_SUFFIX.search(element) is not None
        if "/" not in element and not suffixed:
            # A subcommand (deno run) or a flag's value (bash -o pipefail) never takes the script's place.
            continue
        operand = not operand_seen
        operand_seen = True
        if not (operand or suffixed):
            continue
        found = os.path.exists(element) if os.path.isabs(element) else present(element)
        if not found:
            problems.append(f"its script {element} doesn't exist" + ("" if os.path.isabs(element) else " in the repository"))
    return problems


def environment_name(name: str) -> str:
    """The name as the platform compares it."""
    return name.upper() if WINDOWS else name


def is_link(path: Path) -> bool:
    """Whether the path is a symlink or a Windows junction, either of which leads somewhere else."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    # A junction is a mount-point reparse point; other reparse points, such as
    # cloud placeholders or deduplicated files, stay where they are.
    return (bool(getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)
            and getattr(info, "st_reparse_tag", 0) == IO_REPARSE_TAG_MOUNT_POINT)


def now() -> str:
    return delivery_state.now()


class Stop(Exception):
    """The runner stopped with one of the result schema's reasons."""

    def __init__(self, reason: str, detail: str, paths: Iterable[str] = (), requeued: bool = False) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        self.paths = sorted(set(paths))
        # The candidate goes back to queued rather than stopping, and no stop is journaled for it.
        self.requeued = requeued
        # The queue's synced commit, when the queue moved the lane's branch to it and couldn't move it back.
        self.left_on_branch: str | None = None


# ---------------------------------------------------------------------------
# Paths and patterns


def pattern_regex(pattern: str) -> re.Pattern[str]:
    """``*`` matches within one segment and ``**`` any number of segments."""
    parts = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def listing_change(before: set[str], after: set[str]) -> str:
    """What one side did to a listing, as ``added a, b; removed c``."""
    changes = [f"added {', '.join(sorted(after - before))}" if after - before else "",
               f"removed {', '.join(sorted(before - after))}" if before - after else ""]
    return "; ".join(filter(None, changes))


def matches_any(path: str, patterns: Iterable[str]) -> bool:
    return any(pattern_regex(pattern).match(path) for pattern in patterns)


def _pattern_tokens(pattern: str) -> list[tuple[str, str]]:
    """``pattern`` as pattern_regex reads it: ``**/``, ``**``, ``*``, ``?`` and literal characters."""
    tokens, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            tokens.append(("dslash", ""))
            index += 3
        elif pattern.startswith("**", index):
            tokens.append(("dstar", ""))
            index += 2
        elif pattern[index] in "*?":
            tokens.append(("star" if pattern[index] == "*" else "one", ""))
            index += 1
        else:
            tokens.append(("lit", pattern[index]))
            index += 1
    return tokens


def _pattern_moves(tokens: list[tuple[str, str]], states: frozenset, char: str) -> frozenset:
    """The states ``tokens``' automaton reaches from ``states`` on ``char``, closed over its empty moves. A state is a
    token index, or ``(index,)`` for the middle of a ``**/``, which matches nothing or any run ending in ``/``."""
    reached: set = set()
    for state in states:
        if isinstance(state, tuple):
            reached.add(state)
            if char == "/":
                reached.add(state[0] + 1)
            continue
        if state == len(tokens):
            continue
        kind, literal = tokens[state]
        if kind == "lit" and char == literal or kind == "one" and char != "/":
            reached.add(state + 1)
        elif kind == "star" and char != "/" or kind == "dstar":
            reached.add(state)
        elif kind == "dslash":
            reached.add((state,))
            if char == "/":
                reached.add(state + 1)
    return _pattern_closure(tokens, reached)


def _pattern_closure(tokens: list[tuple[str, str]], states: Iterable) -> frozenset:
    closed, pending = set(states), list(states)
    while pending:
        state = pending.pop()
        if not isinstance(state, tuple) and state < len(tokens) and tokens[state][0] in ("star", "dstar", "dslash"):
            if state + 1 not in closed:
                closed.add(state + 1)
                pending.append(state + 1)
    return frozenset(closed)


def _pattern_pairs(pattern: str, others: list[str]) -> Iterator[tuple[bool, list[bool]]]:
    """Every combination of whether ``pattern`` and each of ``others`` accept some one path, walking their automata
    together over the characters any of them names, a slash and one character none names."""
    automata = [_pattern_tokens(item) for item in (pattern, *others)]
    alphabet = {literal for tokens in automata for kind, literal in tokens if kind == "lit"} | {"/", "\0"}
    start = tuple(_pattern_closure(tokens, [0]) for tokens in automata)
    seen, pending = {start}, [start]
    while pending:
        current = pending.pop()
        accepting = [len(tokens) in states for tokens, states in zip(automata, current)]
        yield accepting[0], accepting[1:]
        for char in alphabet:
            following = tuple(_pattern_moves(tokens, states, char) for tokens, states in zip(automata, current))
            if following[0] and following not in seen:
                seen.add(following)
                pending.append(following)


def pattern_meets(pattern: str, patterns: list[str]) -> bool:
    """Whether some path matches ``pattern`` and one of ``patterns``, by pattern_regex's rule."""
    return any(own and any(others) for own, others in _pattern_pairs(pattern, patterns))


def pattern_within(pattern: str, patterns: list[str]) -> bool:
    """Whether every path ``pattern`` matches also matches one of ``patterns``, by pattern_regex's rule."""
    return all(any(others) for own, others in _pattern_pairs(pattern, patterns) if own)


def shared_patterns(binding: dict) -> list[str]:
    """The binding's declared shared outputs, which a lane changes with no claim once verified: none without a
    regenerator to reproduce them."""
    regenerable = binding.get("regenerable") or {}
    return list(regenerable.get("shared") or []) if regenerable.get("regenerators") else []


def shared_errors(binding: dict) -> list[str]:
    """What ``regenerable.shared`` may not name. Decision 6: every path a pattern matches is a regenerable path, and
    none is the binding file or a file a regenerator's argv names; a binding that declares any needs a regenerator,
    and no lead input that needs a lease, since a lane's verification runs the lead inputs no lease guards."""
    regenerable = binding.get("regenerable") or {}
    declared = list(regenerable.get("shared") or [])
    if not declared:
        return []
    errors = []
    if not regenerable.get("regenerators"):
        errors.append("/regenerable/shared: a shared output needs a regenerator to reproduce it; fix: declare "
                      "regenerable.regenerators, or remove regenerable.shared")
    leased = [entry["id"] for entry in binding.get("leadInputs") or [] if entry.get("lease")]
    if leased:
        errors.append(f"/regenerable/shared: lead input {', '.join(leased)} names a lease, and a lane's verification "
                      "runs no leased input; fix: remove regenerable.shared, or the lease")
    paths = list(regenerable.get("paths") or [])
    named = [element.removeprefix("./") for argv in regenerable.get("regenerators") or [] for element in argv
             if isinstance(element, str) and not PLACEHOLDER.match(element)]
    for index, pattern in enumerate(declared):
        where = f"/regenerable/shared/{index}"
        if not pattern_meets(pattern, paths):
            errors.append(f"{where}: {pattern} matches no regenerable path")
        elif not pattern_within(pattern, paths):
            errors.append(f"{where}: {pattern} can match a path outside regenerable.paths")
        elif pattern_regex(pattern).match(BINDING_PATH):
            errors.append(f"{where}: {pattern} matches the binding file {BINDING_PATH}, which is never shared")
        else:
            generators = sorted({element for element in named if pattern_regex(pattern).match(element)})
            if generators:
                errors.append(f"{where}: {pattern} matches {', '.join(generators)}, which a regenerator runs; a "
                              "generator definition is never shared")
    return errors


def inside(root: Path, relative: str) -> Path | None:
    """``relative`` resolved under ``root``, or None when it leaves it."""
    if Path(relative).is_absolute():
        return None
    resolved = (root / relative).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError:
        return None
    return resolved


# ---------------------------------------------------------------------------
# Binding


# Where a refusal of a base the binding doesn't serve sends the reader.
BASE_MISMATCH_GUIDE = "the orchestration guide's base mismatch section, references/orchestration-guide.md#base-mismatch"


def serves(binding: dict, base: str) -> bool:
    """Whether the binding serves ``base``: its base.ref, or a name or ``*`` pattern in its bases.

    ``*`` matches any run of characters within one segment of the branch name, never a ``/``; every other
    character matches only itself.
    """
    names = [binding["base"]["ref"], *binding.get("bases", [])]
    return any(re.fullmatch("[^/]*".join(map(re.escape, name.split("*"))), base) for name in names)


def served_bases(binding: dict) -> str:
    """The bases a binding serves, as a refusal names them."""
    return ", ".join([binding["base"]["ref"], *binding.get("bases", [])])


def binding_errors(binding: object) -> list[str]:
    errors = []
    if isinstance(binding, dict) and "reusableChecks" in binding:
        # Said first, since the schema refuses it too; this says what replaces it.
        errors.append("/reusableChecks: a lane's recorded run of any check is reusable now; fix: remove reusableChecks, "
                      "and list a check that must always run again in reuse.exclude with why")
    errors += validate(binding, load_schema("orchestration-binding/1"))
    state = binding.get("state") if isinstance(binding, dict) else None
    publishers = state.get("publishers") if isinstance(state, dict) else None
    for index, entry in enumerate(publishers if isinstance(publishers, list) else []):
        if isinstance(entry, dict) and "kind" in entry and "argv" not in entry:
            # The schema refuses it too; this says what replaces it.
            errors.append(f"/state/publishers/{index}: a publisher with a kind and no argv runs nothing; fix: name "
                          "the tracker publisher instead (run-delivery's lead-setup adds it)")
    if errors or not isinstance(binding, dict):
        return errors
    commands: list[tuple[str, object]] = [
        ("/candidate", binding["candidate"]),
        ("/ready", binding["ready"]),
        ("/merge", binding["merge"]),
        ("/fullHealth", binding["fullHealth"]),
    ]
    commands += [(f"/prepare/{i}", argv) for i, argv in enumerate(binding["prepare"])]
    if binding.get("reviewGate") is not None:
        commands.append(("/reviewGate", binding["reviewGate"]["argv"]))
    commands += [(f"/regenerable/regenerators/{i}", argv) for i, argv in enumerate(binding["regenerable"]["regenerators"])]
    listings = binding["regenerable"].get("listings", [])
    commands += [(f"/regenerable/listings/{i}", entry["argv"]) for i, entry in enumerate(listings)]
    for index, entry in enumerate(listings):
        if "*" in entry["path"]:
            errors.append(f"/regenerable/listings/{index}: a listing names one file, not a pattern")
        elif not matches_any(entry["path"], binding["regenerable"]["paths"]):
            errors.append(f"/regenerable/listings/{index}: {entry['path']} is not a regenerable path")
    listed = [entry["path"] for entry in listings]
    for path in sorted({path for path in listed if listed.count(path) > 1}):
        errors.append(f"/regenerable/listings: {path} is listed twice")
    errors += shared_errors(binding)
    commands += [(f"/postSync/{i}", step["argv"]) for i, step in enumerate(binding["postSync"])]
    commands += [(f"/leadInputs/{i}", item["argv"]) for i, item in enumerate(binding["leadInputs"])]
    commands += [(f"/release/{i}", target["argv"]) for i, target in enumerate(binding["release"])]
    for index, lease in enumerate(binding["leases"]):
        for key in ("materialize", "withdraw"):
            if key in lease:
                commands.append((f"/leases/{index}/{key}", lease[key]))
    if binding["provider"] is not None:
        commands.append(("/provider", binding["provider"]["argv"]))
    for where, argv in commands:
        if not argv:
            errors.append(f"{where}: an argv must not be empty")
        for element in argv:  # type: ignore[union-attr]
            match = PLACEHOLDER.match(element)
            if match and match[1] not in PLACEHOLDERS:
                errors.append(f"{where}: unknown placeholder {element}")
    for variable in sorted(binding["environment"]):
        if variable.upper() in GIT_PATHSPEC_VARIABLES:
            errors.append(f"/environment: {variable} changes how git reads a pathspec and must not be set")
    inherit = binding.get("inherit", [])
    if len({environment_name(name) for name in inherit}) != len(inherit):
        errors.append("/inherit: names must be unique")
    for variable in inherit:
        if variable.upper() in GIT_LOCATION_VARIABLES | GIT_PATHSPEC_VARIABLES or re.match(
                r"GIT_CONFIG_(KEY|VALUE)_\d+\Z", variable.upper()):
            errors.append(f"/inherit: {variable} would move or change the git a check runs and must not be inherited")
    tools = binding.get("reuse", {}).get("tools", [])
    if len(set(tools)) != len(tools):
        errors.append("/reuse/tools: names must be unique")
    if "{expectedHead}" not in binding["merge"]:
        errors.append("/merge: the merge argv must use {expectedHead} as a whole element")
    if "{candidate}" not in binding["candidate"]:
        # Without it every subject resolves to the same answer, or none.
        errors.append("/candidate: the candidate argv must use {candidate} as a whole element")
    gate = binding.get("reviewGate")
    if gate is not None:
        if not {"{expectedHead}", "{head}"} & set(gate["argv"]):
            errors.append("/reviewGate: the gate's argv must name the head, {expectedHead} or {head}, as a whole element")
        if gate.get("timeoutSeconds", 0) > binding["checkTimeoutCeiling"]:
            errors.append("/reviewGate/timeoutSeconds: above checkTimeoutCeiling")
    if binding["checkTimeoutSeconds"] > binding["checkTimeoutCeiling"]:
        errors.append("/checkTimeoutSeconds: above checkTimeoutCeiling")
    if binding.get("forgeRetrySeconds", 0) > FORGE_RETRY_MOST:
        errors.append(f"/forgeRetrySeconds: above {FORGE_RETRY_MOST}, an hour of a forge step answering 75")
    # fullHealthTimeoutSeconds is the post-merge run's own bound: checkTimeoutCeiling bounds the queue's checks, not it.
    # A wait longer than the platform's process wait can take would overflow it rather than time out.
    if binding.get("fullHealthTimeoutSeconds", 0) > FULL_HEALTH_TIMEOUT_MOST:
        errors.append(f"/fullHealthTimeoutSeconds: above {FULL_HEALTH_TIMEOUT_MOST}, the most a process wait can take")
    rerun = binding.get("fullHealthRerun")
    if rerun is not None and "{tests}" not in rerun["argv"]:
        errors.append("/fullHealthRerun/argv: must use {tests} as a whole element, which becomes one argument a test")
    for member in ("failurePattern", "ranPattern", "unrecheckedPattern") if rerun is not None else ():
        try:
            groups = re.compile(rerun[member]).groups if member in rerun else 1
        except re.error as error:
            errors.append(f"/fullHealthRerun/{member}: doesn't compile: {error}")
            continue
        if member == "failurePattern" and not groups:
            errors.append("/fullHealthRerun/failurePattern: needs a group, whose first names a failing test")
    errors.extend(f"/fullHealthReports: {problem}"
                  for problem in check_failures.full_health_errors(binding.get("fullHealthReports") or []))
    selection = binding.get("selection") or {}
    if selection.get("refusalStops") and not selection.get("lead"):
        errors.append("/selection/refusalStops: needs selection.lead, since only the lead's selection releases a "
                      "candidate the provider refused")
    catalogue = selection.get("catalogue") or []
    # Its ids, their reuse of the binding's own and their prerequisites first: the rest reads a catalogue sound in those.
    problems = delivery_state.catalogue_problems(binding)
    errors.extend(problems)
    if catalogue and not problems:
        errors.extend(f"/selection/catalogue: {problem}" for problem in selection_errors(catalogue, binding, check_cwd=None))
    for name in ("alwaysRun", "fallback"):
        errors.extend(f"/{name}: {check['id']}: {member} belongs to a catalogue check; fix: move the check to "
                      "selection.catalogue, or remove it" for check in binding[name]
                      for member in ("files", "inFullHealth") if member in check)
        problems = selection_errors(binding[name], binding, check_cwd=None)
        errors.extend(f"/{name}: {problem}" for problem in problems)
        for check in binding[name]:
            profile = check.get("environmentProfile")
            if profile is not None and profile not in binding["profiles"]:
                errors.append(f"/{name}: {check['id']} names unknown environment profile {profile}")
    # A check listed in more than one place is one check; two checks anywhere in the binding never share a report.
    declared = {check["id"]: check for check in [*catalogue, *binding["alwaysRun"], *binding["fallback"]]}
    for problem in check_failures.report_clashes(list(declared.values())):
        if not any(error.endswith(problem) for error in errors):
            errors.append(f"/checks: {problem}")
    leases = {lease["id"] for lease in binding["leases"]}
    for index, item in enumerate(binding["leadInputs"]):
        if "lease" in item and item["lease"] not in leases:
            errors.append(f"/leadInputs/{index}: unknown lease {item['lease']}")
    if len({item["id"] for item in binding["leadInputs"]}) != len(binding["leadInputs"]):
        errors.append("/leadInputs: ids must be unique")
    if len({target["id"] for target in binding["release"]}) != len(binding["release"]):
        errors.append("/release: ids must be unique")
    if "checkOutput" in binding:
        try:
            pattern = re.compile(binding["checkOutput"]["failurePattern"])
        except re.error as error:
            errors.append(f"/checkOutput/failurePattern: not a regular expression: {error}")
        else:
            if "id" not in pattern.groupindex:
                errors.append("/checkOutput/failurePattern: needs a named group id")
    # Every check whose definition the tree determines is reusable, so a binding names only what isn't.
    excluded = [entry["check"] for entry in binding.get("reuse", {}).get("exclude", [])]
    if len(set(excluded)) != len(excluded):
        errors.append("/reuse/exclude: a check is excluded once")
    if binding["provider"] is None:
        # A provider's checks are known only once it answers, so only a binding without one can name every id.
        known = {check["id"] for check in [*catalogue, *binding["alwaysRun"], *binding["fallback"]]}
        errors.extend(f"/reuse/exclude: {name} is not one of the binding's checks" for name in excluded if name not in known)
    for index, flake in enumerate(binding.get("flakes", [])):
        if "tests" in flake and not flake["tests"]:
            errors.append(f"/flakes/{index}/tests: name at least one pattern, or leave tests out for the whole check")
        for pattern in flake.get("tests", []):
            try:
                re.compile(pattern)
            except re.error as error:
                errors.append(f"/flakes/{index}/tests: {pattern!r} is not a regular expression: {error}")
    return errors


def started_run(completed: Completed | None) -> bool:
    """Whether a check's run started at all: one that could not start says nothing about the tree."""
    return completed is not None and (completed.timed_out or completed.returncode is not None)


def failed_run(completed: Completed) -> bool:
    return completed.timed_out or completed.returncode != 0


def stopped_run(completed: Completed) -> bool:
    """Whether a run was stopped rather than failed: killed by a signal, or exiting as a stopped run reports one, 128
    plus the signal's number (130 or 143 from a runner interrupted or terminated). Such an exit with no signal sent
    reads as stopped too; 128 itself, or anything above the range, is a failure, and so is a timeout."""
    code = completed.returncode
    return not completed.timed_out and code is not None and (code < 0 or 128 < code <= 128 + HIGHEST_SIGNAL)


# EX_TEMPFAIL: a run that exits with it reached no verdict, for a transient reason, and says nothing of the tree.
TRANSIENT_EXIT = 75


def no_verdict_words(check_id: str, completed: Completed) -> str | None:
    """How a base re-run that reached no verdict on the main line ended, or None when it reached one: a timeout, which
    may be the machine's load as much as the base, or exit 75, a run that deferred for a transient reason."""
    if completed.timed_out:
        return f"{check_id} timed out on the main line, which says nothing of it"
    if completed.returncode == TRANSIENT_EXIT:
        return f"{check_id} deferred (exit {TRANSIENT_EXIT}) on the main line, which says nothing of it"
    return None


def stopped_words(check_id: str, completed: Completed) -> str:
    """How a stopped run ended, as the journal names it."""
    code = completed.returncode
    return f"{check_id} ended by signal {-code}" if code is not None and code < 0 else f"{check_id} exited {code}"


def failure_words(check_id: str, failures: list[str], log: str | None, already: int | None = None) -> str:
    """A failed check as a stop or the journal names it: the check, its failing tests and its log. With ``already``,
    the count of its failures the main line fails too, which ``failures`` list after the new ones."""
    parts = [] if already is None else [f"{len(failures) - already} new, {already} already failing on the main line"]
    if failures:
        more = f" and {len(failures) - STOP_FAILURES} more" if len(failures) > STOP_FAILURES else ""
        parts.append("failing " + ", ".join(failures[:STOP_FAILURES]) + more)
    if log:
        parts.append("log " + log)
    return check_id + (f" ({'; '.join(parts)})" if parts else "")


TITLE_LIMIT = 200


def check_title(check: dict) -> dict:
    """The check's readable name for the record, cut to the record's limit, or nothing when it has none."""
    title = check.get("title")
    if not isinstance(title, str) or not title:
        return {}
    return {"title": title if len(title) <= TITLE_LIMIT else title[:TITLE_LIMIT - 1] + "…"}


# How a check runs, as one digest; the state tool's select compares selections by it too.
check_definition = delivery_state.check_definition
# The names the runner sets on every check itself, whose values say who runs it: never in an environment digest.
# The machine names say which claim a check runs under and which ledger it uses, so a check whose own argv claims runs
# under its runner's claim, in its runner's ledger. They are left out of a run record's names as well as its digest,
# so a record made with or without them compares as it did.
MACHINE_NAMES = (machine.CLAIM_VARIABLE, machine.DIRECTORY_VARIABLE, "XDG_STATE_HOME")
RUNNER_OWNED = frozenset({
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_TERMINAL_PROMPT",
    "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", *MACHINE_NAMES,
})
# The commands that run checks, each of which is one queue turn: the turn claims machine slots before the merge slot.
TURN_COMMANDS = ("check", "run", "batch")


def undetermined(check: dict, binding: dict) -> list[str]:
    """The placeholders other than {treeSha} in a check's argv, its profile's environment and the binding's prepare
    steps: what the tree does not determine, so a recorded run of the check stands for no other. A diff-scoped
    check's result depends on the base it is diffed against, so it is never determined by the tree alone."""
    profile = binding["profiles"].get(check.get("environmentProfile", ""), {"environment": {}})["environment"]
    elements = [*check["argv"], *profile.values(), *(element for argv in binding["prepare"] for element in argv)]
    found = {element for element in elements if PLACEHOLDER.match(element) and PLACEHOLDER.match(element)[1] != "treeSha"}
    if check.get("scope") == "diff":
        found.add("a diff scope")
    return sorted(found)


def check_limit(check: dict, binding: dict, scope_paths: int = 0) -> int:
    """How long a run of ``check`` may take, in whole seconds: its timeoutSeconds, else the binding's
    checkTimeoutSeconds, plus its timeoutPerPath for each of the ``scope_paths`` its scope file holds when it is
    diff-scoped, never above checkTimeoutCeiling, rounded up."""
    limit = check.get("timeoutSeconds", binding["checkTimeoutSeconds"])
    if check.get("scope") == "diff" and check.get("timeoutPerPath"):
        limit += check["timeoutPerPath"] * scope_paths
    return math.ceil(min(limit, binding["checkTimeoutCeiling"]))


def scope_paths(context: "Context") -> int:
    """How many paths the scope file ``context`` names holds, or 0 with none."""
    named = context.values.get("scopeFile")
    if not named:
        return 0
    try:
        return sum(1 for name in Path(named).read_bytes().split(b"\0") if name)
    except OSError:
        return 0


def scoped(check: dict) -> bool:
    """Whether a check is diff-scoped and takes its scope as a file: only then is its base re-run run over the
    candidate's paths and its failures compared. A diff check without {scopeFile} runs and is re-run as a fixed one."""
    return check.get("scope") == "diff" and "{scopeFile}" in check["argv"]


def scopeless(binding: dict) -> list[str]:
    """The ids of the binding's diff-scoped checks that can't take a scope, having no {scopeFile} in their argv."""
    catalogue = (binding.get("selection") or {}).get("catalogue") or []
    checks = {check["id"]: check for check in [*catalogue, *binding["alwaysRun"], *binding["fallback"]]}
    return [name for name, check in checks.items() if check.get("scope") == "diff" and not scoped(check)]


def fact_differences(record: dict, facts: dict) -> list[str]:
    """How a record's environment and host differ from the queue's own run's, by name, never by value."""
    reasons = []
    theirs, ours = record["environment"], facts["environment"]
    if theirs != ours:
        unset = sorted(set(theirs["names"]) - set(ours["names"]))
        extra = sorted(set(ours["names"]) - set(theirs["names"]))
        if unset or extra:
            reasons.append("its environment had other names: "
                           + "; ".join([*([f"{', '.join(unset)} the queue's run doesn't get"] if unset else []),
                                        *([f"{', '.join(extra)} the lane's run didn't get"] if extra else [])]))
        else:
            digested = sorted(name for name in ours["names"]
                              if environment_name(name) not in UNDIGESTED and name not in RUNNER_OWNED)
            reasons.append("its environment differs in the value of one of " + (", ".join(digested) or "its names"))
    if record["host"]["platform"] != facts["host"]["platform"]:
        reasons.append(f"it ran on {record['host']['platform']}, and the queue runs on {facts['host']['platform']}")
    tools = record["host"]["tools"]
    differing = sorted(name for name in {*tools, *facts["host"]["tools"]}
                       if tools.get(name, "absent") != facts["host"]["tools"].get(name, "absent"))
    if differing:
        reasons.append(f"its tools differ: {', '.join(differing)}")
    return reasons


def path_reasons(check: dict, paths: list[str], binding: dict, own: set[str] | None) -> list[str]:
    """Why the paths that differ between a recorded run's tree and the one checked now keep it from standing, if they
    do: none differ, all match selection.unread, or none is in the check's known read set. The binding file is always
    read. ``own`` is a grant's: a path outside it, other than the binding file, counts as unread."""
    if own is not None:
        paths = [path for path in paths if path == BINDING_PATH or path in own]
    if not paths:
        return []
    selection = binding.get("selection") or {}
    if all(path != BINDING_PATH and matches_any(path, selection.get("unread") or []) for path in paths):
        return []
    if BINDING_PATH in paths:
        return ["the binding file changed"]
    shown = ", ".join(paths[:STOP_FAILURES]) + (f" and {len(paths) - STOP_FAILURES} more" if len(paths) > STOP_FAILURES else "")
    # A path the candidate touched counts as usual under a grant: a known read set still says whether it is read.
    entries = [entry for entry in selection.get("readers") or [] if check["id"] in entry["checks"]]
    if entries and all(entry.get("complete") is True for entry in entries):
        read = [path for path in paths if matches_any(path, [pattern for entry in entries for pattern in entry["paths"]])]
        return [f"it reads {', '.join(read[:STOP_FAILURES])}, which changed since the lane's run"] if read else []
    if own is not None:
        return [f"the candidate changes {shown} since the lane's run"]
    return [f"the tree is not the one the lane's run checked, and its read set is unknown: {shown} differ"]


def listed_reasons(files: list[str], paths: list[str]) -> list[str]:
    """Why the paths that differ since a sealed run keep its pass from standing: the check lists one of them. The list
    is everything the run held, so nothing else is asked: no unread pattern, readers entry or grant."""
    read = [path for path in paths if matches_any(path, files)]
    more = f" and {len(read) - STOP_FAILURES} more" if len(read) > STOP_FAILURES else ""
    return [f"it lists {', '.join(read[:STOP_FAILURES])}{more}, which changed since the lane's run"] if read else []


def sealed_fields(run: dict) -> dict:
    """What a row keeps of the sealed run it stands on, or nothing for a run in a whole checkout."""
    return {"sealed": True, "definition": run["definition"]} if run.get("sealed") else {}


# What separates the paths in a command's output from the words around them.
OUTPUT_WORD = re.compile(r"""[^\s'"`()\[\]{}<>,;:=|*]+""")


def named_paths(output: str, held: set[str], cwd: str, root: Path) -> list[str]:
    """The paths of ``held`` that ``output`` names, a folder of theirs with a final slash: as they are, from the check's
    ``cwd``, or in full under ``root``. A bare word is a folder only under ``root``, since many words are folders'."""
    for prefix in (str(root), str(root).removeprefix("/private")):
        output = output.replace(prefix + "/", "\0")
    folders = {parent.as_posix() for path in held for parent in PurePosixPath(path).parents} - {"."}
    found: set[str] = set()
    for word in set(OUTPUT_WORD.findall(output)):
        _, inside_root, path = word.rpartition("\0")
        path = posixpath.normpath(path.rstrip("."))
        for name in {path} if inside_root else {path, posixpath.normpath(posixpath.join(cwd, path))}:
            if name in held:
                found.add(name)
            elif name in folders and (inside_root or "/" in path):
                found.add(name + "/")
    # A path the split above would cut is looked for whole.
    found.update(path for path in held if OUTPUT_WORD.fullmatch(path) is None and path in output)
    return sorted(found)


def selection_errors(checks: list[dict], binding: dict, check_cwd: Path | None) -> list[str]:
    """Problems with a list of checks: the provider contract's semantic rules."""
    problems = []
    ids = [check["id"] for check in checks]
    if len(ids) != len(set(ids)):
        problems.append("check ids must be unique")
    selected = set(ids)
    for check in checks:
        if not check["argv"]:
            problems.append(f"{check['id']}: argv must not be empty")
        missing = [name for name in check["prerequisites"] if name not in selected]
        if missing:
            problems.append(f"{check['id']}: prerequisites name unselected checks {missing}")
        timeout = check.get("timeoutSeconds")
        if timeout is not None and timeout > binding["checkTimeoutCeiling"]:
            problems.append(f"{check['id']}: timeoutSeconds above the ceiling")
        if check.get("timeoutPerPath") == 0:
            problems.append(f"{check['id']}: timeoutPerPath must be a positive number of seconds; fix: remove it")
        if check_cwd is not None and inside(check_cwd, check["cwd"]) is None:
            problems.append(f"{check['id']}: cwd leaves the checkout")
        if check_cwd is None and (Path(check["cwd"]).is_absolute() or ".." in Path(check["cwd"]).parts):
            problems.append(f"{check['id']}: cwd leaves the checkout")
        if check.get("scope") != "diff":
            if "{scopeFile}" in check["argv"]:
                problems.append(f"{check['id']}: {{scopeFile}} is given only to a diff-scoped check; fix: set scope "
                                "to diff, or remove it")
            if "preExisting" in check:
                problems.append(f"{check['id']}: preExisting applies only to a diff-scoped check; fix: set scope to "
                                "diff, or remove it")
            if "timeoutPerPath" in check:
                problems.append(f"{check['id']}: timeoutPerPath applies only to a diff-scoped check, whose scope it "
                                "counts; fix: set scope to diff, or remove it")
    problems += check_failures.declaration_errors(checks)
    problems += delivery_state.listed_check_problems(checks, binding)
    if not problems and order_checks(checks) is None:
        problems.append("prerequisites form a cycle")
    return problems


def start_order(checks: list[dict], guards: list[str], history: dict) -> tuple[set[str], list[dict]]:
    """The order a run starts its checks in, and the guard group: the binding's guards and every check they need,
    first, in the given order; then the rest, longest first by their median in ``history``, those with none last.
    Prerequisites still start before the checks that need them. It changes which check starts when, never which run."""
    by_id = {check["id"]: check for check in checks}
    group: set[str] = set()

    def need(name: str) -> None:
        if name in by_id and name not in group:
            group.add(name)
            for prerequisite in by_id[name]["prerequisites"]:
                need(prerequisite)

    for name in guards:
        need(name)
    median = lambda check: delivery_state.median_seconds(history.get(check["id"], {}).get("seconds", []))
    rest = sorted((check for check in checks if check["id"] not in group),
                  key=lambda check: (median(check) is None, -(median(check) or 0)))
    preferred = [check for check in checks if check["id"] in group] + rest
    return group, order_checks(preferred) or preferred


def order_checks(checks: list[dict]) -> list[dict] | None:
    """Prerequisites first, otherwise in the given order; None on a cycle."""
    remaining = list(checks)
    done: set[str] = set()
    ordered = []
    while remaining:
        ready = [check for check in remaining if all(name in done for name in check["prerequisites"])]
        if not ready:
            return None
        first = ready[0]
        ordered.append(first)
        done.add(first["id"])
        remaining.remove(first)
    return ordered


# ---------------------------------------------------------------------------
# Processes


@dataclass
class Completed:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float
    # The CPU seconds of the process and every descendant it waited for, where it was reaped with wait4.
    cpuSeconds: float | None = None


def run_process(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float | None = None,
    stdin: str | None = None,
    track: Callable[[subprocess.Popen], None] | None = None,
    untrack: Callable[[subprocess.Popen], None] | None = None,
    measure: bool = False,
) -> Completed:
    """Run ``argv`` without a shell, in its own process group.

    On timeout the whole group is stopped as ``kill_group`` says: asked first,
    then killed, so children a check spawned go with it. A missing executable
    is reported as a failure, not raised. ``track`` is given the process once
    it starts, and ``untrack`` once it has ended, so a caller can stop its
    group meanwhile, by the pid it started. With ``measure``, the process is
    reaped with ``os.wait4`` where the system has it, so the result carries
    its CPU seconds.
    """
    started = time.monotonic()
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # Explicit UTF-8, never the locale's encoding: a Windows code page
            # cannot decode or encode every character a tool may print.
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as error:
        return Completed(None, "", str(error), False, time.monotonic() - started)
    if track is not None:
        track(process)
    try:
        if os.name != "nt" and hasattr(os, "wait4"):
            return _communicate_measured(process, timeout, started, stdin=stdin, measure=measure)
        return _communicate(process, stdin, timeout, started)
    finally:
        if untrack is not None:
            untrack(process)


def _communicate(process: subprocess.Popen, stdin: str | None, timeout: float | None, started: float) -> Completed:
    """Wait for a started process, killing its group when it runs past ``timeout``: Windows' way, where a pipe can't
    be watched with a selector."""
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(process)
        try:
            stdout, stderr = process.communicate(timeout=DRAIN_SECONDS)
        except subprocess.TimeoutExpired:
            # Something outside the group still holds the pipes: stop waiting for it.
            with contextlib.suppress(OSError):
                process.kill()
            for stream in (process.stdout, process.stderr):
                with contextlib.suppress(OSError):
                    stream.close()  # type: ignore[union-attr]
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=DRAIN_SECONDS)
            stdout, stderr = "", ""
        return Completed(None, stdout, stderr, True, time.monotonic() - started)
    return Completed(process.returncode, stdout, stderr, False, time.monotonic() - started)


def _communicate_measured(process: subprocess.Popen, timeout: float | None, started: float, stdin: str | None = None,
                          measure: bool = True) -> Completed:
    """``_communicate`` on POSIX: ``stdin`` written and both pipes read to their end in this thread, then the process
    reaped with ``os.wait4``, so with ``measure`` the CPU of the process and what it waited for is measured.

    A timeout stops the whole group as ``kill_group`` says, spending the grace reading both pipes with the leader
    left unreaped, so a check that prints as it stops never blocks on a full pipe and its group id stays reserved, and
    ends the run as timed out. After the kill the pipes are drained for at most ``DRAIN_SECONDS``: a descendant
    outside the group that still holds them is not waited for.
    """
    streams = {process.stdout.fileno(): [], process.stderr.fileno(): []}  # type: ignore[union-attr]
    order = list(streams)
    selector = selectors.DefaultSelector()
    for descriptor in streams:
        selector.register(descriptor, selectors.EVENT_READ)
    data = (stdin or "").encode("utf-8")
    written = 0
    writer = process.stdin.fileno() if data else None  # type: ignore[union-attr]
    if writer is None:
        with contextlib.suppress(OSError):
            process.stdin.close()  # type: ignore[union-attr]
    else:
        selector.register(writer, selectors.EVENT_WRITE)

    def stop_writing() -> None:
        nonlocal writer
        if writer is not None:
            selector.unregister(writer)
            writer = None
            with contextlib.suppress(OSError):
                process.stdin.close()  # type: ignore[union-attr]

    def read_until(deadline: float | None) -> None:
        nonlocal written
        while selector.get_map():
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return
            for key, _ in selector.select(0.5 if left is None else min(left, 0.5)):
                if key.fd == writer:
                    try:
                        written += os.write(key.fd, data[written:written + select.PIPE_BUF])
                    except BrokenPipeError:
                        written = len(data)
                    if written >= len(data):
                        stop_writing()
                    continue
                chunk = os.read(key.fd, 65536)
                if chunk:
                    streams[key.fd].append(chunk)
                else:
                    selector.unregister(key.fd)

    def reading() -> bool:
        """Whether either output pipe is still open."""
        return any(key.fd in streams for key in selector.get_map().values())

    def reap(deadline: float | None) -> float | None:
        while True:
            try:
                pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            except ChildProcessError:
                return None
            if pid:
                process.returncode = os.waitstatus_to_exitcode(status)
                return round(usage.ru_utime + usage.ru_stime, 3)
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(0.01)

    def text(descriptor: int) -> str:
        # As text mode's communicate gives it: UTF-8, undecodable bytes replaced, every line end as "\n".
        decoded = b"".join(streams[descriptor]).decode("utf-8", errors="replace")
        return decoded.replace("\r\n", "\n").replace("\r", "\n")

    def closed() -> None:
        selector.close()
        for stream in (process.stdout, process.stderr):
            with contextlib.suppress(OSError):
                stream.close()  # type: ignore[union-attr]

    def grace(deadline: float) -> None:
        """Read both pipes until they reach their end and the leader has exited, or ``deadline`` passes."""
        while time.monotonic() < deadline:
            if reading():
                read_until(min(deadline, time.monotonic() + 0.05))
            else:
                time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
            if not reading() and exited(process):
                return

    deadline = None if timeout is None else started + timeout
    read_until(deadline)
    cpu = None
    if not selector.get_map():
        cpu = reap(deadline)
        if process.returncode is not None:
            closed()
            return Completed(process.returncode, text(order[0]), text(order[1]), False, time.monotonic() - started,
                             cpu if measure else None)
    stop_writing()
    kill_group(process, grace)
    read_until(time.monotonic() + DRAIN_SECONDS)
    if reading():
        # Something outside the group still holds the pipes: stop waiting for it, keeping what it said so far.
        with contextlib.suppress(OSError):
            process.kill()
    stdout, stderr = text(order[0]), text(order[1])
    closed()
    cpu = reap(time.monotonic() + DRAIN_SECONDS)
    return Completed(None, stdout, stderr, True, time.monotonic() - started, cpu if measure else None)


def exited(process: subprocess.Popen) -> bool:
    """Whether a process has exited, without reaping it, so its pid keeps its group's id reserved: ``waitid`` with
    WNOWAIT where the system has it, a kqueue's exit filter on macOS, else never known."""
    if hasattr(os, "waitid"):
        try:
            return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
        except ChildProcessError:
            return True
    if hasattr(select, "kqueue"):
        queue = select.kqueue()
        try:
            watch = select.kevent(process.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                                  fflags=select.KQ_NOTE_EXIT)
            return bool(queue.control([watch], 1, 0))
        except ProcessLookupError:
            # A zombie can't be watched: it has exited.
            return True
        except OSError:
            return False
        finally:
            queue.close()
    return False


def version_numbers(text: str) -> tuple[int, ...] | None:
    """A dotted version (`v22.6.0`, `22.6.0`) as numbers, or None."""
    found = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(n) for n in found.group(1).split(".")) if found else None


def version_meets(version: tuple[int, ...], minimum: tuple[int, ...]) -> bool:
    """Compared number by number, a missing number counting as 0, so 100.0.0 meets 9.0.0."""
    width = max(len(version), len(minimum))
    return tuple(version) + (0,) * (width - len(version)) >= tuple(minimum) + (0,) * (width - len(minimum))


def node_minimum() -> tuple[int, ...] | None:
    """The runtime's nodeMinimum, or None when the generation declares none."""
    try:
        wanted = json.loads(RUNTIME_DESCRIPTOR.read_text(encoding="utf-8")).get("nodeMinimum")
    except (OSError, ValueError, AttributeError):
        return None
    return version_numbers(wanted) if isinstance(wanted, str) else None


def node_on(environment: dict[str, str], cwd: Path) -> str | None:
    """The version of the first `node` on an environment's PATH, as `node --version` prints it less its `v`, asked in
    `cwd`, the check's own folder, where a version manager's shim picks the Node it runs; None when that PATH holds no
    `node`, or the one there prints nothing."""
    node = shutil.which("node", path=environment.get("PATH", ""))
    if node is None:
        return None
    try:
        done = subprocess.run([node, "--version"], cwd=cwd, env=environment, capture_output=True, text=True,
                              timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    said = done.stdout.strip()
    return said[1:] if said.startswith("v") else said or None


def node_fields(version: str | None, minimum: tuple[int, ...] | None) -> dict:
    """A check result's Node members: `node` always, and `nodeBelowMinimum: true` only when the runtime declares a
    minimum and the node is below it. The mark explains a failure; it never changes the check's own verdict."""
    numbers = version_numbers(version) if version else None
    below = minimum is not None and numbers is not None and not version_meets(numbers, minimum)
    return {"node": version, **({"nodeBelowMinimum": True} if below else {})}


def kill_group(process: subprocess.Popen, grace: Callable[[float], None] | None = None) -> None:
    """Kill a process and everything it started.

    On POSIX the process leads its own session, so the whole group goes. With ``grace``, a timed-out check's stop:
    the group is sent SIGTERM first, ``grace`` is given the time STOP_GRACE_SECONDS ends at to read the pipes until the
    leader has exited and both reach their end, and then the group is sent SIGKILL whatever the leader did, so a child
    that ignored SIGTERM never outlives a leader that obeyed it. ``grace`` never reaps the leader, so the group's id
    is still its own. Without it the group is killed at once. On Windows the process starts in a new process group
    and ``taskkill /T`` ends its tree at once; a descendant that already detached from the tree survives, and the
    bounded drain in ``run_process`` keeps the runner from waiting on it.
    """
    if os.name == "nt":
        with contextlib.suppress(OSError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
        with contextlib.suppress(OSError):
            process.kill()
        return
    if grace is not None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGTERM)
        grace(time.monotonic() + STOP_GRACE_SECONDS)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


# ---------------------------------------------------------------------------
# The runner


@dataclass
class Context:
    """Values a placeholder can take. Missing ones are refused when used."""

    values: dict[str, str] = field(default_factory=dict)

    def with_values(self, **values: str | None) -> "Context":
        merged = dict(self.values)
        merged.update({key: value for key, value in values.items() if value is not None})
        return Context(merged)

    def element(self, element: str) -> str:
        match = PLACEHOLDER.match(element)
        if not match or match[1] not in PLACEHOLDERS:
            return element
        if match[1] not in self.values:
            raise Stop("binding_invalid", f"{element} has no value at this step")
        value = self.values[match[1]]
        if match[1] == "checkMode" and (not isinstance(value, str) or value not in ("single", "batch")):
            raise Stop("binding_invalid", "{checkMode} must be exactly single or batch")
        return value

    def argv(self, argv: list[str]) -> list[str]:
        return [self.element(element) for element in argv]


@dataclass
class Result:
    subcommand: str
    candidate: str | None
    startedAt: str = field(default_factory=now)
    outcome: str = "stopped"
    stop: dict | None = None
    base: str | None = None
    baseHead: str | None = None
    head: str | None = None
    syncedHead: str | None = None
    mergedHead: str | None = None
    hooksBypassed: bool = False
    selection: dict | None = None
    checks: list[dict] = field(default_factory=list)
    release: dict | None = None
    notes: list[str] = field(default_factory=list)

    def document(self) -> dict:
        return {
            "schemaVersion": RESULT_VERSION,
            "subcommand": self.subcommand,
            "candidate": self.candidate,
            "outcome": self.outcome,
            "stop": self.stop,
            "startedAt": self.startedAt,
            "finishedAt": now(),
            "base": self.base,
            "baseHead": self.baseHead,
            "head": self.head,
            "syncedHead": self.syncedHead,
            "mergedHead": self.mergedHead,
            "hooksBypassed": self.hooksBypassed,
            "selection": self.selection,
            "checks": self.checks,
            "release": self.release,
            "notes": self.notes,
        }


Seam = Callable[["Runner", str], None]


class InlineExecutor(concurrent.futures.Executor):
    """Runs each submitted call at once, on the caller's thread, so an interrupt reaches it directly."""

    def __init__(self, max_workers: int = 1) -> None:
        del max_workers

    def submit(self, fn, /, *args, **kwargs) -> concurrent.futures.Future:  # type: ignore[override]
        future: concurrent.futures.Future = concurrent.futures.Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except Exception as error:  # noqa: BLE001 - delivered through the future, as a pool would
            future.set_exception(error)
        return future


@dataclass
class Probe:
    """One check run on a prefix of a batch: what failed, what was selected, where it ran, and its result."""

    failed: list[dict]
    checks: list[dict]
    checkout: Path
    changes: list[dict]
    result: Result
    # The passes this run reused from members' stopped runs, as stopped_reuse found them.
    again: dict


@dataclass
class Member:
    """One candidate in a batch: what it resolved to, and the commit and tree the batch built with it."""

    subject: str
    item: dict
    branch: str
    head: str
    commit: str
    tree: str


def breaks_since_repair(journal: list[dict]) -> list[dict]:
    """The base.broken entries journaled since the last base.repaired, oldest first."""
    since = max((entry["id"] for entry in journal if entry["kind"] == "base.repaired"), default=0)
    return [entry for entry in journal if entry["id"] > since and entry["kind"] == "base.broken"]


# A lane run's progress file, lane-runs/<KEY>.json beside the record: its version, and how long a writer waits for it.
RUN_PROGRESS = "lane-run/1"
RUN_PROGRESS_LOCK_SECONDS = 2.0


def read_run_progress(path: Path) -> dict | None:
    """What a progress file says, or None when it is missing or isn't one."""
    try:
        said = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(said, dict) or said.get("version") != RUN_PROGRESS or not isinstance(said.get("run"), str)
            or not isinstance(said.get("results"), list)):
        return None
    return said


def run_result(record: dict) -> dict:
    """One finished check as a lane run's file and closing entry carry it: its id, result and seconds, and at most
    STOP_FAILURES of its failing tests with how many more there are. Never its log, whose path is this machine's."""
    ids = [name[:2048] for name in record.get("failures") or [] if isinstance(name, str) and name]
    more = max(0, len(ids) - STOP_FAILURES) + (record.get("more") or 0)
    return {"check": record["check"], "result": record["result"],
            **({"seconds": record["seconds"]} if "seconds" in record else {}),
            **({"partial": True} if record.get("only") else {}),
            **({"failing": ids[:STOP_FAILURES]} if ids else {}), **({"more": more} if more else {})}


class RunProgress:
    """What a lane's run says while it goes, in a file written whole, by rename, at each step. Two processes write it in
    turn: the ``gate`` or ``check`` whose run it is, and the run-checks it starts. It shows where the run is and is
    evidence of nothing: a write that fails is dropped, and never fails the run.

    A story has one file, its latest run's: once a later run has taken it, an earlier one writes no more.
    """

    def __init__(self, path: Path, document: dict) -> None:
        self.path = path
        self.document = document

    @classmethod
    def begin(cls, path: Path, **facts: object) -> "RunProgress":
        """A run's file from its start, still preparing, taking the path from whatever run it named."""
        at = now()
        progress = cls(path, {"version": RUN_PROGRESS, "run": uuid.uuid4().hex, "startedAt": at, "total": 0, "done": 0,
                              "results": [], "preparing": True, "check": None, "waiting": None, "advancedAt": at,
                              **facts})
        progress._save(take=True)
        return progress

    @classmethod
    def join(cls, path: Path, run: str | None, total: int) -> "RunProgress":
        """run-checks' side: the run ``run`` that the file names, or whatever run it names when none is given. A run of
        its own when the file is missing or unreadable."""
        said = read_run_progress(path)
        if said is not None:
            # Another run's file is kept as this run's own document, so `_save` sees the difference and writes nothing.
            return cls(path, said if run in (None, said["run"]) else {**said, "run": run})
        return cls.begin(path, **({"run": run} if run else {}), kind="check", total=total)

    def write(self, *, advanced: bool = False, **changes: object) -> None:
        """Change the document and write it. ``advanced`` moves ``advancedAt``: a check started or ended, a claim was
        admitted, or preparation ended. Nothing else counts as advancing."""
        self.document.update(changes)
        self.document["done"] = len(self.document["results"])
        self.document["total"] = max(self.document["total"], self.document["done"])
        if advanced:
            self.document["advancedAt"] = now()
        self._save()

    def ended(self, record: dict) -> None:
        """A check ended, or was skipped because one it needs didn't pass."""
        self.write(advanced=True, check=None, results=[*self.document["results"], run_result(record)])

    def sync(self) -> None:
        """Take what the other process of this run wrote."""
        said = read_run_progress(self.path)
        if said is not None and said["run"] == self.document["run"]:
            self.document = said

    def _save(self, take: bool = False) -> None:
        with contextlib.suppress(OSError, ValueError, TypeError, delivery_state.StateError):
            self.path.parent.mkdir(exist_ok=True)
            # Held over the read and the rename, so an earlier run's write never lands on a later run's file.
            with delivery_state.file_lock(self.path.with_suffix(".lock"), RUN_PROGRESS_LOCK_SECONDS):
                there = None if take else read_run_progress(self.path)
                if there is None or there["run"] == self.document["run"]:
                    delivery_state._write_atomically(self.path, delivery_state.dumps(self.document))


def slot_doing(subcommand: str, subjects: list[str]) -> dict | None:
    """What a queue command holds the base's merge slot for, as its holder and waiter files say: a release, or the
    check or merge of its first candidate."""
    if subcommand == "release":
        return {"what": "release"}
    what = {"run": "check", "batch": "check", "check": "check", "merge": "merge"}.get(subcommand)
    return {"what": what, "subject": subjects[0]} if what and subjects else None


class Runner:
    """One runner invocation against one repository.

    ``seams`` maps a step name to a callable run at that point, so tests can
    make every race deterministic. Names include ``after_start``,
    ``after_resolve``, ``after_sync``, ``after_check`` and ``before_merge``.
    """

    def __init__(
        self,
        repository: Path,
        state_directory: Path,
        *,
        remote: str,
        base: str,
        lead: str = "lead",
        lock_wait: float = 0.0,
        seams: dict[str, Seam] | None = None,
        renderer: list[str] | None = None,
        slot_wait: float | None = None,
        after_merge: bool = False,
        conditional=None,
        # ``renderer`` is the interpreter prefix the wrapper runs under. ``slot_wait`` bounds the wait for the base's
        # merge slot, the binding's checkTimeoutSeconds when None; ``after_merge`` says this queue's last command merged.
    ) -> None:
        self.repository = repository.resolve()
        self.state_directory = state_directory.resolve()
        self.remote = remote
        self.base = base
        self.lead = lead
        self.lock_wait = lock_wait
        self.slot_wait = slot_wait
        self.after_merge = after_merge
        self.conditional = conditional
        self.seams = seams or {}
        self.renderer = renderer or [sys.executable, "-B"]
        # Notes collected while a subcommand runs, such as a failed render.
        self.notes: list[str] = []
        self.binding: dict = {}
        self.work_root = Path()
        # Until the binding is read, git runs with a private empty hooks
        # directory, so even the first fetch fires no repository hook.
        self._bootstrap_hooks = Path(tempfile.mkdtemp(prefix="merge-queue-hooks-"))
        # Whichever way this runner ends, short of the process being killed.
        weakref.finalize(self, shutil.rmtree, self._bootstrap_hooks, ignore_errors=True)
        self.hooks_directory: Path | None = self._bootstrap_hooks
        self.hooks_bypassed = False
        # What a run reads once, since none of it can change within the run (see load): that --repo is the top
        # level, each branch name's validity, the binding at each base commit with its refusal, and the workRoot the
        # full guard last passed.
        self._top_level = False
        self._valid_branches: dict[str, bool] = {}
        self._bindings: dict[str, dict | Stop] = {}
        self._guarded: Path | None = None
        # The load prepared just did, for its step's own load to take while the record is as it was: (base head, the
        # record's key when that load read it). Taken once, and dropped when the step ends.
        self._prepared_load: tuple[str, tuple] | None = None
        self._loaded_key: tuple = ()
        # Candidates whose merge began in this runner: the forge may have them, so they are never put back.
        self.merging: set[str] = set()
        self.checkouts: list[Path] = []
        # The checks the last check step carried over a base move, so run can tell a re-sync that carried nothing.
        self.carried_now: list[str] = []
        # Each lone candidate's passed checks from the run under way, kept on its row only if a failed check stops it.
        self.stopping: dict[str, dict] = {}
        # The entries a later entry names as its cause: each subject's check start this run, its failed checks by id,
        # its base re-run's start and verdict, and the last break journaled.
        self.started: dict[str, int] = {}
        self.failed: dict[str, dict[str, int]] = {}
        self.rerun_started: dict[str, int] = {}
        self.verdicts: dict[str, tuple[int, str]] = {}
        self.last_break: int | None = None
        # A lone candidate's run being checked, by subject: the head it checks, and the check.superseded that ended
        # it once seen. Its processes are tracked so that entry can stop their groups.
        self.checked: dict[str, str] = {}
        self.ended: dict[str, dict] = {}
        self.pending_verdicts: dict[str, dict] = {}
        # Per subject, each diff check a base re-run found failing where the candidate does: its new failure ids, and
        # those the main line fails too, in the candidate's order.
        self.pre_existing: dict[str, dict[str, dict]] = {}
        self.pending_judged: dict[str, list[dict]] = {}
        self._live: set[subprocess.Popen] = set()
        self._live_lock = threading.Lock()
        self._stopping = False
        self._counter = 0
        self._logs = 0
        # The machine claim this runner's turn holds, set before the merge slot; and the claim a run-checks check runs
        # under, which run-checks' own options shape. Each process this runner starts is told which claim it runs under.
        self.turn_claim: machine.Claim | None = None
        self.check_claim: machine.Claim | None = None
        self.now_why: str | None = None
        self.wait_seconds: float | None = None
        # Whose run-checks' claims are, by delivery and story, and the progress file it keeps, when it is given them.
        self.claim_names: dict[str, str | None] = {}
        self.progress_file: tuple[Path, str | None] | None = None
        self.progress: RunProgress | None = None
        # The clock and sleep a forge step's retries read, which tests replace.
        self.clock: Callable[[], float] = time.monotonic
        self.sleep: Callable[[float], None] = time.sleep
        self._machine: machine.Ledger | None = None
        self._machine_repository: str | None = None
        self._tool_digests: dict[tuple[str, int, int], str] = {}
        # Whether a check that lists its files runs with only those: a delivery with an integration step, or
        # run-checks --sealed. Then the commit each checkout holds, the listed files read so far, by commit and check,
        # and what a failed sealed run said of its list, by checkout and check.
        self.sealing = False
        self.commits: dict[Path, str] = {}
        self._listed: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
        self._held: dict[str, list[tuple[str, str, str]]] = {}
        self.sealed_said: dict[tuple[Path, str], str] = {}
        # run-checks' base for what the candidate changes; the queue's is its context's.
        self.sealed_since: str | None = None

    # -- git ---------------------------------------------------------------

    def environment(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        """The environment the runner's own steps run with: its own, less what would move git elsewhere, plus the
        binding's. A check and a prepare step get ``check_environment`` instead."""
        env = {
            key: value for key, value in os.environ.items()
            if key not in GIT_LOCATION_VARIABLES and key not in GIT_PATHSPEC_VARIABLES
            and not re.match(r"GIT_CONFIG_(KEY|VALUE)_\d+\Z", key)
        }
        env = self.declared(env, extra)
        env.update(self.machine_environment())
        return env

    def check_environment(self, profile: dict[str, str] | None = None,
                          context: Context | None = None) -> tuple[dict[str, str], dict, list[str]]:
        """The environment a check or a prepare step runs with, what its run record says of it, and the inherited
        names it drops.

        It is declared, not inherited: the fixed baseline, the names the binding lists in ``inherit``, then the
        binding's environment, the check's profile (``profile``, its placeholders filled from ``context``), the git
        identity and the hooks directory. The record holds the names the check received and a sha256 over the sorted
        name=value pairs that decide the run: the locale, the inherited names, the binding's environment and the
        profile, a ``{workRoot}`` or ``{treeSha}`` value as its placeholder. Where and by whom the run happens is
        passed but not digested, and no value is ever recorded.
        """
        context = context or Context()
        baseline = {environment_name(name) for name in (*CHECK_BASELINE, *(WINDOWS_BASELINE if WINDOWS else ()))}
        listed = {environment_name(name) for name in self.binding.get("inherit", [])}

        machine_names = {environment_name(name) for name in MACHINE_NAMES}

        def kept(name: str) -> bool:
            name = environment_name(name)
            if name in machine_names:
                # The runner sets these itself, below, and they are never inherited, listed or digested.
                return False
            return name in baseline or name in listed or name.startswith("LC_")

        inherited = {key: value for key, value in os.environ.items() if kept(key)}
        dropped = sorted(key for key in os.environ if not kept(key) and environment_name(key) not in machine_names)
        profile = profile or {}
        resolved = {key: context.element(value) for key, value in profile.items()}
        # A value made from workRoot says where the run happens, and one made from the tree is the tree's, which the
        # record names already: each is digested as its placeholder, as a check's definition digests its argv.
        stable = {key: value if PLACEHOLDER.match(value) and PLACEHOLDER.match(value)[1] in ("workRoot", "treeSha")
                  else context.element(value) for key, value in profile.items()}
        digested = {key: value for key, value in inherited.items() if environment_name(key) not in UNDIGESTED}
        digested.update(self.binding.get("environment", {}))
        digested.update(stable)
        digested = {key: value for key, value in digested.items() if environment_name(key) not in machine_names}
        env = self.declared(dict(inherited), resolved)
        text = json.dumps(sorted(digested.items()), ensure_ascii=True, separators=(",", ":"))
        facts = {"names": sorted(key for key in env if environment_name(key) not in machine_names),
                 "digest": "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()}
        env.update(self.machine_environment())
        return env, facts, dropped

    # -- the machine ledger --------------------------------------------------

    def machine_environment(self) -> dict[str, str]:
        """The runner-owned machine names every process this runner starts gets: the claim it runs under, when there
        is one, and the ledger's location. The directory is always the one this runner resolved, which outranks
        XDG_STATE_HOME and HOME, so a binding or profile that sets either still leaves its checks in this ledger."""
        values = {name: os.environ[name] for name in MACHINE_NAMES[2:] if os.environ.get(name)}
        values[machine.DIRECTORY_VARIABLE] = str(self.ledger().directory)
        claim = self.check_claim or self.turn_claim
        named = claim.id if claim is not None else None
        if named:
            values[machine.CLAIM_VARIABLE] = named
        return values

    def ledger(self) -> machine.Ledger:
        if self._machine is None:
            self._machine = machine.Ledger()
            self._machine_repository = machine.repository_identity(self.repository)
        return self._machine

    def near_limit(self, check: dict, limit: int) -> float | None:
        """The slowest passed run the machine ledger holds for ``check``, when it reaches NEAR_LIMIT of ``limit``."""
        with contextlib.suppress(machine.LedgerUnavailable, OSError):
            slowest = self.ledger().estimate(self._machine_repository, "check", check["id"]).get("slowest")
            if slowest is not None and slowest >= NEAR_LIMIT * limit:
                return slowest
        return None

    def check_slots(self, ids: list[str], binding: dict | None = None) -> int:
        """The machine slots a set of checks takes: the largest measured slots among them, times as many as run at once."""
        if not ids:
            return 1
        ledger = self.ledger()
        largest = max(ledger.estimate(self._machine_repository, "check", name)["slots"] for name in ids)
        parallel = (self.binding if binding is None else binding).get("parallelChecks", 1)
        return max(1, largest * min(max(int(parallel), 1), len(ids)))

    def expected_checks(self, subjects: list[str]) -> tuple[list[str], dict]:
        """The checks a turn expects to run, before it holds the slot: each candidate's lead selection at its handed
        head, where the binding lets the lead select, and otherwise the binding's alwaysRun and fallback checks."""
        binding: dict = {}
        for ref in (f"{PRIVATE_REF}/base", f"refs/remotes/{self.remote}/{self.base}"):
            shown = self.git("show", f"{ref}:{BINDING_PATH}", check=False)
            with contextlib.suppress(ValueError, TypeError):
                found = json.loads(shown.stdout)
                if isinstance(found, dict):
                    binding = found
                    break
        items = {}
        with contextlib.suppress(delivery_state.StateError, OSError, KeyError):
            items = {item["subject"]: item for item in delivery_state.read_state(self.state_directory)["queue"]}
        lead = bool((binding.get("selection") or {}).get("lead"))
        ids: list[str] = []
        unselected = False
        for subject in subjects:
            item = items.get(subject) or {}
            selection = item.get("leadSelection")
            if lead and selection and selection.get("head") == item.get("head"):
                ids += [check["id"] for check in selection.get("checks", []) if isinstance(check, dict)]
            else:
                unselected = True
        if unselected:
            ids += [check["id"] for key in ("alwaysRun", "fallback") for check in binding.get(key) or []
                    if isinstance(check, dict) and "id" in check]
        return list(dict.fromkeys(ids)), binding

    def delivery_name(self) -> str:
        delivery = self.state_directory.name
        with contextlib.suppress(delivery_state.StateError, OSError, KeyError):
            delivery = delivery_state.read_state(self.state_directory)["meta"]["headline"]
        return delivery

    def claim_turn(self, subjects: list[str], *, wait: bool = True) -> machine.Claim:
        """Claim this turn's machine slots before any merge slot is held, waiting while the machine is full; with
        ``wait`` false, only request them, for the caller to poll and to resize as members join with ``join_turn``."""
        ledger = self.ledger()
        request = ledger.acquire if wait else ledger.request
        return request("check", "turn", slots=self.turn_slots(subjects), repository=self._machine_repository,
                       delivery=self.delivery_name(), **turn_names(subjects))

    def turn_slots(self, subjects: list[str]) -> int:
        try:
            return self.check_slots(*self.expected_checks(subjects))
        except (RuntimeError, OSError, ValueError, KeyError, TypeError):
            return 1

    def join_turn(self, claim: machine.Claim, members: list[str]) -> bool:
        """Resize and relabel a waiting turn's claim for its members, keeping its place in the machine's line. False
        when the claim was admitted since its last poll, so the turn's members are already fixed."""
        try:
            return claim.resize(self.turn_slots(members), **turn_names(members))
        except machine.LedgerUnavailable:
            return True

    def resize_turn(self, checks: list[dict]) -> None:
        """Resize the turn's claim, under the slot, to the checks the queue selected."""
        if self.turn_claim is None or not machine.slot_held():
            return
        with contextlib.suppress(ValueError, machine.LedgerUnavailable):
            self.turn_claim.resize(self.check_slots([check["id"] for check in checks]))

    def record_cost(self, check: dict, completed: Completed) -> None:
        """Keep a check's run in the machine's cost record, under its own id, whoever claimed for it."""
        result = "timedOut" if completed.timed_out else "passed" if completed.returncode == 0 else "failed"
        measured = machine.Measured(completed.returncode if completed.returncode is not None else -1,
                                    round(completed.seconds, 3), completed.cpuSeconds, result)
        with contextlib.suppress(machine.LedgerUnavailable, OSError):
            self.ledger().record_cost(self._machine_repository, "check", check["id"], measured)

    def declared(self, env: dict[str, str], extra: dict[str, str] | None = None) -> dict[str, str]:
        """``env`` with the binding's environment, ``extra``, the git identity and the hooks directory on top."""
        env.update(self.binding.get("environment", {}))
        if extra:
            env.update(extra)
        env.update({
            "GIT_AUTHOR_NAME": IDENTITY[0],
            "GIT_AUTHOR_EMAIL": IDENTITY[1],
            "GIT_COMMITTER_NAME": IDENTITY[0],
            "GIT_COMMITTER_EMAIL": IDENTITY[1],
            "GIT_TERMINAL_PROMPT": "0",
        })
        if self.hooks_directory is not None:
            # Every git a declared argv runs gets the same empty hooks directory.
            env.update({
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "core.hooksPath",
                "GIT_CONFIG_VALUE_0": str(self.hooks_directory),
            })
        return env

    def git(self, *args: str, cwd: Path | None = None, check: bool = True, stdin: str | None = None) -> Completed:
        prefix = ["git"]
        for setting in PINNED_GIT_CONFIG:
            prefix += ["-c", setting]
        if self.hooks_directory is not None:
            prefix += ["-c", f"core.hooksPath={self.hooks_directory}"]
        # The binding's environment never moves the runner's own git to another
        # repository, index or object store; the hooks setting is passed above.
        # Nor does it choose the global or system configuration the pins sit on.
        own = {environment_name(name) for name in GIT_CONFIG_HOME_VARIABLES}
        env = {
            key: value for key, value in self.environment().items()
            if environment_name(key) not in GIT_LOCATION_VARIABLES and environment_name(key) not in own
        }
        for name in GIT_CONFIG_HOME_VARIABLES:
            if name in os.environ:
                env[name] = os.environ[name]
        result = run_process([*prefix, *args], cwd=cwd or self.repository, env=env, stdin=stdin)
        if check and result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result

    def rev(self, revision: str, cwd: Path | None = None) -> str:
        return self.git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}", cwd=cwd).stdout.strip()

    def tree(self, revision: str, cwd: Path | None = None) -> str:
        return self.git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{tree}}", cwd=cwd).stdout.strip()

    def valid_branch(self, name: str) -> bool:
        """Whether ``name`` is a valid branch name, asked of git once per name in a run: it depends on nothing else."""
        known = self._valid_branches.get(name)
        if known is None:
            known = self._valid_branches[name] = (
                not name.startswith("-")
                and self.git("check-ref-format", "--branch", name, check=False).returncode == 0
            )
        return known

    def fetch(self, branch: str, private: str) -> str:
        """Fetch ``branch`` into a private ref and return its commit.

        Only refs under the runner's own namespace change; the operator's
        branches and checkout are never written. ``--refmap=`` keeps that true
        of remote-tracking refs, which git otherwise moves beside an explicit
        refspec: worktrees share them, so another checkout's fetch holding one
        would stop this one.
        """
        if not self.valid_branch(branch):
            raise Stop("ref_invalid", f"not a valid branch name: {branch}")
        target = f"{PRIVATE_REF}/{private}"
        self.git("fetch", "--no-tags", "--quiet", "--refmap=", self.remote, f"+refs/heads/{branch}:{target}")
        return self.rev(target)

    def queue_ref(self, subject: str) -> str:
        """The remote ref that holds ``subject``'s synced head: the lane's branch stays where the lane pushed it."""
        ref = f"{PRIVATE_REF}/{subject}"
        if subject.startswith("-") or self.git("check-ref-format", ref, check=False).returncode != 0:
            raise Stop("ref_invalid", f"{subject} makes no valid queue ref")
        return ref

    def remote_ref(self, ref: str) -> str | None:
        """The commit ``ref`` names on the remote, or None when it has none."""
        listed = self.git("ls-remote", self.remote, ref).stdout.splitlines()
        return next((line.split()[0] for line in listed if line.split()[1:] == [ref]), None)

    def fetch_queued(self, subject: str) -> str | None:
        """Fetch ``subject``'s queue ref into a private ref and return its commit, or None when the remote has none."""
        target = f"{PRIVATE_REF}/queued"
        fetched = self.git("fetch", "--no-tags", "--quiet", "--refmap=", self.remote,
                           f"+{self.queue_ref(subject)}:{target}", check=False)
        return self.rev(target) if fetched.returncode == 0 else None

    # -- checkouts ---------------------------------------------------------

    def start(self) -> None:
        """Prune what an earlier, killed run left behind under workRoot."""
        checkouts = self.work_root / "checkouts"
        if checkouts.exists() or is_link(checkouts):
            # Checked again just before the delete: another process may have added a checkout or a link since the
            # run's guard.
            self.recheck_work_root()
            shutil.rmtree(checkouts)
        self.git("worktree", "prune")
        checkouts.mkdir(parents=True, exist_ok=True)
        # workRoot/runs is run-checks' own, and a run there may be live: it is never cleared here.
        self.seam("after_start", "")

    def checkout(self, commit: str, label: str, prepare: bool = True, context: Context | None = None) -> Path:
        self._counter += 1
        path = self.work_root / "checkouts" / f"{self._counter:02d}-{label}"
        self.git("worktree", "add", "--detach", "--quiet", str(path), commit)
        self.checkouts.append(path)
        self.commits[path] = commit
        private = Path(self.git("rev-parse", "--absolute-git-dir", cwd=path).stdout.strip())
        (private / CHECKOUT_MARKER).write_bytes(b"")
        if prepare:
            context = (context or Context()).with_values(treeSha=self.tree("HEAD", cwd=path))
            for argv in self.binding["prepare"]:
                completed = self.run_declared(argv, path, context, self.binding["checkTimeoutSeconds"])
                if completed.returncode != 0:
                    said, kept = self.refusal("prepare", completed)
                    what = said if completed.timed_out else f"failed: {said}"
                    raise Stop("prepare_failed", f"prepare {argv[0]} {what} in the fresh {label} checkout of {commit}; {kept}")
        return path

    def scope_file(self, directory: Path, changes: list[dict], commit: str) -> str:
        """Write a diff-scoped check's scope at ``directory``/paths and return its path: the paths ``changes`` name,
        old and new, that ``commit``'s tree has, sorted and each ended by NUL, as `git diff -z --name-only` prints
        them. It is a file, outside any checkout, because a scope can outgrow an argv."""
        named = {path for change in changes for path in (change["path"], change.get("oldPath")) if path}
        listed = set(self.git("ls-tree", "-r", "-z", "--name-only", commit).stdout.split("\0")) if named else set()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "paths"
        path.write_bytes(b"".join(name.encode("utf-8") + b"\0" for name in sorted(named & listed)))
        return str(path)

    def scope_context(self, context: Context, changes: list[dict], commit: str, label: str) -> Context:
        """``context`` with {scopeFile} naming the scope of ``changes`` at ``commit``, in a folder this run removes with
        its checkouts."""
        self._counter += 1
        directory = self.work_root / "checkouts" / f"{self._counter:02d}-{label}-scope"
        self.checkouts.append(directory)
        return context.with_values(scopeFile=self.scope_file(directory, changes, commit))

    def remove_checkouts(self) -> None:
        for path in self.checkouts:
            self.git("worktree", "remove", "--force", str(path), check=False)
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
        self.checkouts = []
        self.git("worktree", "prune", check=False)

    def run_argv(self, argv: list[str], cwd: Path, context: Context, timeout: float, extra_env: dict | None = None, stdin: str | None = None) -> Completed:
        resolved = context.argv(argv)
        env = {key: context.element(value) for key, value in (extra_env or {}).items()}
        return run_process(resolved, cwd=cwd, env=self.environment(env), timeout=timeout, stdin=stdin,
                           track=self._track, untrack=self._untrack)

    def run_declared(self, argv: list[str], cwd: Path, context: Context, timeout: float,
                     profile: dict[str, str] | None = None, ids: list[str] | None = None) -> Completed:
        """Run a check's or a prepare step's argv in its declared environment. A run that fails says, first in its
        output, which inherited names it was not given, so a check that needs one can have it listed; the tail a stop
        quotes stays the run's own. With ``ids``, the argv is a named-tests template whose ``{ids}`` element becomes
        the ids, each an element of its own, after the placeholders are filled, so no id is ever read as one."""
        resolved = context.argv(argv)
        if ids is not None:
            at = argv.index(NAMED_IDS)
            resolved[at:at + 1] = ids
        env, _, dropped = self.check_environment(profile, context)
        completed = run_process(resolved, cwd=cwd, env=env, timeout=timeout, track=self._track, untrack=self._untrack,
                                measure=True)
        if completed.returncode != 0 and dropped:
            completed.stdout = (f"merge-queue: this run's environment left out {', '.join(dropped)}; a check that "
                                f"needs one gets it once the binding lists it in inherit\n{completed.stdout}")
        return completed

    def _track(self, process: subprocess.Popen) -> None:
        with self._live_lock:
            self._live.add(process)
            stopping = self._stopping
        if stopping:
            # Started as the run was ended: it goes at once.
            kill_group(process)

    def _untrack(self, process: subprocess.Popen) -> None:
        with self._live_lock:
            self._live.discard(process)

    def stop_live(self) -> None:
        """Stop every process group this runner started and is still waiting on, by the pid it started."""
        with self._live_lock:
            self._stopping = True
            live = list(self._live)
        for process in live:
            kill_group(process)

    def ending(self, subject: str) -> dict | None:
        """The check.superseded that ended the run checking ``subject`` at its checked head, once journaled."""
        head = self.checked.get(subject)
        if head is None:
            return None
        if subject in self.ended:
            return self.ended[subject]
        entry = next((entry for entry in reversed(delivery_state.read_journal(self.state_directory))
                      if entry["kind"] == "check.superseded" and entry["subject"] == subject
                      and entry["data"]["head"] == head), None)
        if entry is not None:
            self.ended[subject] = entry
        return entry

    def overtaken(self, current: dict, subject: str | None) -> bool:
        """Whether the run checking ``subject`` no longer owns its row: the row moved off the checked head, or a
        check.superseded names that head. Read in a write's build, so a versioned patch decides on what it read."""
        if subject is None or subject not in self.checked:
            return False
        item = next((entry for entry in current["queue"] if entry["subject"] == subject), None)
        return item is None or item["head"] != self.checked[subject] or self.ending(subject) is not None

    @contextlib.contextmanager
    def watching(self, subject: str, head: str) -> Iterator[None]:
        """While a lone candidate's run checks ``head``, read the journal every SUPERSEDE_POLL_SECONDS for a
        check.superseded that ends it, and on seeing one stop the run's process groups."""
        self.checked[subject] = head
        self.ended.pop(subject, None)
        self._stopping = False
        done = threading.Event()

        def poll() -> None:
            while not done.wait(SUPERSEDE_POLL_SECONDS):
                with contextlib.suppress(delivery_state.StateError, OSError):
                    if self.ending(subject) is not None:
                        self.stop_live()
                        return

        watcher = threading.Thread(target=poll, name=f"supersede-{subject}", daemon=True)
        watcher.start()
        try:
            yield
        finally:
            done.set()
            watcher.join()

    def superseded_stop(self, subject: str) -> Stop:
        entry = self.ended[subject]
        what = "its re-run on the base" if entry["data"]["phase"] == "base-rerun" else "the rest of its checks"
        return Stop("superseded", f"{subject} at {entry['data']['head']} won't merge, so entry {entry['data']['by']} "
                                  f"ended {what} (check.superseded, entry {entry['id']}); the row is the lead's from here")

    def changed_paths(self, checkout: Path) -> list[str]:
        status = self.git("status", "--porcelain=v1", "-z", "--untracked-files=all", cwd=checkout).stdout
        paths = []
        entries = status.split("\0")
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if not entry:
                continue
            code, path = entry[:2], entry[3:]
            paths.append(path)
            if "R" in code or "C" in code:
                paths.append(entries[index])
                index += 1
        return sorted(set(paths))

    # -- state -------------------------------------------------------------

    def state(self) -> dict:
        return delivery_state.read_state(self.state_directory)

    def item(self, subject: str) -> dict:
        for element in self.state()["queue"]:
            if element["subject"] == subject:
                return element
        raise Stop("candidate_unknown", f"{subject} is not in the queue")

    def write(
        self,
        *,
        changes: dict | None = None,
        selector: str | None = None,
        assignments: dict | None = None,
        build: Callable[[dict], tuple[dict, dict] | None] | None = None,
    ) -> bool:
        """Write runner-owned fields, retrying when the lead wrote first; returns whether it wrote.

        ``build`` derives the changes and assignments from the state read for
        each attempt, for a patch that must carry the rest of a list as it is now.
        A build that returns None writes nothing.
        """
        for _ in range(STATE_PATCH_ATTEMPTS):
            current = self.state()
            version = current["version"]
            if build is not None:
                built = build(current)
                if built is None:
                    return False
                changes, assignments = built
            try:
                delivery_state.patch(
                    self.state_directory,
                    writer="runner",
                    version=version,
                    changes=changes,
                    selector=selector,
                    assignments=assignments,
                )
                break
            except delivery_state.StateError as error:
                if error.code != "version_stale":
                    raise
        else:
            raise delivery_state.StateError("version_stale", "the state kept changing under the runner")
        self.render()
        return True

    def write_progress(self, subjects: list[str], states: list[dict]) -> None:
        """Show the checks' live states in the checking panel and the queue rows, in one write.

        Written before a check starts and after it ends, so both views name the
        check that is running and never disagree. Every member of a batch shows
        the batch's checks. A step carries its times and its expected duration;
        a queue row's check carries its failing tests, what its report found,
        its log, the environment and host facts of its run, whether it was sealed
        and under which definition, the limit it runs
        under and, near it, its slowest passed run. A reused check carries the head
        of the lane's run it was reused from, and an excused one the repair of the known failure it matched, or the
        references of the known flakes it failed only on.
        """
        steps = [
            {"label": record["id"], "state": record["state"],
             **{key: record[key] for key in ("title", "startedAt", "finishedAt", "expectedSeconds", "reusedFrom", "known",
                                             "flake") if key in record}}
            for record in states
        ]
        rows = [
            {"id": record["id"], "state": record["state"], **({"title": record["title"]} if "title" in record else {}),
             **({"failures": [failure["id"] for failure in record["failures"]]} if record.get("failures") else {}),
             **({"found": record["found"]} if "found" in record else {}),
             **({"log": record["log"]} if "log" in record else {}),
             **({"reusedFrom": record["reusedFrom"]} if "reusedFrom" in record else {}),
             **({"known": record["known"]} if "known" in record else {}),
             **({"flake": record["flake"]} if "flake" in record else {}),
             **{key: record[key] for key in ("node", "nodeBelowMinimum", "environment", "host", "limitSeconds",
                                             "slowestSeconds", "sealed", "definition") if key in record}}
            for record in states
        ]

        def build(current: dict) -> tuple[dict, dict] | None:
            if any(self.overtaken(current, subject) for subject in subjects):
                return None
            queue = [dict(item) for item in current["queue"]]
            for item in queue:
                if item["subject"] in subjects:
                    item["checks"] = [dict(row) for row in rows]
            return {"queue": queue}, {"/meta/checking/now/steps": steps}

        self.write(build=build)

    def history(self) -> dict:
        found = self.state()["meta"].get("checkHistory")
        return copy.deepcopy(found) if found else {"checks": {}, "runs": []}

    def record_history(self, passed: dict[str, int], flaked: dict[str, int], run_seconds: int | None) -> None:
        """Keep each check's last five passing durations, its flake count, and the last five whole runs."""

        def build(current: dict) -> tuple[dict, dict]:
            history = copy.deepcopy(current["meta"].get("checkHistory") or {"checks": {}, "runs": []})
            for name in set(passed) | set(flaked):
                record = history["checks"].setdefault(name, {"seconds": [], "flakes": 0})
                if name in passed:
                    record["seconds"] = [*record["seconds"], passed[name]][-HISTORY_LENGTH:]
                record["flakes"] += flaked.get(name, 0)
            if run_seconds is not None:
                history["runs"] = [*history["runs"], run_seconds][-HISTORY_LENGTH:]
            return {}, {"/meta/checkHistory": history}

        self.write(build=build)

    def save_log(self, check_id: str, completed: Completed) -> str:
        """Write a check's whole output under the state directory; returns its path relative to it."""
        self._logs += 1
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"{stamp}-{self._logs:03d}-{uuid.uuid4().hex[:8]}-{re.sub(r'[^A-Za-z0-9._-]', '_', check_id)}.log"
        directory = self.state_directory / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes((completed.stdout + completed.stderr).encode("utf-8", "replace"))
        return f"logs/{name}"

    def refusal(self, step_id: str, completed: Completed, limit: int = TAIL_LIMIT) -> tuple[str, str]:
        """Why a step refused, as its stop says it, and where its whole output is kept.

        The output goes to a log under the state directory, secrets and all. The stop gets only a bounded tail of
        the step's stderr, scrubbed as ``scrubbed_tail`` does, or says the step timed out or printed nothing."""
        log = self.save_log(step_id, completed)
        if completed.timed_out:
            said = "timed out"
        else:
            said = scrubbed_tail(completed.stderr, self.environment(), limit) or "printed nothing"
        return said, f"its whole output is in {log} under the state directory"

    def failures(self, completed: Completed) -> list[dict]:
        """The failing tests or steps the binding's failure pattern finds in a check's output, each once.

        A check whose declared report was read takes its failures from the report instead (see ``reported``)."""
        settings = self.binding.get("checkOutput")
        if not settings:
            return []
        pattern = re.compile(settings["failurePattern"])
        found: dict[str, str] = {}
        for stream in (completed.stdout, completed.stderr):
            for line in stream.splitlines():
                match = pattern.search(line)
                # A match whose id is missing or empty names nothing.
                if match is None or not match["id"]:
                    continue
                found.setdefault(match["id"], (match.groupdict().get("message") or "").strip())
        return [{"id": name, "message": message} for name, message in found.items()]

    @staticmethod
    def reported(found: dict | None, pattern: list[dict]) -> list[dict]:
        """One source of ids for one run: a read report's failures, else the failure pattern's."""
        if found is None or "unread" in found:
            return pattern
        return [{"id": failure["id"], "message": failure.get("message", "")} for failure in found["failures"]]

    def named_failures(self, check: dict, checkout: Path, completed: Completed) -> dict:
        """What a failed run-checks record says of its failing tests, read as the queue reads them: its declared
        report's ``found`` (read, then cleared), the ``failures`` ``reported`` gives as ids, at most STOP_FAILURES,
        with ``more`` counting the rest, or, when it names none and declares no report, ``hint: "no-report"``."""
        found = None
        if check.get("report"):
            found = check_failures.read(checkout, check["cwd"], check["report"])
            check_failures.clear(checkout, check["cwd"], check["report"])
        ids = [failure["id"] for failure in self.reported(found, self.failures(completed))]
        # A read report counts the failures past its own list.
        beyond = found.get("more", 0) if found is not None and "unread" not in found else 0
        said: dict = {"found": found} if found is not None else {}
        if ids:
            said["failures"] = ids[:STOP_FAILURES]
            rest = max(0, len(ids) - STOP_FAILURES) + beyond
            if rest > 0:
                said["more"] = rest
        elif found is None:
            said["hint"] = "no-report"
        return said

    @staticmethod
    def narrowed_ids(check: dict, entry: dict) -> list[str] | None:
        """The failing test ids a declared flake's retry on the candidate runs alone, or None to run it whole.

        Only a check that declares namedTests and a report narrows, and only from a failed run whose report was read
        and lists every failure: none beyond those listed, and a failed total, when given, that equals them.
        """
        found = entry.get("found")
        if (not check.get("namedTests") or not check.get("report") or entry.get("state") != "failed"
                or found is None or "unread" in found or not found["failures"] or found.get("more")):
            return None
        if found.get("totals", {}).get("failed", len(found["failures"])) != len(found["failures"]):
            return None
        return list(dict.fromkeys(failure["id"] for failure in found["failures"]))

    @staticmethod
    def shown(found: dict | None, ids: list[str]) -> bool:
        """Whether a narrowed run's own report shows every id ran and passed: read, no failure, and as many ran."""
        return (found is not None and "unread" not in found and not found["failures"] and not found.get("more")
                and found.get("totals", {}).get("ran", 0) >= len(ids))

    def flake_refs(self, check_id: str, failures: list[dict], base_head: str | None) -> list[str] | None:
        """The references of the declared flakes that cover every failure of this check, or None.

        A declaration without test patterns covers the whole check; one with
        patterns covers only failures it can name, so output the failure
        pattern cannot read is never retried on its strength.
        """
        declared = [flake for flake in self.binding.get("flakes", []) if flake["check"] == check_id]
        if not declared and base_head:
            declared = [flake for flake in self.state().get("liveFlakes", [])
                        if flake["baseHead"] == base_head and flake["check"] == check_id]
        whole = [flake["ref"] for flake in declared if "tests" not in flake]
        if whole:
            return whole
        if not failures:
            return None
        refs: list[str] = []
        for failure in failures:
            covering = [flake for flake in declared if any(re.fullmatch(pattern, failure["id"]) for pattern in flake["tests"])]
            if not covering:
                return None
            refs += [flake["ref"] for flake in covering if flake["ref"] not in refs]
        return refs

    def flaky_refs(self, check_id: str, failures: list[dict], found: dict | None, tree: Path, base_head: str | None,
                   changed: list[str]) -> list[str] | None:
        """The references of the known flakes every failure of this failed run is, or None (check_failures.known_flakes).

        The declarations are the binding's and the record's at the base head; a test's module is read in ``tree``, the
        checkout the run checked, and ``changed`` is what the candidate changes against the base head, nothing on the
        base. A declaration without tests excuses nothing.
        """
        declared = [*self.binding.get("flakes", []), *(flake for flake in self.state().get("liveFlakes", [])
                                                         if base_head and flake["baseHead"] == base_head)]
        if not any(flake.get("tests") for flake in declared):
            return None
        selection = self.binding.get("selection") or {}
        verdict = check_failures.known_flakes(
            [{"check": check_id, "failures": failures, "found": found, "timedOut": False}], declared, changed,
            [check["id"] for check in selection.get("catalogue") or []], selection.get("readers") or [],
            lambda path: (tree / path).is_file(), matches_any)
        return list(dict.fromkeys(flake["ref"] for flake in verdict["flakes"])) if verdict["proceed"] else None

    def changed_paths_since(self, base_head: str | None, head: str | None) -> list[str]:
        """Every path the head changes against the base head, a renamed one under both its names."""
        if not base_head or not head or base_head == head:
            return []
        return list(dict.fromkeys(path for change in self.changes(base_head, head)
                                  for path in (change.get("oldPath"), change["path"]) if path))

    def known_cover(self, check_id: str, state: str, failures: list[dict], found: dict | None,
                    base_head: str | None) -> dict | None:
        """The known failure declared at the base head that covers every failure of this run of the check, or None.

        Only a failed run whose failures are named is covered, and only from a complete list: a read report listing
        every failure, none in ``more`` and a failed total, when given, equal to those listed; with no report read,
        the failure pattern's ids, of which a run that names none has none. A timed-out run, a report that is unread
        or lists no failure, and a failure no declared pattern matches are never excused.
        """
        if state != "failed" or not base_head or not failures:
            return None
        if check_failures.complete_ids(failures, found, False) is None:
            return None
        declared = next((entry for entry in self.state().get("knownFailures", [])
                         if entry["baseHead"] == base_head and entry["check"] == check_id), None)
        if declared is None or not all(any(re.fullmatch(pattern, failure["id"]) for pattern in declared["tests"])
                                       for failure in failures):
            return None
        return declared

    @staticmethod
    def known_after_landing(current: dict, base_head: str, merged: str, landed: dict[str, dict]) -> dict:
        """The record's known failures once the queue lands a candidate on ``base_head`` as ``merged``.

        Each one declared at ``base_head`` moves to the merged head unless the landed row ran its check and passed it,
        which is the repair arriving; one declared at a head the base has left lapses. One the lead already declared
        at the merged head, having read the remote base before this write, stands, and no moved one replaces it.
        Nothing changes when none is declared."""
        known = current.get("knownFailures")
        if not known:
            return {}
        standing = [entry for entry in known if entry["baseHead"] == merged]
        taken = {entry["check"] for entry in standing}
        return {"knownFailures": standing + [
            {**entry, "baseHead": merged} for entry in known if entry["baseHead"] == base_head
            and entry["check"] not in taken and landed.get(entry["check"], {}).get("state") not in ("passed", "reused")]}

    def finish_checking(self, subject: str) -> None:
        """Clear the checking panel; a check left running, by a stop mid-check, reads pending again.

        One write, so the panel and the queue row still agree after a stop.
        """

        def build(current: dict) -> tuple[dict, dict]:
            if self.overtaken(current, subject):
                # The row is the lead's now: only the panel this run showed is cleared.
                return {}, {"/meta/checking/now": None}
            queue = [dict(item) for item in current["queue"]]
            for item in queue:
                if item["subject"] == subject:
                    item["checks"] = [
                        {**check, "state": "pending"} if check["state"] == "running" else check
                        for check in item["checks"]
                    ]
            return {"queue": queue}, {"/meta/checking/now": None}

        self.write(build=build)

    def recover_interrupted(self) -> None:
        """Clear the live state a run killed outright left behind, and journal it.

        Called first, while holding the queue lock. The lock is released by the
        operating system when its holder dies, so anything still reading running
        or mid-step, or that the checking panel names, now belongs to a run that
        no longer exists. Each such item stops, its running checks read pending
        again, and the panel clears.

        The journal entries come first: a second kill between them and the
        write repeats an entry at the next run, but never loses one.
        """
        current = self.state()
        named = (current["meta"]["checking"]["now"] or {}).get("subject")
        interrupted = {
            item["subject"]: item["stage"] for item in current["queue"]
            if item["subject"] == named
            or item["stage"] in ("syncing", "checking", "merging")
            or any(check["state"] == "running" for check in item["checks"])
        }
        if not interrupted and current["meta"]["checking"]["now"] is None:
            return
        for subject, stage in interrupted.items():
            summary = f"interrupted: a run ended while {subject} was {stage}; its running checks read pending again"
            if stage == "merging":
                summary += "; check the forge, since the merge may have landed"
            self.journal("candidate.stopped", subject,
                         data={"reason": "interrupted", "detail": summary, "stage": stage})

        def build(current: dict) -> tuple[dict, dict]:
            queue = [dict(item) for item in current["queue"]]
            for item in queue:
                if item["subject"] in interrupted:
                    item["checks"] = [
                        {**check, "state": "pending"} if check["state"] == "running" else check
                        for check in item["checks"]
                    ]
                    if item["stage"] != "merged":
                        item["stage"] = "stopped"
            after = {**current, "queue": queue}
            for item in queue:
                if item["subject"] in interrupted and item["stage"] != "merged":
                    after["lanes"] = delivery_state.lane_rows_after(self.state_directory, after, item["subject"], stopped="interrupted")
            return {"queue": queue, "lanes": after["lanes"]}, {"/meta/checking/now": None}

        self.write(build=build)

    def finish_item(self, subject: str, stage: str, stopped: str | None = None,
                    before: Callable[[], None] | None = None, also: Callable[[dict], dict] | None = None,
                    fields: dict | None = None) -> bool:
        """Merge or stop an item and say so on its lane's row, in one write, so the row and the line agree.

        Writes nothing, and returns False, when the run checking it no longer owns the row (see overtaken).
        ``also`` adds assignments to the same write, and ``fields`` sets fields on the row in it. ``before`` runs once, after the first read and before the
        first write, for concurrency tests.
        """
        finish = _finish_build(self.state_directory, subject, stage, stopped)

        def build(current: dict) -> tuple[dict, dict] | None:
            nonlocal before
            if before is not None:
                seam, before = before, None
                seam()
            if self.overtaken(current, subject):
                return None
            changes, assignments = finish(current)
            if fields:
                changes["queue"] = [{**item, **fields} if item["subject"] == subject else item
                                    for item in changes["queue"]]
            return changes, {**assignments, **(also(current) if also else {})}

        return self.write(build=build)

    def set_item(self, subject: str, drop: Iterable[str] = (), **fields: object) -> None:
        """Set fields on a queue row, and remove those ``drop`` names."""
        drop = tuple(drop)
        if subject not in self.checked and not drop:
            self.write(selector=f"queue[subject={subject}]",
                       assignments={f"/{key}": value for key, value in fields.items()})
            return

        def build(current: dict) -> tuple[dict, dict] | None:
            if subject in self.checked and self.overtaken(current, subject):
                return None
            queue = [{**{key: value for key, value in item.items() if key not in drop}, **fields}
                     if item["subject"] == subject else item for item in current["queue"]]
            return {"queue": queue}, {}

        self.write(build=build)

    def journal(self, kind: str, subject: str | None = None, *, data: dict,
                because: Iterable[int | None] = (), answers: Iterable[int | None] = ()) -> int:
        """Append one entry with its facts and the earlier entries it names, and return its id for a later one to name."""
        lane = None
        if subject is not None:
            with contextlib.suppress(Stop):
                lane = self.item(subject).get("lane")
        entry = delivery_state.append_journal(
            self.state_directory, kind=kind, data=data, lane=lane, subject=subject, writer="runner",
            because=[number for number in because if number is not None] or None,
            answers=[number for number in answers if number is not None] or None)
        self.render()
        return entry["id"]

    def standing_breaks(self, head: str) -> list[int]:
        """The base_broken breaks journaled at ``head`` since the base was last repaired, oldest first."""
        return [entry["id"] for entry in breaks_since_repair(delivery_state.read_journal(self.state_directory))
                if entry["data"].get("reason") == "base_broken" and entry["data"].get("head") == head]

    def cause(self, stop: Stop, subject: str | None) -> list[int]:
        """What a stop names as its cause: the failed checks when one failed, the break when the base broke, else nothing."""
        if stop.reason == "check_failed" and subject is not None:
            return list(self.failed.get(subject, {}).values())
        if stop.reason == "base_broken" and self.last_break is not None:
            return [self.last_break]
        return []

    def checking(self, subject: str | None, title: str = "", steps: list[dict] | None = None,
                 base: dict | None = None) -> None:
        value = None if subject is None else {
            "subject": subject, "title": title, "startedAt": now(), "steps": steps or [],
            **({"base": base} if base else {}),
        }
        self.write(assignments={"/meta/checking/now": value})

    def render(self) -> None:
        """Run the renderer wrapper after a state write.

        A failing wrapper, renderer or publisher is recorded in the result's
        notes and never fails the runner.

        When the binding declares no renderer and no publisher, the wrapper
        would write nothing: no view and nothing of the record,
        the journal or the change log, which only the state tool writes. All it
        would do is read the record and serialize it, so that is done here
        instead, without starting a process, and a failure is noted just as
        the wrapper's would be. A configuration this cannot read as declaring
        nothing, one the wrapper would refuse included, goes to the wrapper as
        before.
        """
        if not self.binding or not RENDER_WRAPPER.exists():
            return
        try:
            renderers, publishers = render_state.parse_config(self.binding["state"])
        except Exception:
            renderers = publishers = None  # The wrapper decides, as it always has.
        if renderers == [] and publishers == []:
            try:
                delivery_state.dumps(delivery_state.show(self.state_directory)).encode("utf-8")
            except delivery_state.StateError:
                self.note_render("exited 2")
            except Exception:  # The wrapper would have ended on it, exiting 1.
                self.note_render("exited 1")
            return
        completed = run_process(
            [*self.renderer, str(RENDER_WRAPPER), "--dir", str(self.state_directory),
             "--state-config", json.dumps(self.binding["state"])],
            cwd=self.repository, env=self.environment(), timeout=RENDER_TIMEOUT_SECONDS,
        )
        if completed.returncode != 0:
            self.note_render("timed out" if completed.timed_out else f"exited {completed.returncode}")

    def note_render(self, what: str) -> None:
        note = f"rendering the state {what}"
        if note not in self.notes:
            self.notes.append(note)

    def seam(self, name: str, subject: str) -> None:
        if name in self.seams:
            self.seams[name](self, subject)

    # -- binding -----------------------------------------------------------

    def read_binding(self, base_head: str) -> dict:
        """The binding as the base commit holds it, validated: read once per commit in a run, with its refusal, since a
        commit can't change. Each caller gets its own copy."""
        kept = self._bindings.get(base_head)
        if kept is None:
            try:
                kept = self._read_binding(base_head)
            except Stop as stop:
                kept = stop
            self._bindings[base_head] = kept
        if isinstance(kept, Stop):
            raise Stop(kept.reason, kept.detail, kept.paths)
        return copy.deepcopy(kept)

    def _read_binding(self, base_head: str) -> dict:
        shown = self.git("show", f"{base_head}:{BINDING_PATH}", check=False)
        if shown.returncode != 0:
            raise Stop("binding_invalid", f"the base has no {BINDING_PATH}")
        try:
            binding = json.loads(shown.stdout)
        except json.JSONDecodeError as error:
            raise Stop("binding_invalid", f"{BINDING_PATH} is not JSON: {error}") from None
        errors = binding_errors(binding)
        if errors:
            raise Stop("binding_invalid", "; ".join(errors))
        if binding["base"]["remote"] != self.remote:
            raise Stop("binding_invalid", f"the binding names the remote {binding['base']['remote']}, not {self.remote}, "
                                          "which it was read from")
        if not serves(binding, self.base):
            raise Stop("binding_invalid", f"the binding doesn't serve the base {self.base}: it serves "
                                          f"{served_bases(binding)}; add {self.base} to the binding's bases on "
                                          f"{self.base}, or deliver to a base it serves (see {BASE_MISMATCH_GUIDE})")
        return binding

    def run_records(self, head: str, ids: list[str], tests: list[str] | None = None) -> list[dict]:
        """Run checks at ``head`` the way the queue runs them, and return a record of each run: run-checks.

        With ``tests``, the one check named runs only those tests through its namedTests template, after its
        prerequisites run whole; it passes only when its report shows each ran and passed, and its record says
        ``only``. A check that doesn't declare both namedTests and a report, or more than one check, is refused.

        The binding is read from the head's own tree, the one each definition is digested from, and the checks are
        its catalogue's and its own. A check's prerequisites run first, and one whose prerequisite didn't pass is
        recorded as skipped. Nothing is fetched, and no delivery state is read or written. The run works in a folder
        of its own, workRoot/runs/<pid>-<n>, holding its checkout and hooks folder: it never clears
        workRoot/checkouts, so it can run beside a queue serving from the same repository, and it removes only what
        it made. A failed run's output is kept under workRoot/runs/logs, and its record names that file.
        """
        top = self.git("rev-parse", "--show-toplevel", check=False)
        if top.returncode != 0 or folded(Path(top.stdout.strip()).resolve()) != folded(self.repository):
            raise Stop("binding_invalid", f"--repo must be the top level of a checkout, not {self.repository}")
        found = self.git("rev-parse", "--verify", "--quiet", f"{head}^{{commit}}", check=False)
        if found.returncode != 0:
            raise Stop("ref_invalid", f"{head} is not a commit here")
        commit = found.stdout.strip()
        if tests is not None and len(ids) != 1:
            raise Stop("tests_refused", f"--tests runs one check's named tests, not {len(ids)} checks' ({', '.join(ids)})")
        if tests is not None and not tests:
            raise Stop("tests_refused", "--tests names no test")
        binding = self.read_binding(commit)
        self.binding = binding
        root = Path(binding["workRoot"])
        self.work_root = (root if root.is_absolute() else self.repository / root).resolve()
        self.guard_work_root()
        catalogue = (binding.get("selection") or {}).get("catalogue") or []
        pool = {check["id"]: check for check in [*catalogue, *binding["alwaysRun"], *binding["fallback"]]}
        unknown = [name for name in ids if name not in pool]
        if unknown or not ids:
            raise Stop("check_unknown", f"the binding at {commit} has no check {', '.join(unknown)}" if unknown
                       else "name at least one check")
        # binding_errors refuses a namedTests template without a report beside it, so the template is the test.
        if tests is not None and not pool[ids[0]].get("namedTests"):
            raise Stop("tests_refused", f"{ids[0]} declares no namedTests and report at {commit}, so no run can name "
                                        "its tests and show they ran")
        chosen: list[dict] = []

        def add(name: str, seen: tuple[str, ...]) -> None:
            if name not in pool:
                raise Stop("check_unknown", f"{seen[-1]} needs {name}, which the binding at {commit} has no check of")
            if name in seen or any(check["id"] == name for check in chosen):
                return
            for prerequisite in pool[name]["prerequisites"]:
                add(prerequisite, (*seen, name))
            chosen.append(pool[name])

        for name in ids:
            add(name, ())
        ordered = order_checks(chosen) or chosen
        given = {"treeSha", "workRoot", "scopeFile"}
        for check in ordered:
            profile = self.profile_environment(check)
            varying = sorted({element for element in [*check["argv"], *profile.values(),
                                                      *(item for argv in binding["prepare"] for item in argv)]
                              if PLACEHOLDER.match(element) and PLACEHOLDER.match(element)[1] not in given})
            if varying:
                raise Stop("binding_invalid", f"{check['id']} uses {', '.join(varying)}, which a run at a commit "
                                              "has no value for; run-checks gives only {treeSha}, {workRoot} and "
                                              "{scopeFile}")
        if self.progress_file is not None:
            self.progress = RunProgress.join(*self.progress_file, total=len(ordered))
        self.tell(preparing=True)
        runs = self.work_root / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        self.state_directory = runs
        while True:
            self._counter += 1
            directory = runs / f"{os.getpid()}-{self._counter}"
            try:
                directory.mkdir()
                break
            except FileExistsError:
                continue
        checkout = directory / "checkout"
        try:
            self.hooks_bypassed = binding["hooks"] == "bypass"
            self.hooks_directory = directory / "hooks" if self.hooks_bypassed else None
            if self.hooks_directory is not None:
                self.hooks_directory.mkdir()
            self.git("worktree", "add", "--detach", "--quiet", str(checkout), commit)
            private = Path(self.git("rev-parse", "--absolute-git-dir", cwd=checkout).stdout.strip())
            (private / CHECKOUT_MARKER).write_bytes(b"")
            tree = self.tree(commit)
            # A diff-scoped check runs over what the head changes since it forked from the base, as a lane sees it.
            fork = self.git("merge-base", f"refs/remotes/{self.remote}/{self.base}", commit, check=False).stdout.strip()
            context = Context({"workRoot": str(self.work_root), "treeSha": tree,
                               "scopeFile": self.scope_file(directory / "scope", self.changes(fork, commit) if fork else [],
                                                            commit)})
            problems = selection_errors(ordered, binding, check_cwd=checkout) + self.profile_errors(ordered)
            if problems:
                raise Stop("selection_invalid", "; ".join(problems)[:800])
            self.commits[checkout], self.sealed_since = commit, fork or None
            self.ready_sealed(ordered, checkout)
            for argv in binding["prepare"]:
                completed = self.run_declared(argv, checkout, context, binding["checkTimeoutSeconds"])
                if completed.returncode != 0:
                    said, kept = self.refusal("prepare", completed)
                    what = said if completed.timed_out else f"failed: {said}"
                    raise Stop("prepare_failed", f"prepare {argv[0]} {what} in the fresh checkout of {commit}; "
                                                 f"{kept.replace('the state directory', str(runs))}")
            self.tell(advanced=True, preparing=False)
            outcomes: dict[str, str] = {}
            records = []

            def keep(record: dict) -> None:
                records.append(record)
                if self.progress is not None:
                    self.progress.ended(record)

            for check in ordered:
                record = {"check": check["id"], "definition": check_definition(check, binding), "head": commit,
                          "tree": tree, "where": "runner"}
                only = tests if tests is not None and check["id"] == ids[0] else None
                if only is not None:
                    record["only"] = only
                if any(outcomes[name] != "passed" for name in check["prerequisites"]):
                    outcomes[check["id"]] = "skipped"
                    keep({**record, "result": "skipped", "at": now()})
                    continue
                limit = self.limit_of(check, context)
                slowest = self.near_limit(check, limit)
                if slowest is not None:
                    # Said before the run, so a run stopped at its limit is no surprise.
                    paths = (f"; its scope holds {scope_paths(context)} paths"
                             if scoped(check) and check.get("timeoutPerPath") else "")
                    print(f"{check['id']}: its slowest passed run took {slowest:g}s, {round(100 * slowest / limit)}% of "
                          f"its {limit}s limit{paths}; past the limit it is stopped and recorded as timed out",
                          file=sys.stderr, flush=True)
                if check.get("report"):
                    # No run reads a report another run left, a committed one included.
                    check_failures.clear(checkout, check["cwd"], check["report"])
                completed = self.run_claimed(check, checkout, context, only)
                assert completed is not None
                passed = completed.returncode == 0 and not completed.timed_out
                if only is not None:
                    # A run of some tests passes only when its own report shows each of them ran and passed.
                    shown = self.shown(check_failures.read(checkout, check["cwd"], check["report"]), only)
                    if passed and shown:
                        check_failures.clear(checkout, check["cwd"], check["report"])
                    passed = passed and shown
                outcomes[check["id"]] = "passed" if passed else "failed"
                record.update(result=outcomes[check["id"]], seconds=round(completed.seconds, 3), at=now(),
                              environment=self.check_environment(self.profile_environment(check), context)[1],
                              host=self.host_facts(check, checkout, context))
                if self.seals(check):
                    record["sealed"] = True
                if not passed:
                    if (checkout, check["id"]) in self.sealed_said:
                        print(self.sealed_said[checkout, check["id"]], file=sys.stderr, flush=True)
                    if completed.timed_out:
                        # Still a failed run, so the evidence reads as before; it says it was the limit that ended it.
                        record.update(timedOut=True, limitSeconds=limit)
                        completed.stderr += (f"\nmerge-queue: stopped at its {limit}s limit, after "
                                             f"{round(completed.seconds)} seconds\n")
                    record.update(self.named_failures(check, checkout, completed))
                    record["log"] = str(runs / self.save_log(check["id"], completed))
                keep(record)
            return records
        finally:
            # However it ended, this run-checks prepares, runs and waits for nothing more.
            self.tell(preparing=False, check=None, waiting=None)
            self.git("worktree", "remove", "--force", str(checkout), check=False)
            shutil.rmtree(directory, ignore_errors=True)

    def reusable(self, members: list[tuple[str, dict]], checks: list[dict], tree: str, checkout: Path,
                 context: Context, exact: bool = False) -> dict[str, dict]:
        """The checks to reuse rather than run on ``tree``, each with the lane's run it is reused from.

        A check is reused when one of the candidates being checked handed off a record of a run of it that
        ``applies`` says stands for the run the queue would make here, with the facts the queue's own run would have.
        Records are read from each candidate's own hand-off, so one is never reused for another candidate. A check
        another selected check builds on runs, so its output is there. A lead's grant for a candidate's handed head
        lets a path the candidate doesn't change count as unread, and the reuse names the grant. ``exact`` keeps a
        batch's rule: a member's record counts only at the very tree it checked.
        """
        needed = {name for check in checks for name in check["prerequisites"]}
        base_head = context.values.get("baseHead")
        found: dict[str, dict] = {}
        for check in checks:
            facts: dict | None = None
            why: list[str] = []
            for subject, item in members:
                grant = self.grant(item)
                granted = grant is not None and check["id"] in grant["checks"]
                for entry in item.get("evidence", []):
                    if entry["check"] != check["id"]:
                        continue
                    if check["id"] in needed:
                        reasons = ["another check needs its output"]
                    elif exact and entry["tree"] != tree:
                        reasons = ["the tree is not the one the lane's run checked"]
                    else:
                        facts = facts or self.run_facts(check, checkout, context)
                        own = (self.own_paths(base_head, [entry["head"], item["head"]])
                               if granted and base_head and self.tree_of(entry["head"]) is not None else None)
                        reasons = self.applies(entry, check, tree, self.binding, facts, own=own)
                    if not reasons:
                        found[check["id"]] = {"subject": subject, "head": entry["head"], "tree": entry["tree"],
                                              "facts": {**{key: entry[key] for key in ("environment", "host")},
                                                        **sealed_fields(entry)},
                                              **({"decision": grant["decision"]} if granted else {})}
                        break
                    why.append(f"{subject} at {entry['head']}{' (granted)' if granted else ''}: {'; '.join(reasons)}")
                if check["id"] in found:
                    break
            note = f"{check['id']} was run, not reused: " + "; ".join(why)
            if check["id"] not in found and why and note not in self.notes:
                self.notes.append(note)
        return found

    def grant(self, item: dict) -> dict | None:
        """The lead's reuse grant for a candidate, while its selection is for the candidate's handed head."""
        selection = item.get("leadSelection")
        if not selection or selection.get("head") != item.get("head"):
            return None
        return selection.get("reuse")

    def own_paths(self, base_head: str, heads: list[str]) -> set[str]:
        """What a candidate changes against the base at each of ``heads``, joined: the paths it touched."""
        paths: set[str] = set()
        for head in heads:
            fork = self.git("merge-base", base_head, head, check=False).stdout.strip()
            if fork:
                paths |= {path for path in self.git("diff", "--name-only", "--no-renames", "-z", fork, head)
                          .stdout.split("\0") if path}
        return paths

    def run_facts(self, check: dict, checkout: Path, context: Context) -> dict:
        """The environment and host facts the queue's own run of ``check`` in ``checkout`` would have."""
        return {"environment": self.check_environment(self.profile_environment(check), context)[1],
                "host": self.host_facts(check, checkout, context)}

    def applies(self, record: dict, check: dict, tree: str | None, binding: dict, facts: dict | None, *,
                changed: list[str] | None = None, own: set[str] | None = None) -> list[str]:
        """Whether a recorded pass of ``check`` stands for the queue's own run at ``tree``: nothing, or every reason
        it doesn't.

        It stands when the run passed, by the runner rather than in a lane's own checkout, under the definition
        ``binding`` gives the check, with environment and host facts equal to ``facts`` (the queue's own run's),
        at a head this repository has with the record's tree, and the paths that differ between that tree and
        ``tree`` are none, all unread, or none in the check's known read set. The binding file always counts as
        read. A check whose definition the tree does not determine, or that the binding excludes, never stands.
        ``facts`` None leaves the facts to the caller; ``changed`` gives the differing paths instead of ``tree``;
        ``own`` is a grant's: a differing path outside it, other than the binding file, counts as unread.

        A sealed run stands only for a sealed one, and a whole run for a whole one. A sealed pass has a known read set,
        its list, which its definition holds: ``listed_reasons`` judges its paths, the binding file among them, and
        ``own`` excuses none.
        """
        reasons = []
        if record.get("result") != "passed":
            reasons.append(f"the lane's run {record.get('result')}")
        if record.get("where") == "checkout":
            reasons.append("it ran in the lane's own checkout, not the way the queue runs it")
        if bool(record.get("sealed")) != self.seals(check):
            reasons.append("it ran with only the files it lists, and this run holds the whole checkout"
                           if record.get("sealed") else
                           "it ran in a whole checkout, and this run holds only the files it lists")
        excluded = next((entry for entry in binding.get("reuse", {}).get("exclude", [])
                         if entry["check"] == check["id"]), None)
        if excluded is not None:
            reasons.append(f"the binding excludes it from reuse: {excluded['why']}")
        varying = undetermined(check, binding)
        if varying:
            reasons.append(f"it uses {', '.join(varying)}, which the tree does not determine")
        if record.get("definition") != check_definition(check, binding):
            reasons.append("its definition changed since the lane's run")
        if facts is not None:
            missing = [name for name in ("where", "environment", "host") if name not in record]
            if missing:
                reasons.append(f"the record is missing its {', '.join(missing)} facts")
            else:
                reasons.extend(fact_differences(record, facts))
        if self.tree_of(record["head"]) != record["tree"]:
            reasons.append("the head of the lane's run is not here, or has another tree")
        else:
            paths = changed if changed is not None else sorted(
                path for path in self.git("diff", "--name-only", "--no-renames", "-z", record["tree"], tree)
                .stdout.split("\0") if path)
            reasons.extend(listed_reasons(check.get("files") or [], paths) if record.get("sealed")
                           else path_reasons(check, paths, binding, own))
        return reasons

    def tree_of(self, head: str) -> str | None:
        """The tree of a commit this repository has, or None."""
        found = self.git("rev-parse", "--verify", "--quiet", f"{head}^{{tree}}", check=False)
        return found.stdout.strip() if found.returncode == 0 else None

    def record_key(self) -> tuple:
        """The record's state and journal files' inode, modification time and size: every write to either changes it."""
        key = []
        for name in (delivery_state.STATE_FILE, delivery_state.JOURNAL_FILE):
            try:
                status = os.stat(self.state_directory / name)
                key.append((status.st_ino, status.st_mtime_ns, status.st_size))
            except OSError:
                key.append(None)
        return tuple(key)

    def load(self) -> str:
        """Fetch the base, read the binding from it, and set up workRoot.

        A step's load right after prepared's takes that load as it is, with no git call, while the record is as it was
        then: start() between them writes only under workRoot, and a base that moved meanwhile is caught where a move
        during the step is, when the next step or the merge refuses the stale base. Any write to the record between them loads again. The full guard
        runs once a run, and again only for a binding naming another workRoot."""
        prepared, self._prepared_load = self._prepared_load, None
        if prepared is not None and prepared[1] == self.record_key():
            return prepared[0]
        # A relative workRoot resolves against --repo, so --repo must be the
        # top level git reports; from a subdirectory, "../tools" would name a
        # tracked folder the checks below never examined. Neither moves within a run.
        if not self._top_level:
            top = self.git("rev-parse", "--show-toplevel", check=False)
            if top.returncode != 0 or folded(Path(top.stdout.strip()).resolve()) != folded(self.repository):
                raise Stop("binding_invalid", f"--repo must be the top level of a checkout, not {self.repository}")
            self._top_level = True
        if not self.valid_branch(self.base):
            raise Stop("ref_invalid", f"not a valid branch name: {self.base}")
        base_head = self.fetch(self.base, "base")
        binding = self.read_binding(base_head)
        self.binding = binding
        # Taken before the record is read, so it never names a newer record than the one this load saw.
        self._loaded_key = self.record_key()
        # Only a delivery with an integration step runs every listed check whole before the default branch.
        self.sealing = (any("files" in check for check in self.catalogue().values())
                        and bool(self.state()["meta"].get("integration")))
        root = Path(binding["workRoot"])
        self.work_root = (root if root.is_absolute() else self.repository / root).resolve()
        guarded = self._guarded != self.work_root
        if guarded:
            self._guarded = None
            self.guard_work_root()
            self._guarded = self.work_root
        self.hooks_bypassed = binding["hooks"] == "bypass"
        if self.hooks_bypassed:
            self.hooks_directory = self.work_root / "empty-hooks"
            self.hooks_directory.mkdir(parents=True, exist_ok=True)
            leftovers = list(self.hooks_directory.iterdir())
            if leftovers and not guarded:
                # Checked again just before the delete, as start() does: the guard ran earlier in the run.
                self.recheck_work_root()
            for leftover in leftovers:
                if leftover.is_dir():
                    shutil.rmtree(leftover)
                else:
                    leftover.unlink()
        else:
            self.hooks_directory = None
        return base_head

    def worktrees(self) -> list[tuple[Path, bool, bool]]:
        """Every checkout git lists for this repository, the current one included: path, bare, prunable.

        The list is NUL-separated, so a path holding a newline is read whole.
        """
        listed: list[tuple[Path, bool, bool]] = []
        for block in self.git("worktree", "list", "--porcelain", "-z").stdout.split("\0\0"):
            fields = [field for field in block.split("\0") if field]
            if fields and fields[0].startswith("worktree "):
                bare = "bare" in fields
                prunable = any(field == "prunable" or field.startswith("prunable ") for field in fields)
                listed.append((Path(fields[0][len("worktree "):]).resolve(), bare, prunable))
        return listed

    def own_checkout(self, path: Path, prunable: bool) -> bool:
        """Whether ``path`` is a checkout a run of the runner added under workRoot/checkouts, or one under
        workRoot/runs, which only run-checks adds and the queue never clears, marked yet or not."""
        if within(path, self.work_root / "runs"):
            return True
        if not within(path, self.work_root / "checkouts"):
            return False
        if not path.exists():
            return prunable
        private = self.git("rev-parse", "--absolute-git-dir", cwd=path, check=False)
        return private.returncode == 0 and (Path(private.stdout.strip()) / CHECKOUT_MARKER).exists()

    def submodule_at(self, checkout: Path, relative: list[str]) -> str | None:
        """The submodule path in ``checkout`` that is ``relative`` or one of its parents, if any."""
        ancestors = ["/".join(relative[:depth]) for depth in range(1, len(relative) + 1)]
        listed = self.git("ls-files", "--stage", "-z", "--", *(f":(icase,literal){path}" for path in ancestors),
                          cwd=checkout, check=False).stdout
        wanted = {unicodedata.normalize("NFC", path).casefold() for path in ancestors}
        for entry in listed.split("\0"):
            metadata, _, path = entry.partition("\t")
            if metadata.startswith("160000 ") and unicodedata.normalize("NFC", path).casefold() in wanted:
                return path
        return None

    def guard_work_root(self) -> None:
        """Refuse a workRoot that reaches what git, or any checkout of the repository, owns.

        The runner deletes what it finds under workRoot, so it is checked
        against git's own view of the repository: the git directory, the
        common git directory a linked worktree shares, and every listed
        checkout. Paths are compared without case or Unicode normal form.
        The runner's own leftover checkouts under workRoot/checkouts, which it
        marks, and a lead-suite checkout whose run is alive, which the runner
        never clears, are the kinds of checkout workRoot may hold.
        """
        work = self.work_root
        git_directories = []
        for flag in ("--absolute-git-dir", "--git-common-dir"):
            reported = Path(self.git("rev-parse", flag).stdout.strip())
            git_directories.append((reported if reported.is_absolute() else self.repository / reported).resolve())
        checkouts = self.listed_checkouts()
        self.refuse_foreign_checkouts(checkouts)
        for directory in git_directories:
            if within(directory, work) and folded(directory) != folded(work):
                raise Stop("binding_invalid", "workRoot must not contain the git directory")
        for directory in git_directories:
            if within(work, directory):
                # Beside git's own data, never in it.
                parts = folded(work).relative_to(folded(directory)).parts
                if not parts or parts[0] in GIT_OWN_DIRECTORIES:
                    raise Stop("binding_invalid", "workRoot must not be the git directory or one of git's own folders")
        for path, bare, _ in checkouts:
            if bare or not path.exists() or not within(work, path):
                continue
            if any(within(work, directory) and within(directory, path) for directory in git_directories):
                # Inside this checkout's own git directory, which the rules above cover.
                continue
            # Inside a checkout it must hold no tracked file, sit in no
            # submodule, and be a path that checkout ignores under its own
            # rules. The path is checked as a directory, so a "name/" rule
            # matches before it exists, and the tracked-file match ignores case.
            parts = list(work.parts[len(path.parts):])
            relative = "/".join(parts) + "/"
            if self.git("ls-files", "--", f":(icase){relative}", cwd=path, check=False).stdout.strip():
                raise Stop("binding_invalid", f"workRoot must not hold tracked files of the checkout at {path}")
            submodule = self.submodule_at(path, parts)
            if submodule is not None:
                raise Stop("binding_invalid", f"workRoot must not sit in the submodule {submodule} of the checkout at {path}")
            if self.git("check-ignore", "-q", "--no-index", "--", relative, cwd=path, check=False).returncode != 0:
                raise Stop("binding_invalid", f"a workRoot inside the checkout at {path} must be ignored there")
        self.refuse_links()

    def listed_checkouts(self) -> list[tuple[Path, bool, bool]]:
        """Every checkout git lists, with this one added when git leaves it out."""
        checkouts = self.worktrees()
        if not any(folded(path) == folded(self.repository) for path, _, _ in checkouts):
            checkouts.append((self.repository, False, False))
        return checkouts

    def refuse_foreign_checkouts(self, checkouts: list[tuple[Path, bool, bool]]) -> None:
        """Refuse a checkout under workRoot that is neither the runner's own nor a live lead-suite run's."""
        work = self.work_root
        for path, _, prunable in checkouts:
            if within(path, work) and not self.own_checkout(path, prunable) and not (
                    suite_checkout(path, work) and suite_run_alive(path)):
                raise Stop("binding_invalid", f"workRoot must not contain a checkout of the repository: {path}"
                           + suite_checkout_words(path, work))

    def refuse_links(self) -> None:
        for name in ("checkouts", "empty-hooks", "runs"):
            # The runner empties these folders; through a symlink it would empty the target.
            if is_link(self.work_root / name):
                raise Stop("binding_invalid", f"workRoot/{name} must not be a symlink or junction")

    def recheck_work_root(self) -> None:
        """Just before a delete under workRoot, what another process can change after the run's guard: no checkout of
        the repository under it but the runner's own, and no link in place of a folder the runner empties. The rest
        of the guard is the binding's and git's layout, which a run doesn't change."""
        self.refuse_foreign_checkouts(self.listed_checkouts())
        self.refuse_links()

    def context(self, subject: str | None, base_head: str) -> Context:
        values = {"base": self.base, "baseHead": base_head, "workRoot": str(self.work_root)}
        if subject is not None:
            values["candidate"] = subject
        return Context(values)

    def resolve(self, subject: str, context: Context, cwd: Path) -> tuple[str, str]:
        timeout = self.binding["checkTimeoutSeconds"]
        completed = self.forge_step("candidate", self.binding["candidate"], cwd, context, timeout)
        try:
            resolved = json.loads(completed.stdout)
        except json.JSONDecodeError:
            resolved = None
        if (
            completed.returncode != 0
            or not isinstance(resolved, dict)
            or not isinstance(resolved.get("branch"), str)
            or not isinstance(resolved.get("head"), str)
            or not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", resolved["head"])
        ):
            _, kept = self.refusal("candidate", completed)
            raise Stop("candidate_unresolved", f"{subject} did not resolve to a branch and head: "
                                               f"{self.candidate_said(completed, resolved, timeout)}; {kept}")
        branch = resolved["branch"]
        if not self.valid_branch(branch):
            raise Stop("ref_invalid", f"{subject} resolved to an invalid branch name: "
                                      f"{scrubbed_tail(json.dumps(branch), self.environment(), CANDIDATE_OUT_LIMIT)}")
        if branch == self.base:
            raise Stop("ref_invalid", f"{subject} resolved to the base branch")
        return branch, resolved["head"]

    def conditional_step(self, step, context, *, resume_only=False):
        """Inherited deliveries keep their forge commands. An enrolled one never falls back to argv."""
        delivery = delivery_state.read_state(self.state_directory)["meta"].get("trackerParent")
        if not delivery:
            return None
        common = Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        name = hashlib.sha256(json.dumps(delivery).encode()).hexdigest()
        try:
            for path in (common / "delivery-strategy/approved" / (name + ".json"),
                         common / "model-selection" / ("approval-" + name + ".pin")):
                try:
                    path.lstat()
                    break
                except FileNotFoundError:
                    pass
            else:
                return None
            scripts = Path(__file__).resolve().parents[2] / "run-delivery/scripts"
            if Path.cwd() != self.repository or not (scripts / "controls.py").is_file():
                raise Stop("merge_refused", "Use the approved installation in the lead checkout for integration.")
            sys.path.insert(0, str(scripts))
            try:
                import controls
            finally:
                sys.path.remove(str(scripts))
            values = context.values
            try:
                controls.integrate(delivery, self.conditional, step, values["expectedHead"], values["baseHead"],
                                   subject=values["candidate"], branch=values["branch"], handed=values["handed"],
                                   directory=self.state_directory, base=self.base, remote=self.remote,
                                   resume_only=resume_only)
            except controls.writer.Held as error:
                raise Stop("merge_refused", str(error)) from None
            return Completed(0, "", "", False, 0)
        except (ImportError, OSError, KeyError, ValueError, TypeError, AttributeError):
            raise Stop("merge_refused", "The lead must restore the private integration writer and current evidence.") from None

    def forge_step(self, step_id: str, argv: list[str], cwd: Path, context: Context, timeout: float,
                   landed: Callable[[], bool] | None = None) -> Completed:
        """Run a step that talks to the forge, trying it again while it exits 75, after a wait from FORGE_RETRY_FIRST
        doubling to FORGE_RETRY_LONGEST, until the binding's forgeRetrySeconds have passed; then the candidate goes
        back to the queue as forge_unavailable. ``landed`` is asked after each 75 before trying again: a merge the
        forge made though it answered 75 is returned as it is, never made twice. Any other exit is returned."""
        limit = self.binding.get("forgeRetrySeconds", FORGE_RETRY_SECONDS)
        began, wait = self.clock(), FORGE_RETRY_FIRST
        while True:
            if step_id in ("ready", "merge"):
                guarded = self.conditional_step(step_id, context)
                if guarded is not None:
                    return guarded
            completed = self.run_argv(argv, cwd, context, timeout)
            if completed.timed_out or completed.returncode != machine.EX_TEMPFAIL:
                return completed
            if landed is not None and landed():
                return completed
            left = limit - (self.clock() - began)
            if left <= 0:
                said, kept = self.refusal(step_id, completed)
                raise Stop("forge_unavailable", f"{step_id} answered 75, try again later, for {limit:g}s: {said}; "
                                                f"{kept}; the candidate is queued again", requeued=True)
            self.sleep(min(wait, left))
            wait = min(wait * 2, FORGE_RETRY_LONGEST)

    def landed_beside(self, merged: str, base_head: str, synced: str) -> list[str] | None:
        """The base commits a merge landed beside: none when ``merged`` is ``synced``'s tree on top of ``base_head``;
        the commits between ``base_head`` and its first parent when that parent descends from ``base_head``, none of
        those commits is in ``synced``, and the merged tree is what ``synced`` merged into that parent makes; None,
        unverified, for any other first parent or tree: a rewritten base, or a first parent that is the candidate's own
        history, as a merge with its parents swapped makes."""
        parent = self.git("rev-parse", "--verify", "-q", f"{merged}^1", check=False).stdout.strip()
        if not parent:
            return None
        if parent == base_head:
            return [] if self.tree(merged) == self.tree(synced) else None
        if self.git("merge-base", "--is-ancestor", base_head, parent, check=False).returncode != 0:
            return None
        beside = self.git("rev-list", "--reverse", f"{base_head}..{parent}").stdout.split()
        if set(self.git("rev-list", f"{base_head}..{parent}", "--not", synced).stdout.split()) != set(beside):
            return None
        written = self.git("merge-tree", "--write-tree", "--no-messages", parent, synced, check=False)
        if written.returncode != 0 or written.stdout.split()[:1] != [self.tree(merged)]:
            return None
        return beside

    def candidate_said(self, completed: Completed, resolved: object, timeout: float) -> str:
        """Why the candidate step gave no branch and head, as a stop says it: its exit, the end of its stderr, and the
        end of what it printed, each scrubbed and bounded like a failed check's words."""
        env = self.environment()
        if completed.timed_out:
            parts = [f"the candidate command timed out after {timeout:g}s"]
        elif completed.returncode != 0:
            parts = [f"the candidate command exited {completed.returncode}"]
        elif resolved is None:
            parts = ["the candidate command printed no JSON"]
        else:
            parts = ["its JSON has no branch and full head"]
        error = scrubbed_tail(completed.stderr, env)
        if error:
            parts.append(f"stderr: {error}")
        if completed.stdout.strip():
            parts.append(f"stdout: {scrubbed_tail(completed.stdout, env, CANDIDATE_OUT_LIMIT)}")
        if len(parts) == 1 and not completed.timed_out:
            parts.append("it printed nothing")
        return "; ".join(parts)

    def candidate_step_problems(self, base_head: str) -> list[str]:
        """What keeps the binding's candidate step from running at this base: see candidate_problems."""
        def present(relative: str) -> bool:
            # Through symlinks, as the checkout the step runs in resolves them (.agent-skills/current is one), and
            # from the top level, where the runner's git runs, so ./tools/x.py is tools/x.py. Only a file counts.
            looked = self.git("cat-file", "--batch-check", "--follow-symlinks", stdin=f"{base_head}:{relative}\n",
                              check=False)
            parts = looked.stdout.split("\n", 1)[0].split()
            return looked.returncode == 0 and len(parts) == 3 and parts[1] == "blob"
        return candidate_problems(self.binding["candidate"], present, self.environment().get("PATH"))

    # -- sync --------------------------------------------------------------

    def declared_paths(self, item: dict) -> list[str]:
        inputs = {entry["id"]: entry for entry in self.binding["leadInputs"]}
        paths = list(self.binding["regenerable"]["paths"])
        for step in self.binding["postSync"]:
            paths += step["paths"]
        for name in item["leadInputs"]:
            paths += inputs[name]["paths"]
        return paths

    def sync(self, subject: str, result: Result) -> None:
        item = self.item(subject)
        if item["stage"] == "merged":
            raise Stop("already_merged", f"{subject} is already merged")
        base_head = self.load()
        result.base, result.baseHead = self.base, base_head
        context = self.context(subject, base_head)
        anchor = self.checkout(base_head, "base", prepare=False)
        branch, head = self.resolve(subject, context, anchor)
        result.head = head
        self.seam("after_resolve", subject)
        if head not in (item["head"], item["syncedHead"]):
            raise Stop("candidate_moved", f"{subject} is at {head}, not the reviewed or last synced head")
        tip = self.fetch(branch, "candidate")
        if tip != head:
            raise Stop("candidate_moved", f"{branch} moved to {tip} after {subject} resolved to {head}")
        inputs = {entry["id"]: entry for entry in self.binding["leadInputs"]}
        unknown = [name for name in item["leadInputs"] if name not in inputs]
        if unknown:
            raise Stop("binding_invalid", f"the binding declares no lead input {unknown}")
        self.set_item(subject, stage="syncing")
        self.checking(subject, item["title"], [{"label": "sync", "state": "running"}])
        context = context.with_values(branch=branch, head=head)
        checkout = self.checkout(head, "sync", prepare=True, context=context.with_values(treeSha=self.tree(head)))
        self.check_shared_outputs(item, checkout, base_head, head, context)
        # Decision 12: the candidate's own shared outputs, verified before the base comes in, so a head pushed after
        # hand-off can't carry a hand edit; the regeneration after the merge settles them as before.
        merge_base = self.git("merge-base", base_head, head, cwd=checkout).stdout.strip()
        self.verify_shared_outputs(merge_base, head, self.shared_changes(merge_base, head, checkout), context,
                                   [inputs[name] for name in item["leadInputs"]])
        self.merge_base_in(checkout, base_head, branch, context)
        declared = self.declared_paths(item)
        self.settle(subject, item, checkout, context, inputs, declared, f"Regenerate after syncing {branch} with {self.base}")
        self.seam("after_sync", subject)
        self.compare_with_review(checkout, item["head"], base_head, declared)
        synced = self.rev("HEAD", cwd=checkout)
        self.check_regions(item, checkout, base_head, synced)
        self.push(synced, subject)
        result.syncedHead = synced
        self.set_item(subject, stage="synced", syncedHead=synced)
        self.write(assignments={"/meta/baseHead": base_head})
        result.outcome = "synced"

    def settle(
        self, subject: str, item: dict, checkout: Path, context: Context, inputs: dict, declared: list[str], message: str,
    ) -> None:
        """Run the sync passes until they change nothing, committing each pass that changes something.

        Nothing is pushed until every later check passes, so a stop leaves the
        branch as it was.
        """
        touched: set[str] = set()
        for attempt in (1, 2):
            pass_context = context.with_values(treeSha=self.tree("HEAD", cwd=checkout))
            self.run_pass(subject, item, checkout, pass_context, inputs)
            changed = self.changed_paths(checkout)
            if not changed:
                break
            touched.update(changed)
            if attempt == 2:
                raise Stop("unstable_regeneration", "regeneration still changed files on its second pass", changed)
            self.git("add", "--all", cwd=checkout)
            self.git("commit", "--quiet", "-m", message, cwd=checkout)
        undeclared = [path for path in sorted(touched) if not matches_any(path, declared)]
        if undeclared:
            raise Stop("undeclared_change", "a sync step changed files outside the declared paths", undeclared)

    def check_regions(self, item: dict, checkout: Path, base: str, head: str) -> None:
        lane = item["lane"]
        try:
            outside = region_ownership.queue_problems(checkout, self.state(), lane, item.get("acceptedRegionPaths", []),
                                                      base, head)
        except region_ownership.RegionError as error:
            raise Stop("unreviewed_change", f"could not check region ownership: {error}") from error
        if outside:
            detail = "; ".join(f"{path}: {reason}" for path, reason in outside.items())
            raise Stop("unreviewed_change", f"region ownership refused {lane}'s changes: {detail}", outside)

    def check_shared_outputs(self, item: dict, checkout: Path, base: str, candidate: str, context: Context) -> None:
        """A lane may refresh a shared output without a claim when its listing stays the same."""
        for path, _owners, added, removed in self.unowned_listing_changes(item["lane"], checkout, base, candidate, context):
            raise self.listing_stop(path, added, removed)

    def shared_changes(self, merge_base: str, candidate: str, cwd: Path | None = None) -> list[str]:
        """The shared outputs ``candidate`` changes since ``merge_base``, by the binding's own patterns, sorted."""
        patterns = shared_patterns(self.binding)
        if not patterns:
            return []
        changed = self.git("diff", "--no-renames", "--name-only", "-z", merge_base, candidate, cwd=cwd).stdout
        return sorted(path for path in filter(None, changed.split("\0")) if matches_any(path, patterns))

    def verify_shared_outputs(self, merge_base: str, candidate: str, changed: list[str], context: Context,
                              lead_inputs: list[dict]) -> None:
        """Decisions 8 and 9: each shared output in ``changed`` is what the binding's own generators make of the
        candidate's tree. In a fresh worktree of the candidate's commit, outside every checkout, the binding's prepare
        commands run as a queue checkout's do; each changed output is put back to its ``merge_base`` bytes, or removed
        where it had none; and one regeneration pass runs: ``lead_inputs``, the regenerators, then postSync. Each output
        must then hold the candidate's bytes, or be absent where the candidate deleted it, or this stops with
        shared_output_irreproducible naming it. A step that fails or runs past its timeout stops with
        shared_output_generator_failed naming its argv. The worktree goes on every outcome."""
        if not changed:
            return
        timeout = self.binding["checkTimeoutSeconds"]
        folder = Path(tempfile.mkdtemp(prefix="shared-outputs-"))
        checkout = folder / "candidate"
        context = context.with_values(treeSha=self.tree(candidate))

        def ran(what: str, argv: list[str], completed: Completed, limit: float) -> None:
            if completed.returncode == 0 and not completed.timed_out:
                return
            status = f"ran past its {limit:g}-second timeout" if completed.timed_out else f"exited {completed.returncode}"
            tail = scrubbed_tail(completed.stderr or completed.stdout, self.environment())
            raise Stop("shared_output_generator_failed",
                       f"{what} {' '.join(argv)} {status}{f': {tail}' if tail else ''}; the shared outputs "
                       f"{', '.join(changed)} could not be verified", changed)

        try:
            self.git("worktree", "add", "--detach", "--quiet", str(checkout), candidate)
            for argv in self.binding.get("prepare") or []:
                ran("prepare", argv, self.run_declared(argv, checkout, context, timeout), timeout)
            for path in changed:
                target = inside(checkout, path)
                if self.git("cat-file", "-e", f"{merge_base}:{path}", check=False).returncode == 0:
                    self.git("checkout", "--quiet", merge_base, "--", path, cwd=checkout)
                elif target is not None and (target.is_file() or target.is_symlink()):
                    target.unlink()
            for entry in lead_inputs:
                limit = entry.get("timeoutSeconds", timeout)
                ran(f"lead input {entry['id']}", entry["argv"], self.run_argv(entry["argv"], checkout, context, limit), limit)
            for argv in self.binding["regenerable"]["regenerators"]:
                ran("regenerator", argv, self.run_argv(argv, checkout, context, timeout), timeout)
            for entry in self.binding.get("postSync") or []:
                ran("postSync step", entry["argv"], self.run_argv(entry["argv"], checkout, context, timeout), timeout)
            differing = []
            for path in changed:
                expected = self.git("rev-parse", "-q", "--verify", f"{candidate}:{path}", check=False).stdout.strip()
                target = inside(checkout, path)
                present = target is not None and target.is_file()
                actual = self.git("hash-object", "--", path, cwd=checkout).stdout.strip() if present else ""
                if expected == actual:
                    continue
                differing.append(f"{path} ({'the candidate deletes it, and regeneration writes it' if not expected else 'regeneration does not write it' if not present else 'regeneration writes other bytes'})")
            if differing:
                raise Stop("shared_output_irreproducible",
                           f"the binding's generators, run on the candidate's own tree, don't reproduce "
                           f"{'; '.join(differing)}: regenerate the shared outputs from the sources and commit them, "
                           "or revert the hand edit", [entry.split(" (", 1)[0] for entry in differing])
        finally:
            removed = self.git("worktree", "remove", "--force", str(checkout), check=False)
            shutil.rmtree(folder, ignore_errors=True)
            if removed.returncode != 0:
                self.git("worktree", "prune", check=False)

    def unowned_listing_changes(
        self, lane: str, checkout: Path, base: str, candidate: str, context: Context | None,
    ) -> Iterator[tuple[str, list[str], list[str], list[str]]]:
        """Each regenerable listing the candidate changed what it lists of, where ``lane`` isn't its only owner: the
        listing's path, the lanes that own it, and the outputs added and removed, in the binding's order. A hand-off asks the same question
        before the lead accepts, so a lane is told while the listing can still be granted."""
        ownership = self.state().get("laneOwnership")
        regenerable = self.binding["regenerable"]
        if ownership is None or not regenerable["regenerators"] or not regenerable.get("listings"):
            return
        merge_base = self.git("merge-base", base, candidate, cwd=checkout).stdout.strip()
        changed = set(self.git("diff", "--no-renames", "--name-only", "-z", merge_base, candidate,
                               cwd=checkout).stdout.split("\0"))
        for entry in regenerable["listings"]:
            path = entry["path"]
            if path not in changed:
                continue
            owners = [owner for owner, claims in ownership.items() if any(fnmatch.fnmatchcase(path, g) for g in claims)]
            if owners != [lane]:
                added, removed = self.listing_change(checkout, path, entry["argv"], merge_base, base, candidate, context)
                if added or removed:
                    yield path, owners, added, removed

    def merge_base_in(self, checkout: Path, base_head: str, branch: str, context: Context | None = None) -> None:
        self.merge_in(checkout, base_head, base_head, "--theirs", f"Merge {self.base} into {branch}", context=context)

    def merge_in(
        self, checkout: Path, other: str, base_side: str, side: str, message: str, against: str = "the base",
        context: Context | None = None,
    ) -> None:
        """Merge ``other`` into the checkout; only regenerable paths may conflict, and they take the base side.

        ``base_side`` is the commit that holds the base's version of a path and
        ``side`` the checkout option that selects it: the base is the incoming
        side when a candidate syncs, and the checkout's own side when a batch
        merges a candidate into the tree it has accumulated. A conflicted path
        with a listing compares the three versions' listings: it takes the base
        side when the candidate left its listing as the merge base had it, the
        candidate's side when only the candidate changed it and the base's side
        is what the regenerators make of it, and stops otherwise. The
        regenerators then refresh the digests of whichever side it took.
        """
        merged = self.git("merge", "--no-ff", "--no-commit", "--no-edit", other, cwd=checkout, check=False)
        conflicts = sorted(set(filter(None, self.git(
            "diff", "--name-only", "-z", "--diff-filter=U", cwd=checkout).stdout.split("\0"))))
        if merged.returncode != 0 and not conflicts:
            raise RuntimeError(f"merging {other} failed: {merged.stderr.strip()}")
        outside = [path for path in conflicts if not matches_any(path, self.binding["regenerable"]["paths"])]
        if outside:
            self.git("merge", "--abort", cwd=checkout, check=False)
            raise Stop("source_conflict", f"{against} conflicts outside the regenerable paths", outside)
        listings = {entry["path"]: entry["argv"] for entry in self.binding["regenerable"].get("listings", [])}
        taken: dict[str, tuple[str, str]] = {}
        if any(path in listings for path in conflicts):
            # The candidate is the side that isn't the base's: the incoming commit in a batch, the checkout's own in a sync.
            candidate = other if other != base_side else self.rev("HEAD", cwd=checkout)
            candidate_side = "--ours" if side == "--theirs" else "--theirs"
            merge_base = self.git("merge-base", base_side, candidate, cwd=checkout).stdout.strip()
            try:
                for path in conflicts:
                    if path in listings and self.listing_side(
                            checkout, path, listings[path], merge_base, base_side, candidate, against, context) == "candidate":
                        self.base_side_regenerable(merge_base, base_side, path, against, context)
                        taken[path] = (candidate, candidate_side)
            except Stop:
                self.git("merge", "--abort", cwd=checkout, check=False)
                raise
        for path in conflicts:
            # Take the base side unless the listing chose the candidate's; a path that side deleted stays deleted.
            commit, option = taken.get(path, (base_side, side))
            if self.git("cat-file", "-e", f"{commit}:{path}", cwd=checkout, check=False).returncode == 0:
                self.git("checkout", option, "--", path, cwd=checkout)
                self.git("add", "--", path, cwd=checkout)
            else:
                self.git("rm", "--quiet", "--force", "--", path, cwd=checkout)
        if self.git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=checkout, check=False).returncode == 0:
            # Committed before anything else runs, so every later step sees the new merge base.
            self.git("commit", "--quiet", "-m", message, cwd=checkout)

    def base_side_regenerable(self, merge_base: str, base_side: str, path: str, against: str,
                              context: Context | None) -> None:
        """Decision 26: the candidate's side of a listed ``path`` drops whatever the base's side changed in it, so it
        is taken only when the base's version is what the regenerators make of the base's tree from the merge base's.
        Lead inputs aren't run for the base's side; a generator that fails stops as it does for the candidate's."""
        try:
            self.verify_shared_outputs(merge_base, base_side, [path], context or Context(), [])
        except Stop as stop:
            if stop.reason != "shared_output_irreproducible":
                raise
            raise Stop("source_conflict", f"{against} changed {path} beyond what the regenerators write, so taking the "
                       f"candidate's side would drop it; resolve it by hand, keeping {against}'s change, and hand off "
                       "again", [path]) from None

    def listed_outputs(self, checkout: Path, path: str, argv: list[str], commit: str, which: str,
                       context: Context | None) -> list[str]:
        """The outputs one version of ``path`` lists, as its listing command prints them."""
        shown = self.git("show", f"{commit}:{path}", cwd=checkout, check=False)
        if shown.returncode != 0:
            raise Stop("source_conflict", f"{path} is absent at the {which}, so its listings can't be compared; "
                       "nothing was regenerated", [path])
        completed = self.run_argv(argv, checkout, context or Context(), self.binding["checkTimeoutSeconds"], stdin=shown.stdout)
        listed: object = None
        why = None
        if completed.returncode != 0:
            said, kept = self.refusal("listing", completed, CANDIDATE_OUT_LIMIT)
            why = f"{said if completed.timed_out else f'exited {completed.returncode}: {said}'}; {kept}"
        elif not completed.stdout.strip():
            why = "printed nothing"
        else:
            try:
                listed = json.loads(completed.stdout)
            except (ValueError, RecursionError):
                listed = None
            if not isinstance(listed, list) or not all(isinstance(entry, str) for entry in listed):
                why = "printed something other than a JSON array of strings"
        if why is not None:
            raise Stop("source_conflict", f"the listing of {path} at the {which} {why}; nothing was regenerated", [path])
        return listed  # type: ignore[return-value]

    def listing_change(
        self, checkout: Path, path: str, argv: list[str], merge_base: str, base: str, candidate: str, context: Context | None,
    ) -> tuple[list[str], list[str]]:
        """The outputs the candidate added to and removed from what ``path`` lists since the merge base, each sorted."""
        before = set(self.listed_outputs(checkout, path, argv, merge_base, "merge base", context))
        self.listed_outputs(checkout, path, argv, base, "base", context)
        after = set(self.listed_outputs(checkout, path, argv, candidate, "candidate", context))
        return sorted(after - before), sorted(before - after)

    @staticmethod
    def listing_stop(path: str, added: list[str], removed: list[str]) -> Stop:
        changes = [f"added {', '.join(added)}" if added else "", f"removed {', '.join(removed)}" if removed else ""]
        return Stop("source_conflict", f"the candidate changed the outputs {path} lists ({'; '.join(filter(None, changes))}); "
                    "resolve it by hand, taking the candidate's side, and hand off again", [path])

    def listing_side(
        self, checkout: Path, path: str, argv: list[str], merge_base: str, base: str, candidate: str, against: str,
        context: Context | None,
    ) -> str:
        """The side a conflicted ``path`` takes, by what its three versions list.

        ``base`` when the candidate lists what the merge base did, ``candidate``
        when only the candidate changed the listing, and a stop when both sides
        did: regeneration refreshes digests, but never adds or removes an output.
        """
        before = set(self.listed_outputs(checkout, path, argv, merge_base, "merge base", context))
        at_base = set(self.listed_outputs(checkout, path, argv, base, "base", context))
        after = set(self.listed_outputs(checkout, path, argv, candidate, "candidate", context))
        if after == before:
            return "base"
        if at_base == before:
            return "candidate"
        raise Stop("source_conflict", f"both the candidate and {against} changed the outputs {path} lists (the candidate "
                   f"{listing_change(before, after)}; {against} {listing_change(before, at_base)}); resolve it by hand, "
                   "keeping both sides' outputs, and hand off again", [path])

    def run_pass(self, subject: str, item: dict, checkout: Path, context: Context, inputs: dict) -> None:
        timeout = self.binding["checkTimeoutSeconds"]
        for name in item["leadInputs"]:
            self.run_lead_input(inputs[name], checkout, context)
        for argv in self.binding["regenerable"]["regenerators"]:
            self.step(argv, checkout, context, timeout, "regenerator")
        for entry in self.binding["postSync"]:
            self.step(entry["argv"], checkout, context, timeout, "postSync step")

    def step(self, argv: list[str], checkout: Path, context: Context, timeout: float, what: str) -> None:
        completed = self.run_argv(argv, checkout, context, timeout)
        if completed.returncode != 0:
            said, kept = self.refusal(what, completed)
            raise Stop("sync_step_failed", f"{what} {argv[0]} {said if completed.timed_out else 'failed: ' + said}; {kept}")

    def run_lead_input(self, entry: dict, checkout: Path, context: Context) -> None:
        timeout = entry.get("timeoutSeconds", self.binding["checkTimeoutSeconds"])
        lease_id = entry.get("lease")
        if lease_id is None:
            self.step(entry["argv"], checkout, context, timeout, f"lead input {entry['id']}")
            return
        held = [lease for lease in self.state()["leases"] if lease["id"] == lease_id]
        if not held or held[0]["holder"] != self.lead:
            raise Stop("lease_required", f"lead input {entry['id']} needs lease {lease_id}, which the lead does not hold")
        lease = next(item for item in self.binding["leases"] if item["id"] == lease_id)
        failure: Stop | None = None
        try:
            if "materialize" in lease:
                self.step(lease["materialize"], checkout, context, timeout, f"lease {lease_id} materialize")
            self.step(entry["argv"], checkout, context, timeout, f"lead input {entry['id']}")
        except Stop as stop:
            failure = stop
        finally:
            # Withdrawn on every exit, before anything is committed.
            if "withdraw" in lease:
                completed = self.run_argv(lease["withdraw"], checkout, context, timeout)
                if completed.returncode != 0:
                    said, kept = self.refusal(f"lease {lease_id} withdraw", completed)
                    raise Stop("lease_withdraw_failed", f"withdrawing lease {lease_id} failed: {said}; nothing is pushed; {kept}")
        if failure is not None:
            raise failure

    def compare_with_review(self, checkout: Path, reviewed: str, base_head: str, declared: list[str]) -> None:
        """The synced tree equals the reviewed head merged with the base, outside declared paths."""
        merged = self.git("merge-tree", "--write-tree", "--no-messages", reviewed, base_head, cwd=checkout, check=False)
        if merged.returncode not in (0, 1) or not merged.stdout.strip():
            raise RuntimeError(f"git merge-tree failed: {merged.stderr.strip()}")
        expected = self.listing(merged.stdout.split()[0], checkout, declared)
        actual = self.listing(self.tree("HEAD", cwd=checkout), checkout, declared)
        differing = sorted({path for path in set(expected) | set(actual) if expected.get(path) != actual.get(path)})
        if differing:
            raise Stop("unreviewed_change", "the synced tree differs from the reviewed head merged with the base", differing)

    def listing(self, tree: str, checkout: Path, declared: list[str]) -> dict[str, str]:
        listed = self.git("ls-tree", "-r", "-z", "--full-tree", tree, cwd=checkout).stdout
        entries = {}
        for line in filter(None, listed.split("\0")):
            meta, path = line.split("\t", 1)
            if not matches_any(path, declared):
                entries[path] = meta
        return entries

    def push(self, synced: str, subject: str) -> None:
        """Push the synced head to the candidate's queue ref, under a lease on that ref, never to its branch."""
        ref = self.queue_ref(subject)
        held = self.remote_ref(ref)
        pushed = self.git(
            "push", "--quiet", f"--force-with-lease={ref}:{held or ''}", self.remote, f"{synced}:{ref}", check=False,
        )
        if pushed.returncode != 0:
            if self.remote_ref(ref) != held:
                raise Stop("candidate_moved", f"{ref} moved during sync; nothing was pushed")
            said, kept = self.refusal("push", pushed)
            raise Stop("push_refused", f"pushing {ref} failed: {said}; {kept}")

    def move_branch(self, branch: str, held: str, to: str) -> Completed:
        """Move the lane's branch from ``held`` to ``to`` under a lease on ``held``, and say how the push ended."""
        if branch == self.base:
            raise Stop("ref_invalid", "the runner never pushes to the base branch")
        return self.git(
            "push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{held}",
            self.remote, f"{to}:refs/heads/{branch}", check=False,
        )

    def move_back(self, branch: str, synced: str, handed: str) -> str | None:
        """Drop the queue's synced commit from the lane's branch, or return it when the branch has moved since."""
        for _ in range(2):
            if self.move_branch(branch, synced, handed).returncode == 0:
                return None
            # A branch the forge deleted holds nothing of the queue's; one someone pushed to keeps the synced commit,
            # as does one the remote can't be asked about. One still at the synced head is tried once more.
            try:
                tip = self.remote_ref(f"refs/heads/{branch}")
            except RuntimeError:
                return synced
            if tip is None:
                return None
            if tip != synced:
                return synced
        return synced

    def await_candidate(self, subject: str, context: Context, cwd: Path, handed: str, synced: str) -> None:
        """Re-resolve the candidate until it reports the synced head, within checkTimeoutSeconds, as a forge that
        updates a change request's head late does only after the branch moved."""
        deadline = time.monotonic() + self.binding["checkTimeoutSeconds"]
        while True:
            _, head = self.resolve(subject, context, cwd)
            if head == synced:
                return
            if head != handed:
                raise Stop("candidate_moved", f"{subject} moved to {head} while the queue moved it to {synced}")
            if time.monotonic() >= deadline:
                raise Stop("candidate_moved", f"{subject} still reports {handed}, not the synced head {synced}, "
                                              f"{self.binding['checkTimeoutSeconds']:g}s after the queue moved it")
            time.sleep(CANDIDATE_POLL_SECONDS)

    # -- check -------------------------------------------------------------

    def check(self, subject: str, result: Result, carried: dict | None = None) -> None:
        item = self.item(subject)
        synced = item["syncedHead"]
        if synced is None or item["stage"] not in ("synced", "checking", "checked", "stopped"):
            raise Stop("not_synced", f"{subject} has no synced head to check")
        base_head = self.load()
        result.base, result.baseHead, result.syncedHead = self.base, base_head, synced
        context = self.context(subject, base_head)
        anchor = self.checkout(base_head, "resolve", prepare=False)
        branch, head = self.resolve(subject, context, anchor)
        result.head = head
        if head != item["head"] or self.fetch(branch, "candidate") != item["head"]:
            raise Stop("candidate_moved", f"{subject} is no longer at its handed head {item['head']}")
        if self.fetch_queued(subject) != synced:
            raise Stop("candidate_moved", f"{self.queue_ref(subject)} is no longer at {subject}'s synced head {synced}")
        if self.git("merge-base", "--is-ancestor", base_head, synced, check=False).returncode != 0:
            raise Stop("base_moved", f"{self.base} moved since {subject} was synced")
        context = context.with_values(branch=branch, head=synced, expectedHead=synced)
        # A stopped run's record is read above (item) and spent here: only this run's own stop keeps another.
        self.set_item(subject, stage="checking", checks=[], drop=("stoppedRun",))
        # A lone candidate's panel names the base it is checked against, which a check.superseded that ends it repeats.
        self.checking(subject, item["title"], [{"label": "selecting checks", "state": "running"}],
                      base={"ref": self.base, "head": base_head})
        self.started[subject] = self.journal("check.started", subject, data={})
        self.failed[subject] = {}
        # Once a check fails, a new hand-off the lead accepts may end the rest of this run (check.superseded).
        with self.watching(subject, item["head"]):
            self.check_watched(subject, item, synced, base_head, context, result, carried)

    def check_watched(self, subject: str, item: dict, synced: str, base_head: str, context: Context, result: Result,
                      carried: dict | None) -> None:
        checkout = self.checkout(synced, "check", context=context.with_values(treeSha=self.tree(synced)))
        self.assert_clean(checkout, "a fresh checkout of the synced head")
        changes = self.changes(base_head, synced)
        selection, checks = self.select(subject, base_head, synced, changes, checkout, context)
        result.selection = selection
        if not checks:
            if changes:
                raise Stop("no_checks", "nothing would check this candidate's changes")
            result.notes.append("the candidate changes nothing, so no check was selected")
        checked = self.scope_context(context.with_values(treeSha=self.tree(synced)), changes, synced, "check")
        # A plan made for another base head says nothing of the commits after it: then every check runs again.
        carry = self.carry(subject, checks, carried if carried and carried["to"] == base_head else None, result,
                           checkout, checked)
        self.write_progress([subject], [{"id": check["id"], "state": "pending", **check_title(check)} for check in checks])
        tree = self.tree(synced)
        reused = self.reusable([(subject, item)], [check for check in checks if check["id"] not in carry],
                               tree, checkout, checked)
        again = self.stopped_reuse([(subject, item)], [check for check in checks if check["id"] not in carry
                                                       and check["id"] not in reused], checks, tree, base_head,
                                   checkout, checked)
        reused = {**reused, **again}
        outcomes = self.run_checks([subject], checks, checkout, checked, result, reused=reused, carried=carry)
        if self.ending(subject) is not None:
            raise self.superseded_stop(subject)
        self.assert_clean(checkout, "the checkout after the checks")
        failed = [check for check in checks if outcomes[check["id"]] in ("failed", "timed_out")]
        if failed:
            self.stopping[subject] = self.stopped_record(subject, item, synced, tree, base_head, checks, outcomes,
                                                         result, carry, again)
            self.classify(subject, failed, checks, checkout, base_head, changes, context, result)
        self.set_item(subject, stage="checked")
        self.write(assignments={"/meta/baseHead": base_head})
        self.journal("check.finished", subject, data={},
                     because=[self.started.get(subject)])
        result.outcome = "checked"

    def carry(self, subject: str, checks: list[dict], carried: dict | None, result: Result, checkout: Path,
              context: Context) -> dict[str, dict]:
        """Of the checks selected now, those the base move carries, journaled once; a check that runs again needs its
        prerequisites' output, so they run again too.

        Each one the plan names carries only when ``applies`` says its passed run before the move stands for this
        one: the plan judged the moved paths, and here the definition and the facts are judged, against those the
        queue's run would have now. A row written before runs recorded facts is given those, so it carries as it did.
        """
        self.carried_now = []
        if not carried:
            return {}
        carry = {}
        for check in checks:
            row = carried["checks"].get(check["id"])
            if row is None:
                continue
            facts = self.run_facts(check, checkout, context)
            record = {"check": check["id"], "definition": check_definition(check, self.binding), "head": carried["from"],
                      "tree": carried["fromTree"], "result": "passed", "where": "runner",
                      "environment": row.get("environment", facts["environment"]), "host": row.get("host", facts["host"])}
            sealed = bool(row.get("sealed"))
            if sealed:
                # Judged by the definition it ran under, never the current one, and over all that differs between the
                # two synced trees: what a re-sync regenerated is in no base commit.
                record.update(sealed=True, definition=row.get("definition"))
            reasons = self.applies(record, check, context.values["treeSha"] if sealed else None, self.binding, facts,
                                   changed=None if sealed else carried["paths"])
            if reasons:
                note = f"{check['id']} was run again, not carried: {'; '.join(reasons)}"
                if note not in self.notes:
                    self.notes.append(note)
                continue
            carry[check["id"]] = row
        dropped = True
        while dropped:
            dropped = False
            for check in checks:
                if check["id"] not in carry:
                    for name in check["prerequisites"]:
                        if carry.pop(name, None) is not None:
                            dropped = True
        if carry:
            commits = carried["commits"]
            again = [check["id"] for check in checks if check["id"] not in carry]
            words = (f"Carried {', '.join(carry)} to {self.base} at {carried['to']}: {len(commits)} base "
                     f"commit{'' if len(commits) == 1 else 's'} ({', '.join(commits)}) changed nothing "
                     f"{'it reads' if len(carry) == 1 else 'they read'}"
                     # A sealed pass carries though they changed a file the candidate changes too.
                     + ("; " if any(row.get("sealed") for row in carry.values()) else f" or {subject} changes; ")
                     + (f"ran again: {', '.join(again)}" if again else "nothing ran again"))
            self.journal("check.carried", subject, data={
                "checks": list(carry), "ranAgain": again, "base": {"ref": self.base, "head": carried["to"]},
                "commits": list(commits)})
            result.notes.append(words)
        self.carried_now = list(carry)
        return carry

    def stopped_reuse(self, members: list[tuple[str, dict]], candidates: list[dict], checks: list[dict], tree: str,
                      base_head: str, checkout: Path, context: Context) -> dict[str, dict]:
        """Of ``candidates``, the checks to reuse from the runs a failed check stopped, each member's own record read.

        A record stands only at its member's handed head, on the same base head and at the very tree checked now, so
        a new hand-off, a base move or another batch reuses nothing from it. Each check it holds is then reused when
        ``applies`` says its pass stands for the run the queue would make now: the same definition, environment and
        host facts. A check another selected check builds on runs, so its output is there. Every reason a check runs
        is noted.
        """
        needed = {name for check in checks for name in check["prerequisites"]}
        found: dict[str, dict] = {}
        for subject, item in members:
            record = item.get("stoppedRun")
            if not record:
                continue
            whose = "the stopped run" if len(members) == 1 else f"{subject}'s stopped run"
            why = (f"it was for another head, {record['head'][:10]}" if record["head"] != item["head"] else
                   f"the base moved from {record['baseHead'][:10]} to {base_head[:10]}"
                   if record["baseHead"] != base_head else
                   "the synced tree is not the one it checked" if record["tree"] != tree else None)
            if why is not None:
                self.notes.append(f"nothing was reused from {whose}: {why}")
                continue
            rows = {row["id"]: row for row in record["checks"]}
            for check in candidates:
                row = rows.get(check["id"])
                if row is None or check["id"] in found:
                    continue
                if check["id"] in needed:
                    reasons = ["another check needs its output"]
                else:
                    entry = {"check": check["id"], "definition": row["definition"], "head": row["head"],
                             "tree": record["tree"], "result": "passed", "where": "runner",
                             "environment": row["environment"], "host": row["host"],
                             **({"sealed": True} if row.get("sealed") else {})}
                    reasons = [reason.replace("the lane's run", "the stopped run") for reason in
                               self.applies(entry, check, tree, self.binding, self.run_facts(check, checkout, context))]
                if reasons:
                    self.notes.append(f"{check['id']} was run, not reused from {whose}: {'; '.join(reasons)}")
                    continue
                found[check["id"]] = {"subject": subject, "head": row["head"], "tree": record["tree"],
                                      "facts": {**{key: row[key] for key in ("environment", "host")},
                                                **sealed_fields(row)},
                                      "stopped": row["started"], "row": row}
        return found

    def stopped_record(self, subject: str, item: dict, synced: str, tree: str, base_head: str, checks: list[dict],
                       outcomes: dict[str, str], result: Result, carry: dict, again: dict) -> dict:
        """What a re-queue at this head may reuse if a failed check stops this run: each check this run ran and passed,
        with its definition and the facts its run had, and each it reused from an earlier stopped run, as recorded
        there. A check carried over a base move or reused from the lane's records is judged again its own way, and one
        that no run can stand for, excluded from reuse or using what the tree does not determine, is left out."""
        ran = {entry["id"]: entry for entry in result.checks if entry.get("state") == "passed"}
        excluded = {entry["check"] for entry in self.binding.get("reuse", {}).get("exclude", [])}
        rows = []
        for check in checks:
            if check["id"] in excluded or undetermined(check, self.binding):
                continue
            if check["id"] in again:
                rows.append(again[check["id"]]["row"])
            elif outcomes.get(check["id"]) == "passed" and check["id"] not in carry and check["id"] in ran:
                rows.append({"id": check["id"], "head": synced, "started": self.started[subject],
                             "definition": check_definition(check, self.binding),
                             "environment": ran[check["id"]]["environment"], "host": ran[check["id"]]["host"],
                             **({"sealed": True} if ran[check["id"]].get("sealed") else {})})
        return {"head": item["head"], "syncedHead": synced, "tree": tree, "baseHead": base_head,
                "started": self.started[subject], "checks": rows}

    def batch_record(self, member: Member, last: Member, base_head: str, probe: Probe) -> dict:
        """What a re-queue of ``member`` may reuse from a batch run a failed check stopped: the run that checked the
        tree the batch built up to ``last``, recorded as a lone run's is."""
        outcomes = {entry["id"]: entry.get("state") for entry in probe.result.checks}
        return self.stopped_record(member.subject, member.item, last.commit, last.tree, base_head, probe.checks,
                                   outcomes, probe.result, {}, probe.again)

    def assert_clean(self, checkout: Path, what: str) -> None:
        changed = self.changed_paths(checkout)
        if changed:
            raise Stop("dirty_checkout", f"{what} is not clean", changed)

    def carry_plan(self, subject: str) -> dict | None:
        """The passed checks a base move carries to the new base with no run again, or None when it carries none.

        The move is the base's commits since the base the synced head was checked on, its files listed without rename
        detection, so a rename is a path removed and a path added. No whole pass carries when one of them is in the
        candidate's own diff. Otherwise each carries when every file matches ``selection.unread``;
        failing that, a check carries when its read set is known, every readers entry naming it being complete, and no
        file is in it, as ``path_reasons`` judges for ``applies``. The binding file is read by every check and matches
        no unread pattern. An alwaysRun check carries only on a move wholly unread. A sealed row carries when its
        definition is still the check's and no file matches the list in it (see ``sealed_stands``), whatever the
        candidate changed: the check step compares the two synced trees whole by the list. The plan names the
        paths and the head the rows were checked at, so the check step can judge the rest of ``applies``.
        """
        unread = (self.binding.get("selection") or {}).get("unread") or []
        item = self.item(subject)
        synced = item["syncedHead"]
        if synced is None:
            return None
        moved_to = self.fetch(self.base, "base")
        checked_on = self.git("merge-base", synced, moved_to, check=False).stdout.strip()
        if not checked_on or checked_on == moved_to:
            return None
        moved = sorted({path for path in self.git("diff", "--name-only", "--no-renames", "-z", checked_on, moved_to)
                       .stdout.split("\0") if path})
        own = {path for change in self.changes(checked_on, synced) for path in (change["path"], change.get("oldPath"))
               if path}
        if not moved:
            return None
        overlap = bool(own.intersection(moved))
        unread_only = all(path != BINDING_PATH and matches_any(path, unread) for path in moved)
        # Readers name catalogue ids only, so an alwaysRun check's read set is never known; the rule says so anyway.
        always = {check["id"] for check in self.binding["alwaysRun"]}
        carried = {}
        for row in item["checks"]:
            if row["state"] not in ("passed", "reused"):
                continue
            if row.get("sealed"):
                if self.sealed_stands(row, moved):
                    carried[row["id"]] = row
                continue
            if overlap:
                continue
            # The moved paths are judged here as applies judges them; the check step judges the rest (see carry).
            if row["id"] in always and not unread_only:
                continue
            if not path_reasons({"id": row["id"]}, moved, self.binding, None):
                carried[row["id"]] = row
        if not carried:
            return None
        commits = self.git("rev-list", "--reverse", f"{checked_on}..{moved_to}").stdout.split()
        return {"checks": carried, "to": moved_to, "commits": commits, "paths": moved, "from": synced,
                "fromTree": self.tree(synced)}

    def changes(self, base_head: str, head: str) -> list[dict]:
        listed = self.git("diff", "--name-status", "-z", "-M", "-C", base_head, head).stdout.split("\0")
        changes = []
        index = 0
        while index < len(listed) - 1:
            status = listed[index]
            index += 1
            if not status:
                continue
            letter = status[0]
            if letter in ("R", "C"):
                changes.append({"path": listed[index + 1], "status": letter, "oldPath": listed[index]})
                index += 2
            else:
                changes.append({"path": listed[index], "status": letter})
                index += 1
        return changes

    def provider(self, source: str, checkout: Path, request: dict, context: Context) -> tuple[dict, list[dict], bool, list[str]]:
        """Run one provider. Returns its record, its checks, widened, and uncovered."""
        settings = self.binding["provider"]
        if settings is None:
            return {"source": source, "outcome": "missing", "detail": "the binding declares no provider"}, [], False, []
        cwd = inside(checkout, settings["cwd"])
        if cwd is None or not cwd.is_dir():
            return {"source": source, "outcome": "missing", "detail": "the provider's cwd is not in the checkout"}, [], False, []
        completed = self.run_argv(settings["argv"], cwd, context, settings["timeoutSeconds"], stdin=json.dumps(request))
        if completed.timed_out:
            return {"source": source, "outcome": "timed_out", "detail": f"no answer within {settings['timeoutSeconds']}s"}, [], False, []
        # Its words reach the record and the journal, so they are scrubbed and bounded as a stop's are.
        said = scrubbed_tail(completed.stderr, self.environment())
        if completed.returncode is None:
            return {"source": source, "outcome": "missing", "detail": said}, [], False, []
        if completed.returncode != 0:
            return {"source": source, "outcome": "failed", "detail": f"exited {completed.returncode}: {said}"}, [], False, []
        try:
            answer = json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            return {"source": source, "outcome": "malformed", "detail": f"not JSON: {error}"}, [], False, []
        problems = validate(answer, load_schema("affected-checks/1"))
        if not problems:
            problems = selection_errors(answer["checks"], self.binding, check_cwd=checkout)
            problems += self.profile_errors(answer["checks"])
            # A provider never replaces the binding's own checks.
            reserved = {check["id"] for check in [*self.binding["alwaysRun"], *self.binding["fallback"]]}
            problems += [f"{check['id']}: reuses the id of a binding check" for check in answer["checks"] if check["id"] in reserved]
        if problems:
            return {"source": source, "outcome": "malformed", "detail": "; ".join(problems)[:800]}, [], False, []
        return (
            {"source": source, "outcome": "selected", "detail": f"{len(answer['checks'])} checks"},
            answer["checks"], answer["widened"], answer["uncovered"],
        )

    def profile_errors(self, checks: list[dict]) -> list[str]:
        known = self.binding["profiles"]
        return [
            f"{check['id']}: unknown environment profile {check['environmentProfile']}"
            for check in checks
            if "environmentProfile" in check and check["environmentProfile"] not in known
        ]

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def lead_selection(self, subjects: list[str]) -> list[dict] | None:
        """Each member's own lead selection, when the binding allows them and every member has one for its reviewed head.

        None means the provider selects, as it does for a candidate without
        one. A selection made at another head is void: new code is never
        checked with checks chosen for the old.
        """
        items = [self.item(subject) for subject in subjects]
        recorded = [item for item in items if "leadSelection" in item]
        if not recorded:
            return None
        if not self.binding.get("selection", {}).get("lead"):
            self.note("the lead's check selection is ignored: the binding does not set selection.lead")
            return None
        current = [item for item in recorded if item["leadSelection"]["head"] == item["head"]]
        for item in recorded:
            if item not in current:
                self.note(f"the lead's check selection for {item['subject']} is void: it was made at "
                          f"{item['leadSelection']['head']}, and the reviewed head is {item['head']}")
        missing = [item["subject"] for item in items if item not in current]
        if missing:
            if current:
                self.note(f"the provider selects the batch's checks: {', '.join(missing)} has no lead selection "
                          "for its reviewed head")
            return None
        return [{"subject": item["subject"], **copy.deepcopy(item["leadSelection"]),
                 "checks": self.listed_now(item["leadSelection"]["checks"])} for item in current]

    def lead_checks(self, members: list[dict], checkout: Path) -> list[dict]:
        """The union of the members' selections, in member order, refused when two run a check differently.

        Two members define a check alike when it runs alike, by its definition's digest: reasons and title don't
        count, and the first member's are the ones kept.
        """
        chosen: dict[str, dict] = {}
        for member in members:
            for check in member["checks"]:
                if (check["id"] in chosen
                        and check_definition(chosen[check["id"]], self.binding) != check_definition(check, self.binding)):
                    raise Stop("selection_invalid", f"the lead's selections for the batch define {check['id']} differently")
                chosen.setdefault(check["id"], check)
        checks = list(chosen.values())
        reserved = {check["id"] for check in [*self.binding["alwaysRun"], *self.binding["fallback"]]}
        problems = selection_errors(checks, self.binding, check_cwd=checkout)
        problems += self.profile_errors(checks)
        problems += [f"{check['id']}: reuses the id of a binding check" for check in checks if check["id"] in reserved]
        if problems:
            raise Stop("selection_invalid", "the lead's check selection: " + "; ".join(problems)[:800])
        return checks

    def record_selection(self, subjects: list[str], members: list[dict] | None, selection: dict | None = None) -> None:
        """Say on each queue row whose choice its checks are, so the lead's never passes for the provider's.

        Written only under a binding that enables lead selection; elsewhere every check is the provider's. A row
        with no lead selection whose checks the runner widened to the binding's fallback, for a reason, names it, so
        the views can say so; a provider that widened its own answer adds no fallback.
        """
        by_subject = {member["subject"]: member for member in members or []}
        fallback = ([check["id"] for check in self.binding["fallback"]]
                    if members is None and (selection or {}).get("fallbackReasons") else [])

        def build(current: dict) -> tuple[dict, dict]:
            queue = [dict(item) for item in current["queue"]]
            for item in queue:
                if item["subject"] in subjects:
                    member = by_subject.get(item["subject"])
                    item["checkSelection"] = ({"by": "lead", "head": member["head"], "reason": member["reason"]}
                                              if member else {"by": "provider", **({"fallback": fallback} if fallback else {})})
            return {"queue": queue}, {}

        self.write(build=build)

    def select(
        self, subject: str, base_head: str, synced: str, changes: list[dict], checkout: Path, context: Context,
        subjects: list[str] | None = None,
    ) -> tuple[dict, list[dict]]:
        subjects = subjects or [subject]
        members = self.lead_selection(subjects)
        if members is not None:
            selection, ordered = self.select_by_lead(members, checkout)
        else:
            selection, ordered = self.select_by_provider(base_head, synced, changes, checkout, context, subjects)
        if self.binding.get("selection", {}).get("lead"):
            self.record_selection(subjects, members, selection)
        return selection, ordered

    def select_by_lead(self, members: list[dict], checkout: Path) -> tuple[dict, list[dict]]:
        """The lead's checks and alwaysRun; no provider runs and fallback does not apply."""
        final = self.lead_checks(members, checkout)
        # A guard is in every lead selection, one recorded before the binding named it included.
        catalogue = {check["id"]: check for check in self.binding.get("selection", {}).get("catalogue") or []}
        chosen = {check["id"] for check in final}
        missing = [name for name in self.binding.get("selection", {}).get("guards") or [] if name not in chosen]

        def add(name: str) -> None:
            if name in chosen:
                return
            chosen.add(name)
            for prerequisite in catalogue[name]["prerequisites"]:
                add(prerequisite)
            final.append(catalogue[name])

        for name in missing:
            add(name)
        if missing:
            self.note(f"added the binding's guards {', '.join(missing)} to the lead's selection, which did not name them")
        for check in self.binding["alwaysRun"]:
            final.append(check)
        problems = selection_errors(final, self.binding, check_cwd=checkout)
        if problems:
            raise Stop("selection_invalid", "the lead's check selection with alwaysRun: " + "; ".join(problems)[:800])
        ordered = order_checks(final) or final
        reasons = "; ".join(f"{member['subject']}: {member['reason']}" for member in members)
        self.note(f"checks selected by the lead, not the provider ({reasons})")
        selection = {
            "providers": [],
            "fallbackReasons": [],
            "widened": False,
            "uncovered": [],
            "checks": [check["id"] for check in ordered],
            "lead": {"members": [
                {"subject": member["subject"], "head": member["head"], "reason": member["reason"],
                 "recordedAt": member["recordedAt"], "checks": [check["id"] for check in member["checks"]]}
                for member in members
            ]},
        }
        return selection, ordered

    def select_by_provider(
        self, base_head: str, synced: str, changes: list[dict], checkout: Path, context: Context,
        subjects: list[str] | None = None,
    ) -> tuple[dict, list[dict]]:
        request = {"base": self.base, "baseHead": base_head, "head": synced, "changes": changes}
        providers = []
        selected: list[dict] = []
        widened = False
        uncovered: list[str] = []
        reasons: list[str] = []
        base_checkout = self.checkout(base_head, "provider", context=context.with_values(treeSha=self.tree(base_head)))
        runs = [("base", base_checkout)]
        settings = self.binding["provider"]
        inputs = settings["providerInputs"] if settings else []
        touched = [change for change in changes if matches_any(change["path"], inputs) or matches_any(change.get("oldPath", ""), inputs)]
        if touched:
            runs.append(("candidate", checkout))
        for source, where in runs:
            record, checks, more, missing = self.provider(source, where, request, context)
            providers.append(record)
            if record["outcome"] != "selected":
                reasons.append(f"provider_{record['outcome']}")
                continue
            widened = widened or more
            uncovered += missing
            # The base provider decides; the candidate's can only add to it.
            if source == "base" and changes and not checks:
                reasons.append("empty_selection")
            for check in checks:
                if check["id"] not in {item["id"] for item in selected}:
                    selected.append(check)
        refused = [record for record in providers if record["outcome"] == "failed"]
        if refused and self.binding.get("selection", {}).get("refusalStops"):
            self.refuse_selection(subjects or [], refused)
        if uncovered:
            reasons.append("uncovered")
        final = list(selected)
        for check in self.binding["alwaysRun"]:
            if check["id"] not in {item["id"] for item in final}:
                final.append(check)
        if reasons:
            widened = True
            for check in self.binding["fallback"]:
                if check["id"] not in {item["id"] for item in final}:
                    final.append(check)
        problems = selection_errors(final, self.binding, check_cwd=checkout)
        if problems:
            raise Stop("binding_invalid", "; ".join(problems))
        unknown = self.profile_errors(final)
        if unknown:
            raise Stop("profile_unknown", "; ".join(unknown))
        ordered = order_checks(final) or final
        selection = {
            "providers": providers,
            "fallbackReasons": sorted(set(reasons)),
            "widened": widened,
            "uncovered": sorted(set(uncovered)),
            "checks": [check["id"] for check in ordered],
        }
        return selection, ordered

    def refuse_selection(self, subjects: list[str], refused: list[dict]) -> None:
        """Under selection.refusalStops, a provider that exited non-zero stops the candidate before any check runs.

        Widening to fallback would run the slowest selection the binding has,
        the opposite of a budget the provider refused to exceed. Each row says
        so in checkSelection; the candidate stays unmerged until the lead's
        selection for its reviewed head is checked in place of the provider's.
        """
        detail = "; ".join(f"the {record['source']} provider {record['detail']}" for record in refused)[:800]

        def build(current: dict) -> tuple[dict, dict]:
            queue = [dict(item) for item in current["queue"]]
            for item in queue:
                if item["subject"] in subjects:
                    item["checkSelection"] = {"by": "provider", "outcome": "provider_refused", "detail": detail}
            return {"queue": queue}, {}

        self.write(build=build)
        raise Stop("provider_refused", f"{detail}; selection.refusalStops holds it until the lead selects its checks")

    def run_one(self, check: dict, checkout: Path, context: Context, ids: list[str] | None = None) -> Completed | None:
        """Run a check whole, or with ``ids`` only those tests, through its namedTests template, in the same
        environment and with the same limit, check_limit's. A check that runs sealed runs in a repository of its own
        instead of ``checkout``, where its report still ends up."""
        if self.seals(check):
            return self.run_sealed(check, checkout, context, ids)
        return self.run_in(check, checkout, context, ids)

    def run_in(self, check: dict, checkout: Path, context: Context, ids: list[str] | None) -> Completed | None:
        cwd = inside(checkout, check["cwd"])
        if cwd is None:
            return None
        argv = check["argv"] if ids is None else check["namedTests"]
        return self.run_declared(argv, cwd, context, self.limit_of(check, context),
                                 profile=self.profile_environment(check), ids=ids)

    def tell(self, **changes: object) -> None:
        """Write what changed to run-checks' progress file, when it keeps one."""
        if self.progress is not None:
            self.progress.write(**changes)

    def limit_of(self, check: dict, context: Context) -> int:
        """The limit a run of ``check`` in ``context`` takes, from check_limit with its scope's paths counted: a base
        re-run's context names the base's scope, so it counts the base's."""
        return check_limit(check, self.binding, scope_paths(context) if scoped(check) else 0)

    def run_claimed(self, check: dict, checkout: Path, context: Context,
                    ids: list[str] | None = None) -> Completed | None:
        """run-checks' run of one check, whole or with ``ids`` only those tests, inside a machine claim of its own,
        waiting while the machine is full unless run-checks was told --now or capped its wait; a capped wait that ends
        unadmitted raises ``machine.GaveUp``."""
        ledger = self.ledger()

        def enqueued(claim: machine.Claim) -> None:
            if not claim.admitted:
                self.tell(waiting={"check": check["id"], "slots": claim.record["slots"],
                                   "since": claim.record["enqueuedAt"]})

        claim = ledger.acquire("check", check["id"], label=check["id"], slots=1, repository=self._machine_repository,
                               now_why=self.now_why, wait_seconds=self.wait_seconds, enqueued=enqueued,
                               **self.claim_names)
        self.check_claim = claim
        try:
            if self.progress is not None:
                usual = ledger.estimate(self._machine_repository, "check", check["id"])["seconds"]
                self.tell(advanced=True, waiting=None, check={
                    "id": check["id"], "startedAt": now(), **({"usualSeconds": usual} if usual is not None else {})})
            completed = self.run_one(check, checkout, context, ids)
            if completed is not None and ids is None:
                self.record_cost(check, completed)
            return completed
        finally:
            self.check_claim = None
            claim.release()

    def host_facts(self, check: dict, checkout: Path, context: Context) -> dict:
        """The host a check runs on, as its run record says it: the system, release and machine, and the sha256 of
        each tool it names, links followed, or null for one that isn't found.

        The tools are the program of the check and of each prepare step, and the names the binding lists in
        reuse.tools, each found on the PATH the check gets; a program with a path is found where its step runs.
        A file's digest is kept for the runner's life, so a run digests each tool once.
        """
        env, _, _ = self.check_environment(self.profile_environment(check), context)
        cwd = inside(checkout, check["cwd"]) or checkout
        named = [(check["argv"][0], cwd), *((argv[0], checkout) for argv in self.binding["prepare"] if argv),
                 *((name, cwd) for name in self.binding.get("reuse", {}).get("tools", []))]
        tools: dict[str, str | None] = {}
        for name, where in named:
            if name not in tools and not PLACEHOLDER.match(name):
                tools[name] = self.tool_digest(name, env.get("PATH"), where)
        uname = platform.uname()
        return {"platform": f"{uname.system} {uname.release} {uname.machine}", "tools": tools}

    def tool_digest(self, name: str, path: str | None, cwd: Path) -> str | None:
        """The sha256 of the file a program name runs, links followed, or None when there is none."""
        if os.path.isabs(name):
            found: str | None = name
        elif "/" in name or "\\" in name:
            found = str(cwd / name)
        else:
            found = shutil.which(name, path=path)
        if found is None or not os.path.isfile(found):
            return None
        real = os.path.realpath(found)
        try:
            info = os.stat(real)
        except OSError:
            return None
        key = (real, info.st_size, info.st_mtime_ns)
        if key not in self._tool_digests:
            digest = hashlib.sha256()
            try:
                with open(real, "rb") as stream:
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(block)
            except OSError:
                return None
            self._tool_digests[key] = "sha256:" + digest.hexdigest()
        return self._tool_digests[key]

    def profile_environment(self, check: dict) -> dict[str, str]:
        return self.binding["profiles"].get(check.get("environmentProfile", ""), {"environment": {}})["environment"]

    def check_node(self, check: dict, checkout: Path, context: Context) -> str | None:
        """The Node a check runs: the first `node` on the PATH it gets, after the binding's and its profile's
        environment, which may put another first, asked in the folder the check ran in."""
        env, _, _ = self.check_environment(self.profile_environment(check), context)
        return node_on(env, inside(checkout, check["cwd"]) or checkout)

    def run_checks(
        self, subjects: list[str], checks: list[dict], checkout: Path, context: Context, result: Result,
        whole_run: bool = True, reused: dict[str, dict] | None = None, carried: dict[str, dict] | None = None,
    ) -> dict[str, str]:
        """Run the checks, and record each one the lane's evidence lets this run reuse instead.

        A check a base move carried keeps the record of its passed run before the move, and does not run. They start
        in ``start_order``: the binding's guards first, with what they need, then the longest by measured median. No
        other check starts while a guard is unfinished, and once one fails the rest are skipped, unrun.
        """
        reused = reused or {}
        carried = carried or {}
        self.ready_sealed(checks, checkout)
        # Under the slot, the turn's claim takes the slots these checks need, growing at once or shrinking.
        self.resize_turn(checks)
        outcomes: dict[str, str] = {}
        records = {check["id"]: {"id": check["id"], "state": "pending", **check_title(check)} for check in checks}
        history = self.history()["checks"]
        for check in checks:
            expected = delivery_state.median_seconds(history.get(check["id"], {}).get("seconds", []))
            if expected is not None:
                records[check["id"]]["expectedSeconds"] = expected
        passed: dict[str, int] = {}
        flaked: dict[str, int] = {}
        # What the candidate changes against the base head, read once a check fails.
        changed: list[str] | None = None
        began = time.monotonic()
        minimum = node_minimum()
        guarding, ordered = start_order(checks, (self.binding.get("selection") or {}).get("guards") or [], history)
        guard_failed: list[str] = []

        def show() -> None:
            self.write_progress(subjects, [records[check["id"]] for check in checks])

        def begin(check: dict) -> None:
            record = records[check["id"]]
            record.update(state="running", startedAt=now())
            for key in ("finishedAt", "failures", "found", "log", "known", "flake", "node", "nodeBelowMinimum", "environment",
                        "host", "limitSeconds", "slowestSeconds"):
                record.pop(key, None)
            # The limit it runs under, and its slowest passed run when that comes near it, are said before it ends.
            record["limitSeconds"] = self.limit_of(check, context)
            slowest = self.near_limit(check, record["limitSeconds"])
            if slowest is not None:
                record["slowestSeconds"] = slowest
            if check.get("report"):
                # No run reads a report another run left.
                check_failures.clear(checkout, check["cwd"], check["report"])

        def finish(check: dict, completed: Completed, ids: list[str] | None = None) -> dict:
            """Record one finished run of a check; a failed or timed-out run keeps its output and failing tests.

            A run of only ``ids`` reads its report whatever its exit, and passes only when that report shows each id
            ran and passed."""
            state = "timed_out" if completed.timed_out else "passed" if completed.returncode == 0 else "failed"
            # The turn claimed for every check: each one's cost is still kept under its own id.
            self.record_cost(check, completed)
            found = None
            if check.get("report") and (state != "passed" or ids is not None):
                self.seam("before_report_read", subjects[0])
                ended = next((subject for subject in subjects if self.ending(subject) is not None), None)
                if ended is not None:
                    # A run the supersede ended reads no report and journals nothing more.
                    self.stop_live()
                    concurrent.futures.wait(running)
                    raise self.superseded_stop(ended)
                found = check_failures.read(checkout, check["cwd"], check["report"])
                check_failures.clear(checkout, check["cwd"], check["report"])
            if ids is not None and state == "passed" and not self.shown(found, ids):
                state = "failed"
            record = records[check["id"]]
            record.update(state=state, finishedAt=now())
            node = node_fields(self.check_node(check, checkout, context), minimum)
            # The facts that decide whether another run of it would agree, as a run-checks record carries them.
            facts = {"environment": self.check_environment(self.profile_environment(check), context)[1],
                     "host": self.host_facts(check, checkout, context)}
            record.update(node, **facts)
            entry = {"id": check["id"], "state": state, "exitCode": completed.returncode,
                     "seconds": round(completed.seconds, 3), **node, **facts}
            if self.seals(check):
                record.update(sealed=True, definition=check_definition(check, self.binding))
                entry["sealed"] = True
            for key in ("failures", "found", "log"):
                record.pop(key, None)
            if state == "passed":
                if ids is None:
                    # Only a whole run says how long the check takes.
                    passed[check["id"]] = int(round(completed.seconds))
            else:
                if found is not None:
                    entry["found"] = record["found"] = found
                entry["failures"] = self.reported(found, self.failures(completed))
                if ids is not None and not entry["failures"]:
                    # Nothing failed by name, yet the run didn't show each id ran and passed.
                    entry["unshown"] = ids
                entry["log"] = self.save_log(check["id"], completed)
                record["failures"] = entry["failures"] or [{"id": name} for name in entry.get("unshown", [])]
                record["log"] = entry["log"]
            return entry

        limit = self.binding.get("parallelChecks", 1)
        pending = list(ordered)
        running: dict[concurrent.futures.Future, dict] = {}
        pool_type = concurrent.futures.ThreadPoolExecutor if limit > 1 else InlineExecutor
        with pool_type(max_workers=limit) as pool:
            while pending or running:
                # Start checks in order; the first one that cannot start yet holds back the rest.
                while pending:
                    check = pending[0]
                    if any(name not in outcomes for name in check["prerequisites"]):
                        break
                    outside = check["id"] not in guarding
                    if outside and any(name not in outcomes for name in guarding):
                        # Nothing else starts until every guard, and what it needs, has finished.
                        break
                    # Once a guard fails the run has ended: nothing else starts, another guard included.
                    # An excused check is still a failed one, yet it satisfies the checks that need it.
                    if guard_failed or any(outcomes[name] not in ("passed", "excused") for name in check["prerequisites"]):
                        pending.pop(0)
                        outcomes[check["id"]] = "skipped"
                        records[check["id"]]["state"] = "skipped"
                        result.checks.append({"id": check["id"], "state": "skipped", "exitCode": None, "seconds": 0})
                        show()
                        continue
                    if check["id"] in carried:
                        # Its run before the base move stands: the move changed nothing it reads.
                        pending.pop(0)
                        outcomes[check["id"]] = "passed"
                        records[check["id"]] = {**carried[check["id"]], "id": check["id"], "state": "passed"}
                        show()
                        continue
                    if check["id"] in reused:
                        # The tree is the one the lane checked and passed: its run stands, on the record.
                        # Nothing selected builds on it (see reusable), so no prerequisite waits on it.
                        pending.pop(0)
                        source = reused[check["id"]]
                        outcomes[check["id"]] = "reused"
                        records[check["id"]].pop("expectedSeconds", None)
                        # The row keeps the facts of the run it stands on, so a later carry compares them.
                        records[check["id"]].update(state="reused", reusedFrom=source["head"], **source["facts"])
                        result.checks.append({"id": check["id"], "state": "reused", "exitCode": None, "seconds": 0,
                                              "reusedFrom": {key: source[key] for key in ("subject", "head", "tree")},
                                              **({"sealed": True} if source["facts"].get("sealed") else {})})
                        for subject in subjects:
                            # A reuse the lead's grant allowed names the grant's decision as its cause.
                            self.journal("check.reused",
                                         subject,
                                         data={"check": check["id"], "head": source["head"], "from": source["subject"]},
                                         because=[source.get("decision"), source.get("stopped")])
                        show()
                        continue
                    alone = not check.get("parallelSafe") or limit == 1
                    if running and (alone or len(running) >= limit or any(
                        not item.get("parallelSafe") for item in running.values()
                    )):
                        break
                    pending.pop(0)
                    # Live state is written before the work starts, not after it.
                    begin(check)
                    show()
                    running[pool.submit(self.run_one, check, checkout, context)] = check
                    if alone:
                        break
                if not running:
                    continue
                done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
                ended = next((subject for subject in subjects if self.ending(subject) is not None), None)
                if ended is not None:
                    # The run won't merge and a new head replaces it: nothing more starts, retries or is journaled.
                    self.stop_live()
                    concurrent.futures.wait(running)
                    raise self.superseded_stop(ended)
                failing: list[dict] = []
                for future in done:
                    check = running.pop(future)
                    completed = future.result()
                    assert completed is not None
                    entry = finish(check, completed)
                    # Failures that are all known flakes the candidate doesn't touch let it through with no retry.
                    if entry["state"] == "failed" and changed is None:
                        changed = self.changed_paths_since(context.values.get("baseHead"), context.values.get("head"))
                    excused = (self.flaky_refs(check["id"], entry["failures"], entry.get("found"), checkout,
                                               context.values.get("baseHead"), changed or [])
                               if entry["state"] == "failed" else None)
                    refs = (self.flake_refs(check["id"], entry["failures"], context.values.get("baseHead"))
                            if entry["state"] == "failed" and excused is None else None)
                    flake = None if refs is None else ", ".join(refs)
                    known = (self.known_cover(check["id"], entry["state"], entry["failures"], entry.get("found"),
                                              context.values.get("baseHead"))
                             if flake is None and excused is None and entry["state"] == "failed" else None)
                    if flake is not None:
                        # Every failure is a declared flake: one retry, on the record, of only the failing tests
                        # where the check says how to run them and its report named every failure.
                        only = self.narrowed_ids(check, entry)
                        for subject in subjects:
                            # The failure retried is never journaled, so the retry names the run it belongs to.
                            self.journal("check.retried",
                                         subject, data={"check": check["id"], "failing": [failure["id"] for failure in entry["failures"]],
                                                        "flake": refs, "onBase": False, **({"only": only} if only else {})},
                                         because=[self.started.get(subject)])
                        flaked[check["id"]] = flaked.get(check["id"], 0) + 1
                        first = {"flake": flake, "failures": entry["failures"], "log": entry["log"],
                                 "exitCode": entry["exitCode"], **({"only": only} if only else {})}
                        begin(check)
                        show()
                        again = self.run_one(check, checkout, context, ids=only)
                        assert again is not None
                        ended = next((subject for subject in subjects if self.ending(subject) is not None), None)
                        if ended is not None:
                            # A retry the supersede stopped is no failure of the run: nothing more is recorded.
                            self.stop_live()
                            concurrent.futures.wait(running)
                            raise self.superseded_stop(ended)
                        entry = {**finish(check, again, only), "retried": first}
                    if known is not None or excused is not None:
                        # Every failure is one the base is known to have, or a known flake: the check stays failed,
                        # with the repair or the flakes' references on its row, and the run goes on as if it passed.
                        # No check.failed, so no wait wakes on it.
                        if known is not None:
                            entry["known"] = records[check["id"]]["known"] = known["repair"]
                        else:
                            entry["flake"] = records[check["id"]]["flake"] = excused
                        for subject in subjects:
                            # The declaring decision is its cause; a flake's, the run it belongs to.
                            self.journal("check.excused", subject,
                                         data={"check": check["id"], "tests": [failure["id"] for failure in entry["failures"]],
                                               **({"repair": known["repair"]} if known is not None else {"flake": excused}),
                                               "onBase": False},
                                         because=[known.get("decision") if known is not None else self.started.get(subject)])
                    outcomes[check["id"]] = "excused" if known is not None or excused is not None else entry["state"]
                    result.checks.append(entry)
                    if entry["state"] != "passed" and known is None and excused is None:
                        failing.append(entry)
                        if check["id"] in guarding:
                            guard_failed.append(check["id"])
                show()
                # Telling a failure from the base's own can take as long as the check, so the lead hears now, once
                # the row above says the same. A batch's culprit search only re-runs what its whole run already said.
                for entry in failing if whole_run else []:
                    found = entry.get("found")
                    # A read report says its failures in found, so failing never says them twice.
                    failures = [] if found is not None and "unread" not in found else [
                        failure["id"] for failure in entry.get("failures") or []]
                    for subject in subjects:
                        self.failed.setdefault(subject, {})[entry["id"]] = self.journal(
                            "check.failed", subject,
                            data={"check": entry["id"], "timedOut": entry["state"] == "timed_out",
                                  "failing": failures[:STOP_FAILURES], "more": max(0, len(failures) - STOP_FAILURES),
                                  "log": entry["log"], **({"found": found} if found is not None else {}),
                                  **({"unshown": entry["unshown"]} if entry.get("unshown") else {}),
                                  # A run stopped at its limit says which limit, and how long it ran to its stop.
                                  **({"limitSeconds": records[entry["id"]]["limitSeconds"], "seconds": entry["seconds"]}
                                     if entry["state"] == "timed_out" else {})},
                            because=[self.started.get(subject)])
        # A run that reused a check is not a whole run, so it does not shorten the run estimates.
        whole = checks and whole_run and not reused and not carried
        self.record_history(passed, flaked, int(round(time.monotonic() - began)) if whole else None)
        return outcomes

    def classify(self, subject: str, failed: list[dict], selected: list[dict], checkout: Path, base_head: str, changes: list[dict], context: Context, result: Result) -> None:
        """A failure is the base's own only when the base fails the same check unchanged.

        A diff-scoped check is re-run over the candidate's paths, and its failures the base has too are pre-existing.
        When every failed check is a diff check whose every failure is pre-existing, under the proceed policy, and
        nothing was skipped for want of one, it returns with the verdict journaled and no stop: the candidate goes on.
        Otherwise it stops, naming each diff check's new failures first and counting those already on the main line.
        """
        changed = {change["path"] for change in changes} | {change.get("oldPath") for change in changes}
        candidates = []
        root = checkout.resolve()
        for check in failed:
            cwd = inside(checkout, check["cwd"]) or root
            # The check's own directory is a path it names, as is every argv element that exists.
            named = [] if cwd == root else [cwd.relative_to(root).as_posix()]
            for element in check["argv"]:
                path = inside(cwd, element)
                if path is not None and path.exists() and path != cwd:
                    named.append(path.relative_to(checkout.resolve()).as_posix())
            unchanged = all(
                path not in changed and self.git("cat-file", "-e", f"{base_head}:{path}", check=False).returncode == 0
                for path in named
            )
            if unchanged:
                candidates.append(check)
        # A re-run another stop ended leaves nothing for this one to read.
        self.pre_existing.pop(subject, None)
        if candidates:
            self.rerun_on_base(subject, candidates, selected, base_head, context, absent=self.not_on_base(result),
                               changes=changes, result=result)
        found = self.pre_existing.pop(subject, {})
        pending = self.pending_verdicts.get(subject)
        if pending is not None and all(check["id"] in found and not found[check["id"]]["new"] for check in failed):
            pending["verdict_code"] = "pre_existing"
            skipped = any(entry["state"] == "skipped" for entry in result.checks)
            if not skipped and all(check.get("preExisting", "proceed") == "proceed" for check in failed):
                # Nothing it failed is new: the verdict is journaled now, as no stop will journal it.
                self.pending_verdicts.pop(subject)
                self.flush_judged(subject)
                self.end_rerun(subject, base_head, pending["began"], verdict_code="pre_existing",
                               results=pending["results"])
                self.stopping.pop(subject, None)
                return
        raise Stop("check_failed", "failing checks: " + "; ".join(
            self.failing_words(check["id"], result, checkout, found.get(check["id"])) for check in failed))

    def not_on_base(self, result: Result) -> set[str]:
        """The ids of the lead's checks the base's binding has no check of, which a base re-run doesn't run.

        Only a lead's selection can carry a check the base lacks, and only a base binding that keeps a catalogue
        says which lead checks it has: with none, or under a provider, whose checks are known only once it answers,
        every check is re-run as before. A lead's check never takes an alwaysRun or fallback id (lead_checks refuses
        it), so the catalogue alone says whether the base has it.
        """
        lead = (result.selection or {}).get("lead")
        catalogue = (self.binding.get("selection") or {}).get("catalogue") or []
        if not lead or not catalogue:
            return set()
        known = {check["id"] for check in catalogue}
        return {name for member in lead["members"] for name in member["checks"] if name not in known}

    def rerun_on_base(self, subject: str, candidates: list[dict], selected: list[dict], base_head: str, context: Context,
                      absent: set[str] = frozenset(), changes: list[dict] | None = None,
                      result: Result | None = None) -> None:
        """Re-run the failing checks on the base, on the record: the wait is written before it starts, and its verdict journaled.

        The candidate already failed, so the checking panel says it waits on the
        re-run, and the journal reads failure, re-run start, verdict, stop.
        Raises base_broken when a check also fails on the base. A re-run that was
        stopped, timed out or exited 75, or that the runner's own interruption
        ended, has no verdict and raises base_rerun_stopped instead (see
        rerun_stopped). A failed base run whose failures and the candidate's are
        both complete lists sharing no test is unrelated: the base's own, which
        break nothing, and the failure stays the candidate's. A check in
        ``absent``, which the base's binding doesn't have, is recorded as
        not_on_base and not run; with nothing else to run, no base checkout is made.

        A diff-scoped check runs over the paths of the candidate's ``changes``
        the base has, and never breaks the base: by its own measure the base's
        diff covers nothing. When its failures there and on the candidate, in
        ``result``, are both complete lists sharing an id, it is pre_existing,
        counting the new failures and those already on the main line.
        """
        began = time.monotonic()
        waiting = {"startedAt": now(), "checks": [check["id"] for check in candidates]}

        def begin(current: dict) -> tuple[dict, dict]:
            checking = current["meta"]["checking"]["now"]
            return ({}, {}) if checking is None else ({}, {"/meta/checking/now/baseRerun": waiting})

        self.write(build=begin)
        failures_seen = self.failed.get(subject, {})
        causes = [failures_seen[check["id"]] for check in candidates if check["id"] in failures_seen]
        self.rerun_started[subject] = self.journal(
            "base.rerun.started",
            subject,
            data={"checks": [check["id"] for check in candidates], "base": {"ref": self.base, "head": base_head}},
            because=causes or [self.started.get(subject)])
        # Each check's outcome on the base, as base.rerun.finished lists it.
        results: list[dict] = [{"check": check["id"], "result": "not_on_base"} for check in candidates
                               if check["id"] in absent]
        runnable = [check for check in candidates if check["id"] not in absent]
        broken: Stop | None = None
        stopped: str | None = None
        try:
            if runnable:
                base_checkout = self.checkout(base_head, "base-rerun",
                                              context=context.with_values(treeSha=self.tree(base_head)))
                base_context = context.with_values(head=base_head, treeSha=self.tree(base_head))
                if any(scoped(check) for check in runnable):
                    base_context = self.scope_context(base_context, changes or [], base_head, "base-rerun")
            by_id = {check["id"]: check for check in selected}
            for check in runnable:
                if self.ending(subject) is not None:
                    break
                if not self.base_prerequisites_pass(check, by_id, base_checkout, base_context):
                    # The check cannot be judged on the base; the failure stays the candidate's.
                    results.append({"check": check["id"], "result": "not_judged"})
                    continue
                if check.get("report"):
                    check_failures.clear(base_checkout, check["cwd"], check["report"])
                # The base's own scope sets its limit, as the candidate's sets the candidate's.
                limit = self.limit_of(check, base_context)
                completed = self.run_one(check, base_checkout, base_context)
                if self.ending(subject) is not None:
                    break
                # A re-run that could not start says nothing about the base.
                if not started_run(completed):
                    results.append({"check": check["id"], "result": "not_started"})
                    continue
                failures, log, found = self.rerun_outcome(check, base_checkout, completed)
                if stopped_run(completed):
                    self.record_rerun(subject, check["id"], failures, log, limit=limit)
                    stopped = f"{stopped_words(check['id'], completed)} (log {log})"
                    break
                deferred = no_verdict_words(check["id"], completed)
                if deferred is not None:
                    self.record_rerun(subject, check["id"], failures, log, limit=limit)
                    stopped = f"{deferred} (log {log})"
                    break
                retried = False
                # Failures that are all known flakes read as the base passing, with no retry: the base changes nothing.
                excused = (self.flaky_refs(check["id"], failures, found, base_checkout, base_head, [])
                           if failed_run(completed) and not completed.timed_out else None)
                refs = (self.flake_refs(check["id"], failures, base_head)
                        if failed_run(completed) and not completed.timed_out and excused is None else None)
                flake = None if refs is None else ", ".join(refs)
                if flake is not None:
                    # As on the candidate: a failure made only of declared flakes is retried once, on the record.
                    self.journal("check.retried", subject,
                                 data={"check": check["id"], "failing": [failure["id"] for failure in failures],
                                       "flake": refs, "onBase": True},
                                 because=[failures_seen.get(check["id"], self.rerun_started[subject])])
                    self.record_history({}, {check["id"]: 1}, None)
                    if check.get("report"):
                        check_failures.clear(base_checkout, check["cwd"], check["report"])
                    completed = self.run_one(check, base_checkout, base_context)
                    retried = True
                    if self.ending(subject) is not None:
                        break
                    if not started_run(completed):
                        self.record_rerun(subject, check["id"], failures, log, limit=limit)
                        results.append({"check": check["id"], "result": "not_started", "retried": True, "log": log})
                        continue
                    failures, log, found = self.rerun_outcome(check, base_checkout, completed)
                    if stopped_run(completed):
                        self.record_rerun(subject, check["id"], failures, log, limit=limit)
                        stopped = f"{stopped_words(check['id'], completed)} on its flake retry (log {log})"
                        break
                    deferred = no_verdict_words(check["id"], completed)
                    if deferred is not None:
                        self.record_rerun(subject, check["id"], failures, log, limit=limit)
                        stopped = f"{deferred} on its flake retry (log {log})"
                        break
                # A base run whose every failure is declared known reads as the base passing: the failure stays the
                # candidate's, and the queue stays free.
                known = (self.known_cover(check["id"], "failed", failures, found, base_head)
                         if failed_run(completed) and not completed.timed_out and excused is None else None)
                if known is not None or excused is not None:
                    self.journal("check.excused", subject,
                                 data={"check": check["id"], "tests": [failure["id"] for failure in failures],
                                       **({"repair": known["repair"]} if known is not None else {"flake": excused}),
                                       "onBase": True},
                                 because=[known.get("decision") if known is not None
                                          else failures_seen.get(check["id"], self.rerun_started[subject])])
                outcome = ("known" if known is not None or excused is not None
                           else "failed" if failed_run(completed) else "passed")
                counts: dict = {}
                already: list[str] = []
                if scoped(check) and outcome == "failed":
                    theirs = self.candidate_ids(check["id"], result)
                    ours = check_failures.complete_ids(failures, found, completed.timed_out)
                    already = [name for name in theirs or [] if name in (ours or [])]
                    if theirs is not None and ours is not None and already:
                        outcome = "pre_existing"
                        new = [name for name in theirs if name not in already]
                        counts = {"new": len(new), "preExisting": len(already)}
                        self.pre_existing.setdefault(subject, {})[check["id"]] = {"new": new, "already": already}
                    else:
                        already = []
                elif outcome == "failed":
                    theirs = self.candidate_ids(check["id"], result)
                    ours = check_failures.complete_ids(failures, found, completed.timed_out)
                    if theirs is not None and ours is not None and not set(theirs) & set(ours):
                        # The base fails only tests the candidate didn't: those are the base's own, and the candidate's
                        # failure stays its own. A base broken in them fails them for the next candidate too.
                        outcome = "unrelated"
                # A diff check's base failure is over the candidate's scope, so it says nothing of the base at large:
                # no verdict joins baseReruns for it.
                self.record_rerun(subject, check["id"], failures, log, limit=limit,
                                  verdict=None if scoped(check) else
                                  ("failed" if failed_run(completed) else "passed", base_head),
                                  already=already)
                results.append({"check": check["id"], "result": outcome, **counts,
                                **({"retried": True} if retried else {}), "log": log})
                if outcome == "failed" and not scoped(check):
                    named = failure_words(check["id"], [failure["id"] for failure in failures], log)
                    broken = Stop("base_broken", f"{named} also fails on {self.base} at {base_head}; it could also be "
                                                 "cross-talk with another run on the same machine (a shared port, "
                                                 "file or service), so confirm on a quiet machine"
                                  + (f"; {self.sealed_said[base_checkout, check['id']]}"
                                     if (base_checkout, check["id"]) in self.sealed_said else ""))
                    break
        except KeyboardInterrupt:
            # The runner itself was stopped mid-re-run, which says nothing of the base either: the candidate's row is
            # settled here, since the interruption ends the turn before any stop is.
            with contextlib.suppress(Exception):
                stop = self.rerun_stopped(subject, base_head, began, "the runner was interrupted")
                self.stopped(Result("check", subject), stop, subject)
            raise
        except BaseException:
            self.end_rerun(subject, base_head, began, verdict_code="no_verdict", results=results)
            raise
        if self.ending(subject) is not None:
            # Ended by a new hand-off or the lead's broken base: no verdict, and the old head is not queued again.
            entry = self.ended[subject]
            self.end_rerun(subject, base_head, began, kind="base.rerun.stopped", head=self.checked[subject],
                           why=f"check.superseded (entry {entry['id']}) ended it, for entry {entry['data']['by']}")
            raise self.superseded_stop(subject)
        if stopped is not None:
            self.flush_judged(subject)
            raise self.rerun_stopped(subject, base_head, began, stopped)
        # The verdict is journaled with the stop it leads to, in one write that re-reads the row (see stopped), or by
        # classify when every failure was already on the main line. Not on the base when no check was judged there
        # and one wasn't the base's to run. A known failure there is judged: it reads as the base passing.
        judged = any(result["result"] in ("passed", "failed", "known", "pre_existing", "unrelated") for result in results)
        lacking = any(result["result"] == "not_on_base" for result in results)
        verdict_code = ("base_broken" if broken is not None else "not_on_base" if lacking and not judged
                        else "candidate_failed")
        self.pending_verdicts[subject] = {"base_head": base_head, "began": began, "results": results,
                                          "verdict_code": verdict_code}
        if broken is not None:
            raise broken

    def rerun_stopped(self, subject: str, base_head: str, began: float, why: str) -> Stop:
        """A base re-run stopped before its verdict: journal base.rerun.stopped, record no verdict, and say what follows.

        The stop says nothing of the base, so the queue stays free and the candidate goes back to queued, to be
        checked again without the lead, once for each pair of its head and the base head. A second stop at the same
        pair stops the candidate as base_rerun_stopped, which the lead's wait wakes on as candidate.stopped.
        """
        head = ""
        with contextlib.suppress(Stop, delivery_state.StateError):
            head = self.item(subject)["head"] or ""
        pair = f"{subject} at {head or 'an unknown head'}, {self.base} at {base_head}"
        again = bool(head) and any(
            entry["kind"] == "base.rerun.stopped" and entry.get("subject") == subject
            and entry["data"].get("head") == head and entry["data"]["base"]["head"] == base_head
            for entry in delivery_state.read_journal(self.state_directory)
        )
        self.end_rerun(subject, base_head, began, kind="base.rerun.stopped", why=why, head=head)
        if again:
            return Stop("base_rerun_stopped", f"the base re-run was stopped again at the same heads, {pair} ({why}); "
                                              "the lead finds what stopped it")
        return Stop("base_rerun_stopped", f"the base re-run was stopped before its verdict ({why}), which says nothing "
                                          f"of the base; {subject} is queued again, to be checked once more at {pair}",
                    requeued=True)

    @staticmethod
    def candidate_ids(check_id: str, result: Result | None) -> list[str] | None:
        """The candidate's failure ids of a check, from its last run in ``result``, or None when its list isn't
        complete."""
        entry = next((item for item in reversed(result.checks) if item["id"] == check_id), None) if result else None
        if entry is None:
            return None
        return check_failures.complete_ids(entry.get("failures") or [], entry.get("found"), entry["state"] == "timed_out")

    def rerun_outcome(self, check: dict, checkout: Path, completed: Completed) -> tuple[list[dict], str, dict | None]:
        """A base re-run's failing tests, from its declared report when it reads, else as the binding's failure pattern
        finds them, its kept log, and what its report found, which says whether the list is complete. The row's
        re-run facts keep their shape: no found is recorded there."""
        failures = self.failures(completed) if failed_run(completed) else []
        found = None
        if failed_run(completed) and check.get("report"):
            found = check_failures.read(checkout, check["cwd"], check["report"])
            check_failures.clear(checkout, check["cwd"], check["report"])
            failures = self.reported(found, failures)
        return failures, self.save_log(f"{check['id']}.base-rerun", completed), found

    def record_rerun(self, subject: str, check_id: str, failures: list[dict], log: str,
                     verdict: tuple[str, str] | None = None, already: list[str] | None = None,
                     limit: int | None = None) -> None:
        """Put a base re-run's failing tests, log and ``limit`` on the candidate's queue row, beside its own run's, and,
        for a diff check, ``already``: the candidate's failures the main line fails too, counted and the first named.

        A judged re-run also joins the record's baseReruns with its verdict and the base head it checked out,
        which outlive the row's checks, so select can warn of a selected check the base fails at that head.
        """
        rerun = {**({"failures": [failure["id"] for failure in failures]} if failures else {}), "log": log,
                 **({"limitSeconds": limit} if limit is not None else {})}

        if verdict is not None and subject in self.checked:
            # A lone candidate's verdict joins baseReruns in the write that stops it (see stopped and rerun_verdict).
            self.pending_judged.setdefault(subject, []).append(
                {"check": check_id, "baseHead": verdict[1], "result": verdict[0], "subject": subject, "recordedAt": now()})
            verdict = None

        def build(current: dict) -> tuple[dict, dict] | None:
            if self.overtaken(current, subject):
                return None
            queue = [dict(item) for item in current["queue"]]
            pre = {"preExisting": {"count": len(already), "ids": already[:STOP_FAILURES]}} if already else {}
            for item in queue:
                if item["subject"] == subject:
                    item["checks"] = [{**row, "baseRerun": rerun, **pre} if row["id"] == check_id else row
                                      for row in item["checks"]]
            if verdict is None:
                return {"queue": queue}, {}
            entry = {"check": check_id, "baseHead": verdict[1], "result": verdict[0], "subject": subject,
                     "recordedAt": now()}
            kept = [*(current["meta"].get("baseReruns") or []), entry][-delivery_state.BASE_RERUNS_KEPT:]
            return {"queue": queue}, {"/meta/baseReruns": kept}

        with contextlib.suppress(Stop, delivery_state.StateError):
            self.write(build=build)

    def flush_judged(self, subject: str) -> None:
        """Record the checks a re-run judged before it was stopped, as their own runs did before any stop."""
        judged = self.pending_judged.pop(subject, [])
        if not judged:
            return

        def build(current: dict) -> tuple[dict, dict] | None:
            if self.overtaken(current, subject):
                return None
            kept = [*(current["meta"].get("baseReruns") or []), *judged][-delivery_state.BASE_RERUNS_KEPT:]
            return {}, {"/meta/baseReruns": kept}

        with contextlib.suppress(Stop, delivery_state.StateError):
            self.write(build=build)

    def rerun_verdict(self, subject: str, pending: dict) -> Callable[[dict], dict]:
        """The assignments that record a lone candidate's judged re-run in baseReruns, made in the stop's own write."""
        judged = self.pending_judged.pop(subject, [])

        def assignments(current: dict) -> dict:
            if not judged:
                return {}
            kept = [*(current["meta"].get("baseReruns") or []), *judged][-delivery_state.BASE_RERUNS_KEPT:]
            return {"/meta/baseReruns": kept}

        return assignments

    def end_rerun(self, subject: str, base_head: str, began: float, kind: str = "base.rerun.finished", *,
                  verdict_code: str = "no_verdict", results: list[dict] | None = None, why: str = "",
                  head: str = "") -> None:
        """Journal the base re-run's verdict, or its stop, and how long the candidate waited on it, and end the waiting state.

        A verdict of base_broken is kept for the break it declares to name.
        """

        def build(current: dict) -> tuple[dict, dict]:
            checking = current["meta"]["checking"]["now"]
            if checking is None or "baseRerun" not in checking:
                return {}, {}
            return {}, {"/meta/checking/now": {key: value for key, value in checking.items() if key != "baseRerun"}}

        with contextlib.suppress(Stop, delivery_state.StateError):
            self.write(build=build)
        seconds = int(round(time.monotonic() - began))
        base = {"ref": self.base, "head": base_head}
        if kind == "base.rerun.stopped":
            data = {"base": base, "seconds": seconds, "why": why, **({"head": head} if head else {})}
        else:
            data = {"base": base, "seconds": seconds, "verdict": verdict_code, "results": list(results or [])}
        number = self.journal(kind, subject,
                              data=data, because=[self.rerun_started.get(subject)])
        if kind == "base.rerun.finished" and verdict_code == "base_broken":
            self.verdicts[subject] = (number, base_head)

    @staticmethod
    def failure_text(check_id: str, result: Result, pre: dict | None = None) -> str:
        """A failed check as a stop names it: its failing tests and its log. A diff check its base re-run found
        failing where the candidate does, ``pre``, names its new failures first and counts the rest."""
        entry = next((item for item in reversed(result.checks) if item["id"] == check_id), {})
        if entry.get("unshown"):
            shown = ", ".join(entry["unshown"][:STOP_FAILURES])
            return f"{check_id} (its retry of only {shown} didn't show they ran and passed; log {entry.get('log')})"
        if pre is not None:
            return failure_words(check_id, [*pre["new"], *pre["already"]], entry.get("log"), len(pre["already"]))
        return failure_words(check_id, [failure["id"] for failure in entry.get("failures") or []], entry.get("log"))

    def base_prerequisites_pass(self, check: dict, by_id: dict[str, dict], checkout: Path, context: Context) -> bool:
        """Run a check's prerequisites, in order, on the base re-run checkout. A sealed check whose list can't run at the
        base has nothing to be judged by there."""
        if self.seals(check):
            try:
                self.listed(check, self.commits[checkout])
            except Stop:
                return False
        needed: list[str] = []

        def collect(name: str) -> None:
            for prerequisite in by_id[name]["prerequisites"]:
                if prerequisite not in needed:
                    collect(prerequisite)
                    needed.append(prerequisite)

        collect(check["id"])
        for name in needed:
            completed = self.run_one(by_id[name], checkout, context)
            if completed is None or completed.timed_out or completed.returncode != 0:
                return False
        return True

    # -- sealed runs -------------------------------------------------------

    def catalogue(self) -> dict[str, dict]:
        return {check["id"]: check for check in (self.binding.get("selection") or {}).get("catalogue") or []}

    def listed_now(self, checks: list[dict]) -> list[dict]:
        """A recorded selection's checks with each one that lists its files, there or in the catalogue, as the
        catalogue has it now: the base's binding gives the list, so extending it there reaches a candidate already
        selected, and a change to such a check is a change of its definition. One the catalogue no longer has keeps no
        list, and runs whole."""
        catalogue = self.catalogue()
        now_listed = []
        for check in checks:
            current = catalogue.get(check["id"])
            if "files" in check or "files" in (current or {}):
                check = current or {key: value for key, value in check.items() if key != "files"}
            now_listed.append(copy.deepcopy(check))
        return now_listed

    def seals(self, check: dict) -> bool:
        """Whether this runner runs ``check`` sealed: with only the files it lists."""
        return self.sealing and "files" in check

    def sealed_stands(self, row: dict, moved: list[str]) -> bool:
        """Whether a sealed row's pass may stand over a base move: its definition, so its list, is still the check's,
        and no moved path matches the list. A row that names no definition never stands."""
        check = self.catalogue().get(row["id"])
        return (check is not None and self.seals(check) and row.get("definition") == check_definition(check, self.binding)
                and not listed_reasons(check["files"], moved))

    def held(self, commit: str) -> list[tuple[str, str, str]]:
        """Everything ``commit`` holds: each file's mode, object and path."""
        if commit not in self._held:
            entries = []
            for line in self.git("ls-tree", "-r", "-z", "--full-tree", commit).stdout.split("\0"):
                facts, _, path = line.partition("\t")
                if path:
                    mode, _, name = facts.split(" ")
                    entries.append((mode, name, path))
            self._held[commit] = entries
        return self._held[commit]

    def listed(self, check: dict, commit: str) -> list[tuple[str, str, str]]:
        """What ``commit`` holds of the files ``check`` lists. Refused when that is nothing, or holds a submodule."""
        key = (commit, check["id"])
        if key not in self._listed:
            patterns = [pattern_regex(pattern) for pattern in check["files"]]
            found = [entry for entry in self.held(commit) if any(pattern.match(entry[2]) for pattern in patterns)]
            if not found:
                raise Stop("selection_invalid", f"{check['id']} lists its files, and {commit} holds none of them: "
                                                f"{', '.join(check['files'])}")
            submodules = [path for mode, _, path in found if mode == "160000"]
            if submodules:
                raise Stop("selection_invalid", f"{check['id']} lists {', '.join(submodules)}, a submodule, whose files "
                                                "the repository doesn't hold; fix: narrow the pattern", submodules)
            self._listed[key] = found
        return self._listed[key]

    def ready_sealed(self, checks: list[dict], checkout: Path) -> None:
        """Before a run that seals a check: clear the folders ended runs left, and refuse a list that can't run."""
        sealed = [check for check in checks if self.seals(check)]
        if not sealed:
            return
        for folder in self.sealed_parent().glob(f"{SEALED_PREFIX}*"):
            if sealed_folder_left(folder):
                shutil.rmtree(folder, ignore_errors=True)
        for check in sealed:
            self.listed(check, self.commits[checkout])

    @staticmethod
    def sealed_parent() -> Path:
        """Where sealed folders go: the system's temporary folder, refused inside a checkout, whose files a tool that
        searches its parent folders would find."""
        parent = Path(tempfile.gettempdir()).resolve()
        above = checkout_above(parent)
        if above is not None:
            raise Stop("binding_invalid", f"a check that lists its files runs under the temporary folder {parent}, which "
                                          f"is inside the checkout {above}: its files would be found; fix: set TMPDIR "
                                          "to a folder outside every checkout")
        return parent

    @contextlib.contextmanager
    def sealed_repository(self, entries: list[tuple[str, str, str]]) -> Iterator[Path]:
        """A new repository with one commit holding just ``entries``, as git checks them out, removed on leaving.

        Their objects are packed and copied, never shared, so no command there can show any other file."""
        folder = Path(tempfile.mkdtemp(prefix=SEALED_PREFIX, dir=self.sealed_parent()))
        try:
            (folder / SUITE_OWNER).write_text(json.dumps({"pid": os.getpid(), "pidStarted": process_started(os.getpid())}),
                                              encoding="utf-8")
            root = folder / "checkout"
            kind = self.git("rev-parse", "--show-object-format").stdout.strip()
            self.git("init", "--quiet", "--template=", f"--object-format={kind}", "--initial-branch=sealed", str(root))
            self.git("pack-objects", "--quiet", str(root / ".git" / "objects" / "pack" / "pack"),
                     stdin="".join(f"{name}\n" for _, name, _ in entries))
            self.git("update-index", "-z", "--index-info", cwd=root,
                     stdin="".join(f"{mode} {name}\t{path}\0" for mode, name, path in entries))
            tree = self.git("write-tree", cwd=root).stdout.strip()
            commit = self.git("commit-tree", tree, "-m", "The files a check lists", cwd=root).stdout.strip()
            self.git("reset", "--quiet", "--hard", commit, cwd=root)
            yield root
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def run_sealed(self, check: dict, checkout: Path, context: Context, ids: list[str] | None) -> Completed:
        """Run ``check`` in a repository of its own that holds only the files it lists, as ``checkout``'s commit has
        them, prepared by the binding's steps there. The check's report is copied to ``checkout``, where every reader
        looks.

        A failing prepare step fails the check: its inputs are the list's to name. A failed run's output says that it
        held only the listed files, and which others it may have wanted. A run that changed a tracked file stops as
        one does in ``checkout``; one a signal ended is only half done, and says nothing by it."""
        entries = self.listed(check, self.commits[checkout])
        with self.sealed_repository(entries) as root:
            completed = self.run_prepared(check, root, checkout, context, ids)
            if failed_run(completed) and not stopped_run(completed):
                self.say_sealed(check, checkout, context, root, completed)
            if not stopped_run(completed):
                status = self.git("status", "--porcelain=v1", "-z", "--untracked-files=no", cwd=root, check=False)
                changed = sorted(entry[3:] for entry in status.stdout.split("\0") if entry)
                if changed or status.returncode != 0:
                    raise Stop("dirty_checkout", f"{check['id']} changed "
                               + ("tracked files" if changed else "git's own files") + " in the repository it ran in, "
                               "which holds only the files it lists", changed)
            return completed

    def run_prepared(self, check: dict, root: Path, checkout: Path, context: Context, ids: list[str] | None) -> Completed:
        """The prepare steps and then the check in a sealed repository: the first that fails, or the check's own run.

        One whose program is a file the list leaves out exits 127, as a shell has it: a verdict on the list. One whose
        program the commit doesn't hold either could not start, as in ``checkout``."""
        commit = self.commits[checkout]
        outside = {path for _, _, path in self.held(commit)} - {path for _, _, path in self.listed(check, commit)}

        def left_out(completed: Completed, program: str, cwd: str) -> None:
            if (not started_run(completed) and "/" in program
                    and posixpath.normpath(posixpath.join(cwd, program)) in outside):
                completed.returncode = 127

        for argv in self.binding["prepare"]:
            completed = self.run_declared(argv, root, context, self.binding["checkTimeoutSeconds"])
            left_out(completed, argv[0], ".")
            if completed.returncode != 0:
                completed.stderr += (f"\nmerge-queue: prepare {argv[0]} {'timed out' if completed.timed_out else 'failed'}"
                                     f", so {check['id']} didn't start\n")
                return completed
        cwd = inside(root, check["cwd"])
        if cwd is None or not cwd.is_dir():
            return Completed(1, "", f"{check['id']} runs in {check['cwd']}, where it lists no file\n", False, 0.0)
        if check.get("report"):
            # No run reads a report the commit holds or a prepare step left, as none does in a checkout.
            check_failures.clear(root, check["cwd"], check["report"])
        completed = self.run_in(check, root, context, ids)
        assert completed is not None
        if check.get("report"):
            # Only here, once the check itself ran: a run that ended before it has no report.
            self.copy_report(check, root, checkout)
        left_out(completed, (check["argv"] if ids is None else check["namedTests"])[0], check["cwd"])
        return completed

    def copy_report(self, check: dict, root: Path, checkout: Path) -> None:
        """Put the report a sealed run wrote where the same run in ``checkout`` would have; one that can't be read there
        is left out, and reads as not written."""
        check_failures.clear(checkout, check["cwd"], check["report"])
        with contextlib.suppress(check_failures.Unread, OSError):
            source, said = check_failures._located(root, check["cwd"], check["report"])
            data = check_failures._open_bounded(source, said)
            target = Path(check_failures._located(checkout, check["cwd"], check["report"])[0])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def say_sealed(self, check: dict, checkout: Path, context: Context, root: Path, completed: Completed) -> None:
        """Say, at the end of a failed sealed run's output and for its stop, that it held only the listed files, each
        path its output names that the commit holds and the list doesn't, and each file outside the list that the
        candidate adds or changes and the check's readers name."""
        commit = self.commits[checkout]
        listed = {path for _, _, path in self.listed(check, commit)}
        outside = {path for _, _, path in self.held(commit)} - listed
        named = named_paths(f"{completed.stdout}\n{completed.stderr}", outside, check["cwd"], root)
        read = [pattern for entry in (self.binding.get("selection") or {}).get("readers") or []
                if check["id"] in entry["checks"] for pattern in entry["paths"]]
        since = context.values.get("baseHead") or self.sealed_since
        changed = sorted(path for path in self.changed_paths_since(since, commit)
                         if path in outside and matches_any(path, read)) if read else []

        def words(most: int | None) -> str:
            def names(paths: list[str]) -> str:
                rest = len(paths) - len(paths[:most])
                return ", ".join(paths[:most]) + (f" and {rest} more" if rest else "")

            return (f"{check['id']} ran with only the files it lists, {len(listed)} of {len(listed) + len(outside)}."
                    + (f" Its output names {names(named)}, which its list leaves out." if named else "")
                    + (f" The candidate adds or changes {names(changed)}, which its readers name and its list leaves out."
                       if changed else "")
                    + " If it needs a file it doesn't list, add the file to its files in the base's binding.")

        completed.stderr += f"\nmerge-queue: {words(None)}\n"
        self.sealed_said[checkout, check["id"]] = words(STOP_FAILURES)

    def failing_words(self, check_id: str, result: Result, checkout: Path, pre: dict | None = None) -> str:
        """``failure_text``, and for a sealed run in ``checkout`` what it said of its list."""
        said = self.sealed_said.get((checkout, check_id))
        return self.failure_text(check_id, result, pre) + (f"; {said}" if said else "")

    # -- merge -------------------------------------------------------------

    def merge(self, subject: str, result: Result, batch_synced: str | None = None, handed: str | None = None) -> None:
        """Merge a checked candidate; a batch passes the synced head it built from the checked tree instead, and the
        head its member's branch was at.

        The lane's branch moves to the synced head only here, just before ``ready``, and moves back to the handed head
        when ``ready``, the review gate or ``merge`` refuses.
        """
        item = self.item(subject)
        handed = handed or item["head"]
        synced = batch_synced or item["syncedHead"]
        if batch_synced is None and (synced is None or item["stage"] != "checked"):
            raise Stop("not_synced", f"{subject} has not passed its checks at a synced head")
        base_head = self.load()
        result.base, result.baseHead, result.syncedHead = self.base, base_head, synced
        context = self.context(subject, base_head)
        anchor = self.checkout(base_head, "merge", prepare=False)
        self.seam("before_merge", subject)
        branch, head = self.resolve(subject, context, anchor)
        result.head = head
        resumed = head != handed
        if resumed and (head != synced or not self.conditional):
            raise Stop("candidate_moved", f"{subject} moved from its handed head {handed} to {head}")
        if self.fetch_queued(subject) != synced:
            raise Stop("candidate_moved", f"{self.queue_ref(subject)} is no longer at {subject}'s checked head {synced}")
        base_head = self.fetch(self.base, "base")
        result.baseHead = base_head
        # The candidate was checked with the base its synced head contains. Any
        # base commit the synced head lacks went unchecked with this candidate.
        if self.git("merge-base", "--is-ancestor", base_head, synced, check=False).returncode != 0:
            raise Stop("base_moved", f"{self.base} moved to {base_head}, which {subject}'s checked head does not contain")
        self.check_regions(item, anchor, base_head, synced)
        self.merging.add(subject)
        self.set_item(subject, stage="merging")
        if getattr(self, "slot_lock", None) is not None:
            delivery_state.slot_doing(self.slot_lock, {"what": "merge", "subject": subject})
        resolving = context
        context = context.with_values(
            branch=branch, head=synced, expectedHead=synced, baseHead=base_head, treeSha=self.tree(synced), handed=handed,
            checkMode="single" if batch_synced is None else "batch",
        )
        timeout = self.binding["checkTimeoutSeconds"]
        # A clean sync carries the review the lead accepted: the gate checks it is still current at the handed head,
        # before the branch moves, and the synced head needs no review of its own.
        carried = self.carries(handed, base_head)
        if carried:
            self.review_gate(subject, handed, anchor, context.with_values(head=handed, expectedHead=handed,
                                                                          treeSha=self.tree(handed)))
            self.journal("review.gate.carried", subject,
                         data={"from": handed, "to": synced, "base": {"ref": self.base, "head": base_head}})
        # The forge merges a branch and a review gate reads the branch's head, so the branch holds the synced head now.
        conditional = self.conditional_step("move", context, resume_only=resumed)
        if resumed and conditional is None:
            raise Stop("candidate_moved", f"{subject} moved from its handed head {handed} to {head}")
        moved = conditional or self.move_branch(branch, handed, synced)
        if moved.returncode != 0:
            if self.remote_ref(f"refs/heads/{branch}") != handed:
                raise Stop("candidate_moved",
                           f"{branch} moved off {handed} before the queue could move it; nothing was pushed")
            said, kept = self.refusal("push", moved)
            raise Stop("push_refused", f"pushing {branch} failed: {said}; {kept}")
        try:
            self.await_candidate(subject, resolving, anchor, handed, synced)
            self.seam("after_branch_moved", subject)
            readied = self.forge_step("ready", self.binding["ready"], anchor, context, timeout)
            if readied.returncode != 0:
                said, kept = self.refusal("ready", readied)
                raise Stop("ready_refused", f"ready refused {subject}: {said}; {kept}")
            if not carried:
                self.review_gate(subject, synced, anchor, context)

            def landed() -> bool:
                moved_to = self.fetch(self.base, "base")
                return moved_to != base_head and self.landed_beside(moved_to, base_head, synced) is not None

            merging = self.forge_step("merge", self.binding["merge"], anchor, context, timeout, landed=landed)
            # A 75 returned is a merge the forge made though it answered 75 (see landed).
            if merging.returncode not in (0, machine.EX_TEMPFAIL) or merging.timed_out:
                # Why it refused, from the command itself: its whole output in a log, a bounded and scrubbed tail here.
                said, kept = self.refusal("merge", merging)
                raise Stop("merge_refused", f"merge refused {subject} at {synced}: {said}; {kept}")
        except BaseException as error:
            # Only the queue's own synced commit is dropped: a branch pushed to since is left alone, and the stop says so.
            left = synced if conditional else self.move_back(branch, synced, handed)
            if isinstance(error, Stop):
                error.left_on_branch = left
            raise
        merged = self.fetch(self.base, "base")
        result.mergedHead = merged
        # A commit that landed on the base beside the merge, from outside the queue, is no break: the post-merge
        # full run checks the combination at the new head.
        beside = self.landed_beside(merged, base_head, synced)
        if beside is None:
            raise Stop("merged_unverified", f"{self.base} at {merged} is not {synced}'s tree on top of {base_head}")
        # Read before the row is finished: its checks say which known failures the landing passed.
        landed = {row["id"]: row for row in item.get("checks") or []}
        # The commit the story landed as, whichever strategy the forge used: a squash leaves the synced head off the base.
        self.finish_item(subject, "merged", fields={"landedSha": merged})
        # A known failure moves only from the head the merge landed on: beside a move, the one declared at the moved
        # base's head, while one at the head the candidate was checked on lapses, as on any base move.
        onto = beside[-1] if beside else base_head
        self.write(build=lambda current: (self.known_after_landing(current, onto, merged, landed),
                                          {"/meta/baseHead": merged}))
        self.journal("candidate.merged", subject, data={"head": synced, **({"beside": beside} if beside else {})})
        ref = self.queue_ref(subject)
        if self.git("push", "--quiet", f"--force-with-lease={ref}:{synced}", self.remote, f":{ref}",
                    check=False).returncode != 0:
            self.note(f"{ref} could not be deleted on {self.remote} after {subject} merged")
        journal = delivery_state.read_journal(self.state_directory)
        if item.get("repair") and delivery_state.base_awaits_repair(journal):
            # The named repair landed: the base is repaired, which clears the mark and puts back what the break stopped.
            # It answers every break since the last repair, so each setback they make closes here.
            self.journal("base.repaired", subject,
                         data={"source": "queue", "head": merged, "repair": subject},
                         answers=[entry["id"] for entry in breaks_since_repair(journal)])
        result.outcome = "merged"

    def carries(self, handed: str, base_head: str) -> bool:
        """Whether the review at the handed head carries to its sync onto ``base_head``: the binding's gate allows a
        clean-sync carry, and the handed head merges with that base conflicting nowhere, regenerable paths included.
        Recomputed at merge time; the synced head already passed compare_with_review."""
        gate = self.binding.get("reviewGate")
        if gate is None or gate.get("carry") != "clean-sync":
            return False
        return self.git("merge-tree", "--write-tree", "--no-messages", handed, base_head,
                        check=False).returncode == 0

    def review_step(self, subject: str, head: str, state: str) -> None:
        """Show the review gate on the checking panel as a step, "review at <head>", with its start, and its finish once
        it has one. A lone candidate's merge has no panel of its own, so the step makes one."""
        label, stamp = f"review at {head[:7]}", now()

        def build(current: dict) -> tuple[dict, dict]:
            checking = current["meta"]["checking"]["now"]
            if state == "running":
                step = {"label": label, "state": state, "startedAt": stamp}
                if checking is None:
                    return {}, {"/meta/checking/now": {"subject": subject, "title": self.item(subject)["title"],
                                                       "startedAt": stamp, "steps": [step]}}
                steps = [row for row in checking["steps"] if row["label"] != label] + [step]
            elif checking is None:
                return {}, {}
            else:
                steps = [{**row, "state": state, "finishedAt": stamp} if row["label"] == label else row
                         for row in checking["steps"]]
            return {}, {"/meta/checking/now/steps": steps}

        with contextlib.suppress(Stop, delivery_state.StateError):
            self.write(build=build)

    def review_gate(self, subject: str, head: str, anchor: Path, context: Context) -> None:
        """Merge only with a review current at ``head``, when the binding declares a gate that says so: the synced
        head, or the handed head when the review carries across a clean sync. The checking panel shows the step."""
        gate = self.binding.get("reviewGate")
        if gate is None:
            return
        self.review_step(subject, head, "running")
        began = self.clock()
        try:
            completed = self.forge_step("review-gate", gate["argv"], anchor, context,
                                        gate.get("timeoutSeconds", self.binding["checkTimeoutSeconds"]))
        except BaseException:
            self.review_step(subject, head, "failed")
            raise
        passed = not completed.timed_out and completed.returncode == 0
        self.review_step(subject, head, "passed" if passed else "timed_out" if completed.timed_out else "failed")
        if not passed:
            # Its output may carry whatever the forge printed, secrets included: it stays in a log, as a failed check's does.
            log = self.save_log("review-gate", completed)
            if completed.returncode == REVIEW_PENDING and not completed.timed_out:
                raise Stop("review_not_current",
                           f"the review of {head} didn't arrive within {self.clock() - began:.0f}s: {subject} has no "
                           f"current review at {head}; its output is in {log} under the state directory")
            how = "timed out" if completed.timed_out else f"exited {completed.returncode}"
            raise Stop("review_not_current", f"the review gate {how}: {subject} has no current review at {head}; "
                                             f"its output is in {log} under the state directory")

    # -- batch -------------------------------------------------------------

    def build_batch(self, members: list[str], base_head: str, results: dict[str, Result]) -> list[Member]:
        """Merge each member into one tree, in order, and record the commit and tree after each.

        Each member goes through the same steps a sync runs, on the tree the
        batch has built so far. A member that stops drops out of the batch and
        the rest continue.
        """
        # Prepare runs once, in the checkout of the base the batch starts from.
        checkout = self.checkout(base_head, "batch", context=self.context(None, base_head).with_values(
            branch=self.base, head=base_head, expectedHead=base_head, treeSha=self.tree(base_head)))
        # Each member resolves from the base, as a sync does, never from the tree built so far.
        anchor = self.checkout(base_head, "batch-anchor", prepare=False)
        inputs = {entry["id"]: entry for entry in self.binding["leadInputs"]}
        built: list[Member] = []
        accumulated = base_head
        for subject in members:
            result = results[subject]
            result.base, result.baseHead = self.base, base_head
            try:
                item = self.item(subject)
                if item["stage"] == "merged":
                    raise Stop("already_merged", f"{subject} is already merged")
                branch, head = self.resolve(subject, self.context(subject, base_head), anchor)
                context = self.context(subject, accumulated)
                result.head = head
                if head not in (item["head"], item["syncedHead"]):
                    raise Stop("candidate_moved", f"{subject} is at {head}, not the reviewed or last synced head")
                tip = self.fetch(branch, "candidate")
                if tip != head:
                    raise Stop("candidate_moved", f"{branch} moved to {tip} after {subject} resolved to {head}")
                unknown = [name for name in item["leadInputs"] if name not in inputs]
                if unknown:
                    raise Stop("binding_invalid", f"the binding declares no lead input {unknown}")
                context = context.with_values(branch=branch, head=head)
                self.check_shared_outputs(item, checkout, accumulated, head, context)
                self.merge_in(checkout, head, accumulated, "--ours", f"Merge {branch} into the batch",
                              against="the batch built so far", context=context)
                declared = self.declared_paths(item)
                self.settle(subject, item, checkout, context, inputs, declared, f"Regenerate after adding {branch} to the batch")
                self.compare_with_review(checkout, item["head"], accumulated, declared)
                self.check_regions(item, checkout, accumulated, self.rev("HEAD", cwd=checkout))
            except Stop as stop:
                # The tree goes back to what the batch had built before this member.
                self.git("merge", "--abort", cwd=checkout, check=False)
                self.git("reset", "--quiet", "--hard", accumulated, cwd=checkout)
                self.git("clean", "--quiet", "-fd", cwd=checkout)
                stop.detail = f"dropped from the batch: {stop.detail}"
                self.stopped(result, stop, subject)
                continue
            accumulated = self.rev("HEAD", cwd=checkout)
            built.append(Member(subject, item, branch, head, accumulated, self.tree(accumulated)))
        return built

    def check_tree(
        self, members: list[Member], base_head: str, result: Result, what: str, whole_run: bool = True,
    ) -> Probe:
        """Select and run the checks for the tree the batch built up to its last member.

        Returns the failed checks, the selected checks, the checkout, the changes, the result and what it reused
        from members' stopped runs.
        """
        subjects = [member.subject for member in members]
        commit = members[-1].commit
        names = ", ".join(subjects)
        self.checking(subjects[0], f"{what} of {len(subjects)}: {names}", [{"label": "selecting checks", "state": "running"}])
        context = self.context(subjects[0], base_head).with_values(
            branch=members[-1].branch, head=commit, expectedHead=commit, treeSha=self.tree(commit))
        checkout = self.checkout(commit, "batch-check", context=context)
        self.assert_clean(checkout, "a fresh checkout of the batch")
        changes = self.changes(base_head, commit)
        selection, checks = self.select(subjects[0], base_head, commit, changes, checkout, context, subjects=subjects)
        context = self.scope_context(context, changes, commit, "batch-check")
        result.selection = selection
        if not checks and changes:
            raise Stop("no_checks", "nothing would check this batch's changes")
        self.write_progress(subjects, [{"id": check["id"], "state": "pending", **check_title(check)} for check in checks])
        # A member's evidence counts only when the combined tree is the tree it checked.
        reused = self.reusable([(member.subject, member.item) for member in members], checks, members[-1].tree,
                               checkout, context, exact=True)
        # Each member's item is as the batch read it, before its stoppedRun was dropped.
        again = self.stopped_reuse([(member.subject, member.item) for member in members],
                                   [check for check in checks if check["id"] not in reused], checks, members[-1].tree,
                                   base_head, checkout, context)
        outcomes = self.run_checks(subjects, checks, checkout, context, result, whole_run=whole_run,
                                   reused={**reused, **again})
        self.assert_clean(checkout, "the checkout after the batch's checks")
        failed = [check for check in checks if outcomes[check["id"]] in ("failed", "timed_out")]
        return Probe(failed, checks, checkout, changes, result, again)

    def culprit(self, built: list[Member], base_head: str, whole: Probe) -> tuple[int, Probe, Probe | None]:
        """Find the first member whose prefix of the batch fails.

        Returns its position, the failing prefix's probe, and the probe of the
        passing prefix just before it, or None when the culprit is the first
        member. The whole batch is known to fail, so it is not checked again.
        """
        search = self.binding.get("batch", {}).get("culpritSearch", "bisect")
        tested: dict[int, Probe] = {len(built): whole}

        def fails(count: int) -> bool:
            result = Result("batch", built[count - 1].subject)
            tested[count] = self.check_tree(built[:count], base_head, result, "Finding the failing member, prefix",
                                            whole_run=False)
            return bool(tested[count].failed)

        if search == "serial":
            found = next((count for count in range(1, len(built)) if fails(count)), len(built))
        else:
            passing, failing = 0, len(built)
            while failing - passing > 1:
                middle = (passing + failing) // 2
                if fails(middle):
                    failing = middle
                else:
                    passing = middle
            found = failing
        return found, tested[found], tested.get(found - 1)

    def land(self, member: Member, previous_tree: str, result: Result) -> None:
        """Land one member with exactly the tree the batch recorded for it."""
        self.seam("before_batch_landing", member.subject)
        base_now = self.fetch(self.base, "base")
        if self.tree(base_now) != previous_tree:
            raise Stop(
                "batch_tree_mismatch",
                f"{self.base} at {base_now} is not the tree the batch recorded before {member.subject}; nothing more lands",
            )
        # The synced head carries the checked tree itself, on top of the base as it now is.
        synced = self.git(
            "commit-tree", member.tree, "-p", member.head, "-p", base_now,
            "-m", f"Merge {self.base} into {member.branch}",
        ).stdout.strip()
        self.check_regions(self.item(member.subject), self.repository, base_now, synced)
        self.push(synced, member.subject)
        result.syncedHead = synced
        # Never "checked": only the whole batch was checked, so a run killed here
        # must not leave this tree mergeable on its own. It stays "checking"
        # until the merge moves it on, and the next run stops it.
        self.set_item(member.subject, syncedHead=synced)
        self.merge(member.subject, result, batch_synced=synced, handed=member.head)

    def batch_round(self, members: list[str], results: list[Result]) -> list[str]:
        """Build, check once and land one batch. Returns the members left for another round.

        Every member not left for another round ends this round with exactly
        one result document.
        """
        documents = {subject: Result("batch", subject) for subject in members}
        landed: list[str] = []
        carried: list[str] = []
        self.notes = []

        def requeue(subjects: list[str], why: Stop, queue_stopped: bool = False) -> None:
            """Send members back to queued, each with a result and a journal entry saying why nothing of it landed.

            The entry ends the member's check in the record, so it does not read
            as still being checked until a later run checks it again.
            """
            for subject in subjects:
                if documents[subject].stop is not None:
                    continue
                detail = f"{subject} did not land and is queued again: {why.reason}: {why.detail}"
                with contextlib.suppress(Stop, delivery_state.StateError):
                    self.set_item(subject, stage="queued", checks=[])
                with contextlib.suppress(Stop, delivery_state.StateError, OSError):
                    self.journal("candidate.stopped", subject,
                                 data={"reason": why.reason, "detail": detail, "requeued": True},
                                 because=self.cause(why, subject))
                documents[subject].stop = {
                    "reason": why.reason, "detail": detail,
                    "paths": [], "queueStopped": queue_stopped or why.reason in QUEUE_STOPPING,
                }

        try:
            base_head = self.load()
            self.start()
            built = self.build_batch(members, base_head, documents)
            if len(built) < 2:
                carried = [member.subject for member in built]
                return carried
            subjects = [member.subject for member in built]
            for subject in subjects:
                self.set_item(subject, stage="checking", checks=[], drop=("stoppedRun",))
            for subject in subjects:
                self.started[subject] = self.journal("check.started", subject,
                                                     data={"batch": subjects})
                self.failed[subject] = {}
            shared = Result("batch", None)
            whole = self.check_tree(built, base_head, shared, "Batch")
            keep, later, record = built, [], shared
            if whole.failed:
                found, failing, passing = self.culprit(built, base_head, whole)
                culprit = built[found - 1]
                stop = Stop(
                    "check_failed",
                    f"culprit of the batch: "
                    f"{'; '.join(self.failing_words(check['id'], failing.result, failing.checkout) for check in failing.failed)} "
                    f"first fail when {culprit.subject} joins",
                )
                alone = False
                if found == 1:
                    # Alone on the base, the usual rule tells the base's own failures apart.
                    try:
                        self.classify(culprit.subject, failing.failed, failing.checks, failing.checkout, base_head, failing.changes,
                                      self.context(culprit.subject, base_head), failing.result)
                        # Every failure of its prefix run was already on the main line: it lands alone, from that
                        # run's record, and the rest go back to queued.
                        alone = True
                    except Stop as classified:
                        if classified.reason in ("base_broken", "base_rerun_stopped"):
                            stop = classified
                if alone:
                    self.journal("check.finished", culprit.subject,
                                 data={"batch": subjects}, because=[self.started.get(culprit.subject)])
                    keep, later, record = [culprit], built[1:], failing.result
                else:
                    documents[culprit.subject].selection = failing.result.selection
                    documents[culprit.subject].checks = failing.result.checks
                    # A failed check keeps the passes of the culprit's failing prefix run, at that run's tree.
                    self.stopping[culprit.subject] = self.batch_record(culprit, culprit, base_head, failing)
                    self.stopped(documents[culprit.subject], stop, culprit.subject)
                    if stop.reason in QUEUE_STOPPING:
                        requeue([member.subject for member in built[found:]], stop)
                        return []
                    keep, later = built[:found - 1], built[found:]
                    record = passing.result if passing is not None else shared
                for member in later:
                    # Put back after a failed check, each keeps the whole batch run's passes, at the whole batch's tree.
                    with contextlib.suppress(Stop, delivery_state.StateError):
                        self.set_item(member.subject, stage="queued", checks=[],
                                      stoppedRun=self.batch_record(member, built[-1], base_head, whole))
            else:
                for subject in subjects:
                    self.journal("check.finished", subject,
                                 data={"batch": subjects}, because=[self.started.get(subject)])
            previous = self.tree(base_head)
            for member in keep:
                document = documents[member.subject]
                document.selection, document.checks = record.selection, list(record.checks)
                try:
                    self.land(member, previous, document)
                except Exception as error:  # noqa: BLE001 - a partial landing stops the queue however it ends
                    stop = error if isinstance(error, Stop) else Stop(
                        "runner_error", f"{type(error).__name__}: {error}"[:800])
                    # A member whose tree no longer fits is put back below, so its stop leaves it in the queue.
                    self.stopped(document, stop, member.subject, requeued=stop.reason == "batch_tree_mismatch")
                    if landed:
                        # The base now holds a tree that may not have been checked on its own.
                        document.notes.append(
                            f"{self.base} holds the tree the batch built up to {landed[-1]}, which may not have been "
                            f"checked on its own; run the full health check before anything else merges",
                        )
                        document.stop["queueStopped"] = True
                        with contextlib.suppress(Stop, delivery_state.StateError, OSError):
                            self.last_break = self.journal(
                                "base.broken", member.subject,
                                data={"source": "queue", "reason": stop.reason,
                                      "detail": f"{self.base} holds the batch's tree up to {landed[-1]}",
                                      "after": landed[-1]})
                    if stop.reason == "batch_tree_mismatch":
                        # Nothing of it landed; it is batched again once the base is confirmed.
                        with contextlib.suppress(Stop, delivery_state.StateError):
                            self.write(build=_put_back(member.subject))
                    requeue([other.subject for other in keep[keep.index(member) + 1:]] +
                            [other.subject for other in later], stop, queue_stopped=bool(landed))
                    return []
                landed.append(member.subject)
                previous = member.tree
            carried = [member.subject for member in later]
            return carried
        except Exception as error:  # noqa: BLE001 - every run ends with a result document
            stop = error if isinstance(error, Stop) else Stop("runner_error", f"{type(error).__name__}: {error}"[:800])
            for subject in members:
                if subject not in landed and documents[subject].stop is None:
                    self.stopped(documents[subject], stop, subject)
            return []
        finally:
            self.remove_checkouts()
            for subject in members:
                document = documents[subject]
                document.hooksBypassed = self.hooks_bypassed
                document.notes.extend(note for note in self.notes if note not in document.notes)
                with contextlib.suppress(Exception):
                    self.finish_checking(subject)
            # A member left for another round reports there, not here.
            results.extend(documents[subject] for subject in members if subject not in carried)

    def batch(self, subjects: list[str]) -> list[Result]:
        if len(subjects) < 2 or len(set(subjects)) != len(subjects):
            result = Result("batch", subjects[0] if subjects else None)
            self.stopped(result, Stop("binding_invalid", "a batch needs two or more different candidates"), None)
            return [result]
        results: list[Result] = []
        members = list(subjects)
        while members:
            if len(members) == 1:
                self._run_one(members[0], results)
                break
            members = self.batch_round(members, results)
        return results

    # -- release -----------------------------------------------------------

    def release(self, ref: str, approved_by: str | None, result: Result) -> None:
        base_head = self.load()
        result.base, result.baseHead = self.base, base_head
        if ref.startswith("-") or not re.fullmatch(r"[0-9A-Za-z._/@{}^~-]+", ref):
            raise Stop("ref_invalid", f"not a usable ref: {ref}")
        resolved = self.git("rev-parse", "--verify", "-q", "--end-of-options", f"{ref}^{{commit}}", check=False).stdout.strip()
        if not resolved:
            raise Stop("ref_invalid", f"{ref} does not name a commit")
        if self.git("merge-base", "--is-ancestor", resolved, base_head, check=False).returncode != 0:
            raise Stop("ref_not_on_base", f"{ref} is not {self.base} or one of its ancestors")
        targets = self.binding["release"]
        needing = [target["id"] for target in targets if target["requiresApproval"]]
        if needing and not approved_by:
            raise Stop("approval_required", f"targets {needing} need --approved-by")
        result.release = {"ref": ref, "commit": resolved, "targets": []}
        started = self.journal("release.started", data={"head": resolved})
        context = self.context(None, base_head).with_values(ref=resolved, head=resolved)
        checkout = self.checkout(resolved, "release", context=context.with_values(treeSha=self.tree(resolved)))
        context = context.with_values(treeSha=self.tree(resolved))
        stopped = False
        for target in targets:
            if stopped:
                result.release["targets"].append({"id": target["id"], "state": "skipped", "exitCode": None, "approvedBy": None})
                continue
            timeout = target.get("timeoutSeconds", self.binding["checkTimeoutCeiling"])
            completed = self.run_argv(target["argv"], checkout, context, timeout)
            state = "timed_out" if completed.timed_out else "passed" if completed.returncode == 0 else "failed"
            result.release["targets"].append({
                "id": target["id"], "state": state, "exitCode": completed.returncode,
                "approvedBy": approved_by if target["requiresApproval"] else None,
            })
            if state != "passed" and target["stopsOnFailure"]:
                stopped = True
        if stopped:
            failed = [target["id"] for target in result.release["targets"] if target["state"] in ("failed", "timed_out")]
            self.journal("release.finished", data={"head": resolved, "failedAt": failed[-1]}, because=[started])
            raise Stop("release_failed", f"release target {failed[-1]} failed")
        self.write(assignments={"/meta/releasedHead": resolved})
        self.journal("release.finished", data={"head": resolved}, because=[started])
        result.outcome = "released"

    # -- driving -----------------------------------------------------------

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        lock = self.state_directory / delivery_state.QUEUE_LOCK
        try:
            with delivery_state.file_lock(lock, timeout=self.lock_wait):
                yield
        except delivery_state.StateError as error:
            if error.code == "lock_timeout":
                raise Stop("queue_locked", "another runner holds the queue") from None
            raise

    def invoke(self, subcommand: str, subject: str | None, step: Callable[[Result], None]) -> Result:
        result = Result(subcommand, subject)
        self.notes = []
        try:
            step(result)
        except Stop as stop:
            self.stopped(result, stop, subject)
        except Exception as error:  # noqa: BLE001 - every run ends with a result document
            self.stopped(result, Stop("runner_error", f"{type(error).__name__}: {error}"[:800]), subject)
        finally:
            result.hooksBypassed = self.hooks_bypassed
            self.remove_checkouts()
            with contextlib.suppress(Exception):
                if subject is not None and result.outcome != "refused":
                    self.finish_checking(subject)
            if subject is not None:
                self.checked.pop(subject, None)
                self.ended.pop(subject, None)
                self.pending_verdicts.pop(subject, None)
                self.pending_judged.pop(subject, None)
                self.pre_existing.pop(subject, None)
            result.notes.extend(note for note in self.notes if note not in result.notes)
        return result

    def stopped(self, result: Result, stop: Stop, subject: str | None, requeued: bool = False) -> None:
        """Settle a stop on the record. ``requeued`` says the caller puts the piece back in the queue after it."""
        queue_stopped = stop.reason in QUEUE_STOPPING
        result.stop = {"reason": stop.reason, "detail": stop.detail, "paths": stop.paths, "queueStopped": queue_stopped}
        refused = stop.reason in REFUSALS
        result.outcome = "refused" if refused else "stopped"
        # Only a failed check keeps the run's passes for a re-queue: a supersede, a broken base or any other stop keeps
        # nothing.
        kept = self.stopping.pop(subject, None) if subject is not None else None
        if stop.reason == "queue_locked":
            return
        with contextlib.suppress(Stop, delivery_state.StateError):
            if subject is not None and self.item(subject).get("repair") and stop.reason not in REFUSALS:
                # The named repair did not land, so the base still waits on it, and the stop says so.
                stop.detail += f"; {subject} is the base's named repair, so the base still awaits repair"
                result.stop["detail"] = stop.detail
        if stop.requeued:
            # Nothing was at fault: the candidate is queued again, and no broken base is journaled. A pause says its
            # cause, so the views show the candidate waiting on the forge or the base rather than stopped.
            if subject is not None:
                with contextlib.suppress(Stop, delivery_state.StateError):
                    self.write(build=_put_back(subject))
                if stop.reason in PAUSES:
                    with contextlib.suppress(Stop, delivery_state.StateError, OSError):
                        self.journal("candidate.stopped", subject,
                                     data={"reason": stop.reason, "detail": stop.detail, "requeued": True,
                                           **({"leftOnBranch": stop.left_on_branch} if stop.left_on_branch else {})},
                                     because=self.cause(stop, subject))
            return
        pending = self.pending_verdicts.pop(subject, None) if subject is not None else None
        with contextlib.suppress(Stop, delivery_state.StateError):
            # A refusal leaves the queue as it was, but never a stage mid-step.
            in_progress = subject is not None and self.item(subject)["stage"] in ("syncing", "checking", "merging")
            wrote = True
            if subject is not None and (not refused or in_progress):
                # The re-run's verdict, its base.rerun.finished and this stop go in one write that re-reads the row:
                # a run a new hand-off or the lead's broken base ended since writes and journals nothing more.
                wrote = self.finish_item(subject, "stopped", stop.reason,
                                         before=lambda: self.seam("before_stop_write", subject),
                                         also=self.rerun_verdict(subject, pending) if pending else None,
                                         fields={"stoppedRun": kept} if kept and stop.reason == "check_failed" else None)
            elif subject is not None:
                wrote = not self.overtaken(self.state(), subject)
            if not wrote:
                return
            if pending:
                self.end_rerun(subject, pending["base_head"], pending["began"], verdict_code=pending["verdict_code"],
                               results=pending["results"])
            if queue_stopped:
                # Every stop that stops the queue leaves the base to confirm by hand; serve waits for base.repaired.
                # A break a re-run declared names its verdict and the base head it failed at; any other names no cause.
                # One that finds a break already standing at the same head names it too: both are one setback.
                verdict = self.verdicts.get(subject) if stop.reason == "base_broken" and subject is not None else None
                self.last_break = self.journal(
                    "base.broken", subject,
                    data={"source": "queue", "reason": stop.reason, "detail": stop.detail,
                          **({"head": verdict[1]} if verdict else {})},
                    because=[verdict[0], *self.standing_breaks(verdict[1])] if verdict else [])
            if subject is not None and stop.reason == "provider_refused":
                self.journal("selection.refused", subject,
                             data={"detail": stop.detail})
            if subject is not None:
                # A refusal that left the piece where it stood leaves it in the queue.
                stage = self.item(subject)["stage"]
                self.journal("candidate.stopped", subject,
                             data={"reason": stop.reason, "detail": stop.detail,
                                   **({"requeued": True} if requeued or stage not in ("stopped", "merged") else {}),
                                   **({"leftOnBranch": stop.left_on_branch} if stop.left_on_branch else {})},
                             because=self.cause(stop, subject))

    def prepared(self, subcommand: str, subject: str | None, step: Callable[[Result], None]) -> Result:
        def guarded(result: Result) -> None:
            base_head = self.load()
            key = self._loaded_key
            self.start()
            # The step's own load takes this one while the record is unchanged. A release loads again: it pushes
            # nothing, so a base that moved during start() would not be caught later.
            if subcommand != "release":
                self._prepared_load = (base_head, key)
            try:
                step(result)
            finally:
                self._prepared_load = None
        return self.invoke(subcommand, subject, guarded)

    def recover(self) -> None:
        """Take the queue lock just to clear what a killed run left; a lock another runner holds is left alone."""
        try:
            with self.locked():
                with contextlib.suppress(delivery_state.StateError, OSError):
                    self.recover_interrupted()
        except Stop:
            pass
        finally:
            shutil.rmtree(self._bootstrap_hooks, ignore_errors=True)

    @contextlib.contextmanager
    def slot(self, doing: dict | None = None) -> Iterator[None]:
        """Hold the base's merge slot, which every delivery's queue and lead commands on this machine share, for the
        whole command, saying in its files what for (``doing``); held past the wait, the command attempts nothing, as
        when another runner holds the queue."""
        wait = self.slot_wait
        if wait is None:
            wait = 0.0
            # The binding as this checkout last fetched it: fetching now would race a peer's fetch outside the slot.
            for ref in (f"{PRIVATE_REF}/base", f"refs/remotes/{self.remote}/{self.base}"):
                shown = self.git("show", f"{ref}:{BINDING_PATH}", check=False)
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    wait = float(json.loads(shown.stdout)["checkTimeoutSeconds"])
                    break
        delivery = self.state_directory.name
        with contextlib.suppress(delivery_state.StateError, OSError, KeyError):
            delivery = delivery_state.read_state(self.state_directory)["meta"]["headline"]
        try:
            delivery_state.merge_slot_path(self.repository, self.base)
        except delivery_state.StateError as error:
            if error.code != "slot_unavailable":
                raise
            # Not a checkout, so the command can move no base: it refuses on its own, as before, with no slot.
            yield
            return
        try:
            with delivery_state.merge_slot(self.repository, self.base, delivery=delivery, timeout=wait,
                                           after_merge=self.after_merge, doing=doing) as lock:
                self.slot_lock = lock
                try:
                    # A claim made or grown while this process holds the slot is admitted at once.
                    with machine.holding_slot():
                        yield
                finally:
                    self.slot_lock = None
        except delivery_state.StateError as error:
            if error.code == "slot_held":
                raise Stop("queue_locked", f"{error}; nothing was attempted, and serve tries again") from None
            raise

    def run_command(self, subcommand: str, subjects: list[str], approved_by: str | None = None,
                    after: Callable[[list[Result]], None] | None = None) -> list[Result]:
        # A turn claims its machine slots first, waiting while the machine is full, and never while it holds the merge
        # slot. Serve passes the claim it keeps across a retry; a turn that claimed for itself releases it here.
        owned = None
        if self.turn_claim is None and subcommand in TURN_COMMANDS and subjects:
            owned = self.turn_claim = self.claim_turn(subjects)
        try:
            return self._run_command(subcommand, subjects, approved_by, after)
        finally:
            if owned is not None:
                owned.release()
                self.turn_claim = None

    def _run_command(self, subcommand: str, subjects: list[str], approved_by: str | None = None,
                     after: Callable[[list[Result]], None] | None = None) -> list[Result]:
        try:
            with self.slot(slot_doing(subcommand, subjects)), self.locked():
                # Under the lock, so a queue handed on between serve's passes takes no turn here.
                require_queue(self.state_directory)
                # A state that cannot be read or written is reported by the subcommand itself, as before.
                with contextlib.suppress(delivery_state.StateError, OSError):
                    self.recover_interrupted()
                results = self._run_locked(subcommand, subjects, approved_by)
                if after is not None:
                    # The turn's own writes after its results, still under the lock: a queue handover waits for them.
                    after(results)
                return results
        except Stop as stop:
            result = Result(subcommand, subjects[0] if subjects and subcommand != "release" else None)
            self.stopped(result, stop, None)
            return [result]
        finally:
            shutil.rmtree(self._bootstrap_hooks, ignore_errors=True)

    def _run_locked(self, subcommand: str, subjects: list[str], approved_by: str | None) -> list[Result]:
        if subcommand == "release":
            return [self.prepared("release", None, lambda result: self.release(subjects[0], approved_by, result))]
        if subcommand == "batch":
            return self.batch(subjects)
        steps = {"sync": self.sync, "check": self.check, "merge": self.merge}
        if subcommand in steps:
            return [self.prepared(subcommand, subjects[0], lambda result: steps[subcommand](subjects[0], result))]
        results: list[Result] = []
        for subject in subjects:
            outcome = self._run_one(subject, results)
            if outcome != "merged":
                break
        return results

    def _run_one(self, subject: str, results: list[Result]) -> str:
        """Sync, check and merge one candidate; a base that moves once is re-synced.

        A move after the checks passed that carries at least one of them to the new base (see carry_plan) is re-synced
        too, running only what it doesn't carry, and doesn't spend that one retry. A re-sync begun for a carry that the
        check then carried nothing of spends it after all, so a candidate the base keeps moving under still stops.
        """
        retries = 1
        carried: dict | None = None

        def spent(name: str, step: Callable[[str, Result], None]) -> Callable[[str, Result], None]:
            """The step, with a base move it meets once the re-sync is spent turned into a pause: the candidate goes
            back to the queue rather than stopping. Decided here, before prepared settles the stop."""
            def run(subject: str, result: Result) -> None:
                try:
                    step(subject, result)
                except Stop as stop:
                    if stop.reason != "base_moved" or stop.requeued or retries > 0:
                        raise
                    plan = None
                    with contextlib.suppress(Stop, RuntimeError, delivery_state.StateError):
                        plan = self.carry_plan(subject) if name == "merge" else None
                    if plan:
                        raise
                    paused = Stop("base_moved", f"{stop.detail}; it moved again after the re-sync, so the candidate is "
                                                "queued again", stop.paths, requeued=True)
                    paused.left_on_branch = stop.left_on_branch
                    raise paused from stop
            return run

        while True:
            for name, step in (("sync", self.sync), ("check", self.check), ("merge", self.merge)):
                if name == "check" and carried:
                    step = functools.partial(self.check, carried=carried)
                step = spent(name, step)
                self.carried_now = []
                result = self.prepared(name, subject, lambda result, step=step: step(subject, result))
                results.append(result)
                if name == "check" and carried and result.outcome == "checked" and not self.carried_now:
                    retries -= 1
                if result.outcome == "stopped" or result.outcome == "refused":
                    if result.stop and result.stop["reason"] == "base_moved":
                        # A plan that can't be made carries nothing: the move spends the retry as before.
                        carried = None
                        with contextlib.suppress(Stop, RuntimeError, delivery_state.StateError):
                            carried = self.carry_plan(subject) if name == "merge" else None
                        if name == "merge" and carried and retries >= 0:
                            break
                        carried = None
                        if retries > 0:
                            retries -= 1
                            break
                    return "stopped"
            else:
                return "merged"


# ---------------------------------------------------------------------------
# Command line


def write_result(state_directory: Path, result: Result) -> dict:
    document = result.document()
    errors = validate(document, load_schema("merge-queue-result/1"))
    if errors:
        raise RuntimeError("the runner built an invalid result: " + "; ".join(errors))
    directory = state_directory / "results"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = document["finishedAt"].replace(":", "").replace("-", "").replace(".", "")
    # A result about no candidate is named for what it covers: a release, or serve's setup.
    about = document["candidate"] or ("release" if document["subcommand"] == "release" else "setup")
    name = f"{stamp}-{document['subcommand']}-{re.sub(r'[^A-Za-z0-9_.-]', '_', about)}.json"
    # UTF-8 bytes with "\n" line endings on every platform.
    (directory / name).write_bytes(delivery_state.dumps(document).encode("utf-8"))
    return document


def ascii_json(value: object) -> bytes:
    """JSON for stdout: ASCII-only, so no console code page can fail on it."""
    return (json.dumps(value, indent=2, ensure_ascii=True, sort_keys=True) + "\n").encode("ascii")


def _finish_build(directory: Path, subject: str, stage: str, stopped: str | None) -> Callable[[dict], tuple[dict, dict]]:
    def build(current: dict) -> tuple[dict, dict]:
        finished = delivery_state.merged_item if stage == "merged" else lambda item: {**item, "stage": stage}
        queue = [finished(item) if item["subject"] == subject else item for item in current["queue"]]
        return {"queue": queue, "lanes": delivery_state.lane_rows_after(directory, current, subject, stopped=stopped)}, {}

    return build


def _put_back_rows(current: dict, subject: str, fields: dict) -> dict:
    queue = [{**item, **fields} if item["subject"] == subject else item for item in current["queue"]]
    return {"queue": queue, "lanes": delivery_state.lane_rows_put_back(current, subject)}


def _put_back(subject: str) -> Callable[[dict], tuple[dict, dict]]:
    return lambda current: (_put_back_rows(current, subject, {"stage": "queued", "checks": []}), {})


def _refused_stop(directory: Path, subject: str, head: str | None, reason: str) -> Callable[[dict], tuple[dict, dict]]:
    """Stop a refused candidate only as serve took it: a lane that handed it off again since keeps its new head."""
    finish = _finish_build(directory, subject, "stopped", reason)

    def build(current: dict) -> tuple[dict, dict]:
        item = next((entry for entry in current["queue"] if entry["subject"] == subject), None)
        if item is None or item["stage"] != "queued" or item["head"] != head:
            raise Stop("candidate_unknown", f"{subject} changed since serve took it")
        return finish(current)

    return build


def _setup_stop(repository: Path, state_directory: Path, *, remote: str, base: str,
                lead: str, held: bool = False) -> tuple[Result, dict | None, list[str]]:
    """Read the binding from the base and check the checkout once, under the queue lock, before serving anything.
    Also returns what keeps the binding's candidate step from running, which holds serve rather than ending it.
    ``held``: the caller holds the queue lock already, as a turn's own writes after it do."""
    runner = Runner(repository, state_directory, remote=remote, base=base, lead=lead)
    candidate: list[str] = []

    def check(result: Result) -> None:
        with contextlib.nullcontext() if held else runner.locked():
            result.baseHead = runner.load()
            result.base = base
        # A refresh setting the tool cannot use would fail on every interval: refuse it here, once.
        member = (runner.binding or {}).get("state", {})
        try:
            delivery_state.refresh_interval(member)
            for source in delivery_state.SNAPSHOT_SOURCES:
                delivery_state.snapshot_config(member, source)
        except delivery_state.StateError as error:
            raise Stop("binding_invalid", str(error)) from None
        candidate.extend(runner.candidate_step_problems(result.baseHead))

    try:
        result = runner.invoke("serve", None, check)
    finally:
        shutil.rmtree(runner._bootstrap_hooks, ignore_errors=True)
    return result, runner.binding, candidate if result.stop is None else []


def candidate_hold(problems: list[str]) -> str:
    """The setup hold's detail for a candidate step that can't run."""
    return (f"the binding's candidate step can't run: {'; '.join(problems)}. Correct its argv on the base, run it once "
            "by hand with a branch that exists, then clear meta.hold")


def _refresh(repository: Path, state_directory: Path, member: dict) -> None:
    """Read the declared forge and tracker snapshots and reconcile them; a failure is reported, never fatal."""
    try:
        delivery_state.refresh_sources(state_directory, member, cwd=repository)
    except (delivery_state.StateError, OSError) as error:
        # Each source's own failures are recorded on the record; this is the refresh itself failing.
        print(f"serve: the refresh of the forge and tracker failed: {error}", file=sys.stderr, flush=True)


def hold_for_setup(state_directory: Path, detail: str, kept: Iterable[str] = (),
                   requeued: Iterable[str] = ()) -> bool:
    """Hold serving because its setup cannot be used, as the runner and only where no hold is set; journal it once.

    The candidates stay queued as they are: nothing was wrong with them, so no
    lane hands anything off again. The lead repairs the setup and clears the hold.
    ``requeued`` names candidates this turn put back, to be taken again;
    ``kept`` names those left stopped because their merge had begun.
    """
    # The status line shows the reason: one line, short, never a whole stderr.
    line = " ".join(next((part for part in detail.splitlines() if part.strip()), "no detail").split())
    if len(line) > 200:
        line = line[:200].rsplit(" ", 1)[0] + "..."
    reason = f"serve cannot use its setup: {line}"
    named = sorted(kept)
    stopped = (f" Stopped while it broke, after their merge began, so check the forge before handing them off again: "
               f"{', '.join(named)}." if named else "")
    again = sorted(requeued)
    if again:
        # Its stop or refusal this turn may have been the setup's, so it is taken again, and says so.
        stopped = f" Put back to queued, to be taken again: {', '.join(again)}." + stopped
    for _ in range(STATE_PATCH_ATTEMPTS):
        current = delivery_state.read_state(state_directory)
        if current["meta"].get("hold"):
            return False
        try:
            delivery_state.patch(state_directory, writer="runner", version=current["version"],
                                 assignments={"/meta/hold": {"reason": reason, "since": delivery_state.now()}})
        except delivery_state.StateError as error:
            if error.code != "version_stale":
                raise
            continue
        held = f"Serving is held: {reason}. Repair it, then clear meta.hold.{stopped}"
        delivery_state.append_journal(state_directory, kind="serving.held", writer="runner", data={"why": held})
        return True
    return False


def _requeue(subject: str, head: str | None) -> Callable[[dict], tuple[dict, dict]]:
    """Put a candidate back to queued, as serve took it: a lane that handed it off again since keeps its own."""

    def build(current: dict) -> tuple[dict, dict]:
        item = next((entry for entry in current["queue"] if entry["subject"] == subject), None)
        if item is None or item["head"] != head or item["stage"] not in ("queued", "synced", "checked", "stopped"):
            raise Stop("candidate_unknown", f"{subject} changed since serve took it")
        # syncedHead stays: sync may already have pushed it to the candidate's queue ref, which the next sync overwrites.
        return _put_back_rows(current, subject, {"stage": "queued", "checks": []}), {}

    return build


def _requeue_after_setup(runner: Runner, taken: list[Result],
                         heads: dict[str, str]) -> tuple[list[str], list[str]]:
    """Put back what this turn stopped or refused while the setup broke; leave stopped those whose merge had begun.

    A stop's code cannot say whether the setup caused it (a removed checkout
    can read as an unresolved candidate, or a failed check), so every such
    candidate is taken again once the setup is repaired. Returns the subjects
    put back and those left stopped.
    """
    last: dict[str, Result] = {}
    for result in taken:
        if result.candidate is not None:
            last[result.candidate] = result
    requeued, kept = [], []
    for subject, result in last.items():
        if result.stop is None:
            continue
        if subject in runner.merging:
            kept.append(subject)
            continue
        with contextlib.suppress(Stop, delivery_state.StateError):
            runner.write(build=_requeue(subject, heads.get(subject)))
            requeued.append(subject)
    return requeued, kept


def require_queue(state_directory: Path) -> None:
    """On a shared record, serve only where this checkout's seat holds the queue: refused before the first turn, and
    ended on the pass after the queue was handed on."""
    state = delivery_state.read_state(state_directory)
    collab = delivery_state.collab_of(state)
    if collab is None:
        return
    journal = delivery_state.read_journal(state_directory)
    seat = delivery_state.local_seat(state_directory, collab["key"])
    if not delivery_state.holds(journal, seat, "queue"):
        raise delivery_state.StateError("queue.not_held", f"this checkout's seat does not hold the queue: seat "
                                        f"{delivery_state.holder(journal, 'queue')} serves it")


def turn_names(subjects: list[str]) -> dict:
    """A turn's claim's label and stories: every story it lands in ``stories``, and in ``story`` the one it takes while
    it takes only one."""
    return {"label": f"queue turn: {', '.join(subjects)}", "story": subjects[0] if len(subjects) == 1 else None,
            "stories": list(subjects)}


def takeable(state: dict, journal: list[dict]) -> list[str]:
    """What serve may take now, in queue order: every queued candidate not pending and not held by a standing merge
    wait, or, while the base awaits repair, only the lead's named repair. A held candidate stays queued."""
    held = delivery_state.merge_held(journal)
    waiting = [
        item["subject"] for item in sorted(state["queue"], key=lambda entry: (entry["order"], entry["subject"]))
        if item["stage"] == "queued" and not item.get("pending") and item["subject"] not in held
    ]
    if delivery_state.merge_holds_every(journal):
        # An approval's wait naming no story holds every merge, rows the journal never named among them.
        return []
    if delivery_state.base_awaits_repair(journal):
        # Only the lead's named repair goes through a held queue, alone and first; nothing else while the base waits.
        waiting = [subject for subject in waiting
                   if next(item for item in state["queue"] if item["subject"] == subject).get("repair")][:1]
    return waiting


def serve(
    repository: Path,
    state_directory: Path,
    *,
    remote: str,
    base: str,
    lead: str = "lead",
    until_idle: bool = False,
    poll: float = 30.0,
    seams: dict[str, Seam] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_result: Callable[[Result], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    before_turn: Callable[[], None] = lambda: None,
    slot_wait: float | None = None,
) -> list[Result]:
    """Take what is queued, in order, whenever the merge slot is free.

    Two or more queued candidates run as one batch; one runs alone. A
    candidate waiting for the lead to accept its hand-off is left alone. The
    lead's meta.hold pauses serving, and so does a stop that stopped the queue
    until base.repaired is journaled, except for the candidate the lead named
    as the repair, which serve takes alone; a stopped candidate waits for its
    lane to hand it off again, and so does a refused one, which serve would
    otherwise take again every turn. Before each turn that takes work, and
    after any stop or refusal other than queue_locked, serve checks its
    checkout and binding again: when they cannot be used, it holds itself
    (meta.hold, set only where none is) and puts that turn's candidates back
    to queued, since none was at fault, except one whose merge had begun. A
    checkout or binding the runner cannot use ends serve before it takes
    anything, with that one result. A binding whose candidate step can't run,
    its program or a script it names missing, holds serve instead, at start and
    at each of those checks, taking nothing. Each turn takes the queue lock afresh, so
    a serve killed outright is cleared by the next one's recovery. Between
    turns, on the binding's state.refreshSeconds, serve reads the declared
    forge and tracker snapshots and reconciles them, whether or not it is
    held; a run in progress delays the read. While the supervisor has the
    delivery parked, the interval is state.parkedRefreshSeconds instead, and
    the loop that finds it unparked reads them at once. With
    until_idle, serving ends once nothing more can be taken and returns every
    result; without it, serving never returns, so each result goes to
    on_result as it is written and none is kept.
    """
    results: list[Result] = []
    require_queue(state_directory)
    while True:
        # A wrong checkout or binding would refuse every candidate in turn: find it once, before taking any.
        setup, binding, candidate = _setup_stop(repository, state_directory, remote=remote, base=base, lead=lead)
        if setup.stop is None:
            if candidate:
                # The binding validates but its candidate step can't run: hold, taking nothing, rather than stop each.
                hold_for_setup(state_directory, candidate_hold(candidate))
            break
        if setup.stop["reason"] != "queue_locked":
            write_result(state_directory, setup)
            if on_result is not None:
                on_result(setup)
            return [setup]
        if until_idle:
            return results
        sleep(poll)
    member = (binding or {}).get("state", {})
    interval = delivery_state.refresh_interval(member)
    due = clock()
    # While the supervisor has the delivery parked, the sources are read on the parked interval instead; moved is the
    # journal's last entry, snapshot notes aside, as the loop that found it parked saw it.
    parked: int | None = None
    moved = 0
    # A turn that merged lets a command waiting for the base's merge slot go first on the next.
    merged_last = False

    def pause() -> None:
        # An idle wait ends when the next read of the sources is due, so it is never late by a poll.
        sleep(poll if not interval else max(0.0, min(poll, due - clock())))

    def parking() -> tuple[int | None, int]:
        if not interval:
            return None, 0
        try:
            return (delivery_state.parked_interval(state_directory, member),
                    delivery_state.last_moved(state_directory))
        except (delivery_state.StateError, OSError) as error:
            print(f"serve: whether the delivery is parked wasn't read: {error}", file=sys.stderr, flush=True)
            return None, 0

    # A turn's machine claim, kept only across a retry after its turn found the merge slot or the queue held.
    kept_claim: machine.Claim | None = None

    def let_go() -> None:
        nonlocal kept_claim
        if kept_claim is not None:
            kept_claim.release()
            kept_claim = None

    try:
        while True:
            # The queue handed on to another seat ends serving here, before this machine takes anything more.
            require_queue(state_directory)
            # A killed serve or run leaves live state behind; clear it first, even when nothing is queued.
            Runner(repository, state_directory, remote=remote, base=base, lead=lead).recover()
            was, seen = parked, moved
            parked, moved = parking()
            if was and (not parked or moved > seen):
                # Something happened: the loop that finds it reads the sources, even when a supervisor pass between
                # the two loops parked the delivery again past it.
                due = clock()
            if interval and clock() >= due:
                # Before the queue is read, so a merge the forge reports is never taken again.
                _refresh(repository, state_directory, member)
                due = clock() + (parked or interval)
            state = delivery_state.read_state(state_directory)
            journal = delivery_state.read_journal(state_directory)
            waiting = takeable(state, journal)
            if state["meta"].get("hold") or not waiting:
                # A pass that takes no turn releases a claim kept across a retry, so it holds no slots while idle.
                let_go()
                if until_idle:
                    return results
                pause()
                continue
            # A setup that broke since the last turn would refuse every candidate in turn: hold instead, taking none.
            checked, _, candidate = _setup_stop(repository, state_directory, remote=remote, base=base, lead=lead)
            if checked.stop is not None or candidate:
                let_go()
                if candidate:
                    hold_for_setup(state_directory, candidate_hold(candidate))
                elif checked.stop["reason"] != "queue_locked":
                    hold_for_setup(state_directory, checked.stop["detail"])
                if until_idle:
                    return results
                pause()
                continue
            heads = {item["subject"]: item["head"] for item in state["queue"]}
            runner = Runner(repository, state_directory, remote=remote, base=base, lead=lead, seams=seams,
                            slot_wait=slot_wait, after_merge=merged_last)
            # Last, since dropping the previous runner above runs its finalizer, where a stop can land.
            before_turn()
            # The turn claims its machine slots before the merge slot, waiting while the machine is full. A claim kept
            # from a turn that found the slot or the queue held keeps its place ahead of later arrivals.
            claim, kept_claim = kept_claim or runner.claim_turn(waiting, wait=False), None
            try:
                while not claim.admitted:
                    try:
                        if claim.poll():
                            break
                    except machine.LedgerUnavailable as error:
                        claim.release()
                        claim = runner.ledger()._unclaimed(error)
                        break
                    claim.ledger.pause(claim, None)
                    # While it waits, a candidate queued since joins the turn, so the two share one batch once admitted.
                    # Nothing joins a held queue, or one whose base awaits repair: the repair goes alone.
                    state = delivery_state.read_state(state_directory)
                    journal = delivery_state.read_journal(state_directory)
                    joined = [subject for subject in takeable(state, journal) if subject not in waiting]
                    if not joined or state["meta"].get("hold") or delivery_state.base_awaits_repair(journal):
                        continue
                    if not runner.join_turn(claim, [*waiting, *joined]):
                        break
                    waiting = [*waiting, *joined]
                    heads.update({item["subject"]: item["head"] for item in state["queue"]})
                    delivery_state.append_journal(state_directory, kind="turn.joined", writer="runner",
                                                  data={"joined": joined, "members": waiting})
                    print(f"serve: {', '.join(joined)} joined the waiting queue turn, which now takes "
                          f"{', '.join(waiting)}", file=sys.stderr, flush=True)
            except BaseException:
                claim.release()
                raise
            runner.turn_claim = claim

            settled: list[bool] = []

            def settle(taken: list[Result], held: bool = True) -> None:
                # Under the turn's queue lock, so a queue handed on after the turn never refuses what the turn owes.
                settled.append(True)
                refused = [result for result in taken if result.outcome == "refused" and result.candidate is not None
                           and result.stop["reason"] != "queue_locked"]
                troubled = any(result.stop is not None and result.stop["reason"] != "queue_locked" for result in taken)
                cause_known, broken = True, None
                if troubled:
                    # A stop or refusal names its code, not its cause: the setup check says whether the setup broke
                    # this turn.
                    again, _, candidate = _setup_stop(repository, state_directory, remote=remote, base=base, lead=lead,
                                                      held=held)
                    if again.stop is not None:
                        cause_known = again.stop["reason"] != "queue_locked"
                        broken = again.stop["detail"] if cause_known else None
                    elif candidate:
                        broken = candidate_hold(candidate)
                for result in taken:
                    write_result(state_directory, result)
                    if cause_known and broken is None and result in refused:
                        # A refusal leaves the candidate queued as it was; serve stops it, journaled once, as any stop.
                        with contextlib.suppress(Stop, delivery_state.StateError):
                            runner.write(build=_refused_stop(state_directory, result.candidate, heads.get(result.candidate), result.stop["reason"]))
                if broken is not None:
                    # None of this turn's candidates was at fault: back to queued, so no lane hands anything off again.
                    requeued, kept = _requeue_after_setup(runner, taken, heads)
                    hold_for_setup(state_directory, broken, kept, requeued)

            try:
                taken = runner.run_command("batch" if len(waiting) > 1 else "run", waiting, after=settle)
            except BaseException:
                claim.release()
                raise
            merged_last = any(result.outcome == "merged" for result in taken)
            if all(result.stop is not None and result.stop["reason"] == "queue_locked" for result in taken):
                # Another runner holds the queue: nothing was attempted, so nothing is recorded. The claim is kept
                # through the retry.
                kept_claim = claim
                if until_idle:
                    return results
                pause()
                continue
            # The turn has ended, however it ended: its claim goes now.
            claim.release()
            if not settled:
                # A turn refused before it took the lock still records its results, as any turn does.
                settle(taken, held=False)
            for result in taken:
                # Reported only once every result is written and every refusal stopped, so a reader never loses them.
                if on_result is not None:
                    on_result(result)
            if until_idle:
                results += taken
            after = delivery_state.read_state(state_directory)
            # A candidate a stopped base re-run put back moved too: it is checked again, and a second stop stops it.
            moved = any(item["subject"] in waiting and item["stage"] != "queued" for item in after["queue"]) or any(
                result.stop is not None and result.stop["reason"] == "base_rerun_stopped" for result in taken)
            if not moved:
                # Nothing it took left queued (another runner held the lock): wait rather than spin.
                if until_idle:
                    return results
                pause()
    finally:
        # However serve ends, it keeps no claim.
        let_go()


def run_checks(repository: Path, *, remote: str, base: str, head: str, checks: list[str], sealed: bool = False,
               now_why: str | None = None, wait_seconds: float | None = None,
               tests: list[str] | None = None, delivery: str | None = None, story: str | None = None,
               progress: tuple[Path, str | None] | None = None) -> list[dict]:
    """Run checks at ``head`` the way the queue does, from any checkout, and return a record of each run.

    ``sealed`` runs each that lists its files with only those, as the queue of a delivery with an integration step does.

    Each check claims machine slots around its run and waits while the machine is full, unless ``now_why`` steps off
    that default or ``wait_seconds`` caps the wait, which raises ``machine.GaveUp`` when it ends unadmitted. Each claim
    names ``delivery`` and ``story``. ``progress`` is the file this run says where it is in, and the lane run it is a
    part of."""
    runner = Runner(repository, repository, remote=remote, base=base)
    runner.sealing = sealed
    runner.now_why = now_why
    runner.wait_seconds = wait_seconds
    runner.claim_names = {"delivery": delivery, "story": story}
    runner.progress_file = progress
    try:
        return runner.run_records(head, checks, tests)
    finally:
        shutil.rmtree(runner._bootstrap_hooks, ignore_errors=True)


def write_document_line(document: dict) -> None:
    try:
        sys.stdout.buffer.write(json.dumps(document, ensure_ascii=True, sort_keys=True).encode("ascii") + b"\n")
        sys.stdout.buffer.flush()
    except OSError:
        # Nobody reads any more, which Windows may report as an invalid argument rather than a
        # broken pipe: serving goes on, and state/results keeps every document.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="the repository the queue serves")
    parser.add_argument("--state", type=Path, help="the delivery state directory; every command but run-checks needs it")
    parser.add_argument("--remote", required=True, help="the remote the base and candidates live on")
    parser.add_argument("--base", required=True, help="the base branch; its binding must name the same base")
    parser.add_argument("--lead", default="lead", help="the lease holder name the lead uses in the state")
    parser.add_argument("--wait", type=float, default=0.0, help="seconds to wait for the queue lock")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("sync", "check", "merge"):
        commands.add_parser(name).add_argument("candidate")
    commands.add_parser("run").add_argument("candidates", nargs="+")
    commands.add_parser("batch").add_argument("candidates", nargs="+")
    serving = commands.add_parser("serve", help="take queued candidates as they come, until held")
    serving.add_argument("--poll", type=float, default=30.0, help="seconds between looks at an idle or held queue")
    serving.add_argument("--until-idle", action="store_true", help="stop once nothing more can be taken")
    release = commands.add_parser("release")
    release.add_argument("ref")
    release.add_argument("--approved-by", help="records an approval the operator already gave")
    running = commands.add_parser("run-checks", help="run checks at a commit the way the queue does, from any checkout, "
                                                     "and print a record of each run")
    running.add_argument("--head", required=True, help="the commit to run them at")
    running.add_argument("--checks", required=True, help="the check ids, comma-separated")
    running.add_argument("--now", action="store_true", help="run each check at once, whatever the machine holds; "
                                                            "needs --why, which is recorded")
    running.add_argument("--why", help="why the run steps off waiting for the machine")
    running.add_argument("--tests", help="with one check that declares namedTests and a report: run only these test "
                                         "ids, comma-separated; the record says only")
    running.add_argument("--sealed", action="store_true", help="run each check that lists its files with only those, as "
                                                               "the queue of a delivery with an integration step does")
    running.add_argument("--wait-seconds", type=float, help="the most each check waits for the machine; a wait that "
                                                            "ends unadmitted exits 75 and runs nothing more")
    running.add_argument("--delivery", help="the delivery each check's machine claim names")
    running.add_argument("--story", help="the story each check's machine claim names")
    running.add_argument("--progress", type=Path, metavar="FILE",
                         help="write where the run is to FILE as each check claims, starts and ends; a file that can't "
                              "be written never fails the run")
    running.add_argument("--progress-run", metavar="ID", help="with --progress: the run FILE belongs to; a file that "
                                                              "names a later run is left alone")
    args = parser.parse_args(argv)
    if args.command == "run-checks":
        if args.now and not args.why:
            parser.error("--now needs --why")
        if args.why and not args.now:
            parser.error("--why goes with --now")
        if args.progress_run and not args.progress:
            parser.error("--progress-run goes with --progress")
        try:
            records = run_checks(args.repo, remote=args.remote, base=args.base, head=args.head,
                                 checks=[name for name in args.checks.split(",") if name], sealed=args.sealed,
                                 now_why=args.why if args.now else None, wait_seconds=args.wait_seconds,
                                 tests=None if args.tests is None else [name for name in args.tests.split(",") if name],
                                 delivery=args.delivery, story=args.story,
                                 progress=(args.progress.absolute(), args.progress_run) if args.progress else None)
        except machine.GaveUp as error:
            # Its waiting lines and this one are on stderr; stdout carries no record.
            sys.stderr.write(f"{error}\n")
            sys.stderr.flush()
            return machine.EX_TEMPFAIL
        except Stop as stop:
            sys.stdout.buffer.write(ascii_json({"reason": stop.reason, "detail": stop.detail}))
            return 1
        except RuntimeError as error:
            sys.stdout.buffer.write(ascii_json({"reason": "git_failed", "detail": str(error)}))
            return 1
        sys.stdout.buffer.write(ascii_json(records))
        return 0 if all(record["result"] == "passed" for record in records) else 1
    if args.state is None:
        parser.error("--state is required")
    if args.command == "serve" and not args.until_idle:
        # Serving until stopped: one document a line as each is written; state/results keeps them all.
        def report(result: Result) -> None:
            write_document_line(result.document())

        stopped: list[int] = []

        def interrupt(signum: int, frame: object) -> None:
            stopped.append(signum)
            raise KeyboardInterrupt

        def honour_stop() -> None:
            # Python only prints what a finalizer raises, so a stop landing in one is honoured before the next wait or turn.
            if stopped:
                raise KeyboardInterrupt

        def wait(seconds: float) -> None:
            honour_stop()
            time.sleep(seconds)

        signal.signal(signal.SIGTERM, interrupt)
        # A shell starts a background job with SIGINT ignored: that stays ignored, and SIGTERM still stops it.
        if signal.getsignal(signal.SIGINT) is not signal.SIG_IGN:
            signal.signal(signal.SIGINT, interrupt)
        try:
            # Serving until stopped returns only when it cannot start.
            refused = serve(args.repo, args.state, remote=args.remote, base=args.base, lead=args.lead,
                            poll=args.poll, on_result=report, sleep=wait, before_turn=honour_stop)
        except KeyboardInterrupt:
            # A stop mid-turn leaves live state the next serve or run clears first.
            return 0
        except delivery_state.StateError as error:
            write_document_line({"ok": False, "code": error.code, "error": str(error)})
            return 1
        return 1 if refused else 0
    if args.command == "serve":
        try:
            served = serve(args.repo, args.state, remote=args.remote, base=args.base, lead=args.lead,
                           until_idle=True, poll=args.poll)
        except delivery_state.StateError as error:
            write_document_line({"ok": False, "code": error.code, "error": str(error)})
            return 1
        documents = [result.document() for result in served]
        sys.stdout.buffer.write(ascii_json(documents))
        sys.stdout.buffer.flush()
        return 0 if all(document["outcome"] not in ("stopped", "refused") for document in documents) else 1
    runner = Runner(
        args.repo, args.state, remote=args.remote, base=args.base, lead=args.lead,
        lock_wait=args.wait,
    )
    if args.command == "release":
        results = runner.run_command("release", [args.ref], args.approved_by)
    elif args.command in ("run", "batch"):
        results = runner.run_command(args.command, args.candidates)
    else:
        results = runner.run_command(args.command, [args.candidate])
    documents = [write_result(runner.state_directory, result) for result in results]
    sys.stdout.buffer.write(ascii_json(documents if args.command in ("run", "batch") else documents[0]))
    sys.stdout.buffer.flush()
    return 0 if all(document["outcome"] not in ("stopped", "refused") for document in documents) else 1


if __name__ == "__main__":
    raise SystemExit(main())
