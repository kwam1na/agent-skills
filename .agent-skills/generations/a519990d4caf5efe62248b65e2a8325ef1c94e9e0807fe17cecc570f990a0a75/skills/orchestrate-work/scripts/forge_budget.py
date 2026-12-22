#!/usr/bin/env python3
"""Keep one forge rate budget per forge account on a machine, shared by every process that calls the forge.

Run with ``python3 -B``. The budget lives in the machine directory, beside the machine ledger, under ``forge/``: one
``forge-budget/1`` document per account, ``forge/<host>_<digest>.json``, and its lock. An account is the forge's web
host and the SHA-256 of the token a call uses, cut to 24 hex characters (``<host>:gh-login`` for a ``gh`` call
signed in by gh itself). No token, nor any part of one beyond that digest, is written: a document names its account by
the digest's first 8 characters. Files are mode 0600 in a folder of mode 0700.

A caller asks before each call (``Budget.acquire``) and tells the budget what the forge answered (``Budget.report``):

- a call counts in a window from its admission until ``windowSeconds`` after its report; a call never reported leaves
  ``windowSeconds`` after its admission plus its caller's wait bound;
- a call is admitted only when no backoff stands and its class's reserve is left, of what the forge last said remains
  before its reset (less the calls admitted since) and of an operator's set budget (less the calls in its window);
  where neither is known, only a backoff waits;
- a rate-limit answer (a 429, a 403 with ``x-ratelimit-remaining: 0``, or one the caller says is one) backs off every
  process on the account until its ``Retry-After`` or ``x-ratelimit-reset``, else for 60 seconds, doubling for each
  further one inside a backoff to at most 900;
- classes, highest first: ``merge`` (keeps no reserve), ``review`` (keeps 10% of the limit), ``snapshot`` (25%).
  Waiting callers are admitted highest class first, then by arrival; a ticket not seen for 10 seconds is dropped.

A budget that can't be used (an unwritable folder, say) is said once, and the call goes ahead, as the machine ledger
never stops a run.

Beside the budget, ``forge/cache/`` keeps a forge snapshot's answers (``Cache``): one file per account and address, so
deliveries reading one repository's listing within the cache's age share one call, and no account is served another's.

Subcommands: ``status`` prints every account on the machine; ``budget --host H [--token-env NAME] --calls N
--window-seconds S`` sets an operator's budget for an account the forge publishes no limit for, and ``budget --host H
[--token-env NAME] --clear`` removes it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import datetime
import email.utils
import hashlib
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl


SCHEMA = "forge-budget/1"
FOLDER = "forge"
DIRECTORY_VARIABLE = "AGENT_SKILLS_MACHINE_DIR"
CLASSES = ("merge", "review", "snapshot")
# The share of the forge's limit a class leaves for the classes above it.
RESERVE = {"merge": 0.0, "review": 0.10, "snapshot": 0.25}
BACKOFF_FIRST = 60.0
BACKOFF_MOST = 900.0
# A waiting ticket not refreshed for this long belongs to a caller that died.
TICKET_SECONDS = 10.0
# How often a waiting caller looks again, at most.
POLL_SECONDS = 1.0
# How far back a call is kept: `status` shows the last hour's.
KEPT_SECONDS = 3600.0
LOCK_SECONDS = 5.0
CACHE_SCHEMA = "forge-cache/1"
CACHE_FOLDER = "cache"
# A snapshot's answers are kept this long by default, and at most this long.
CACHE_SECONDS = 60.0
CACHE_MOST = 600.0
# A reader removes any kept answer older than this many times its own age.
CACHE_KEPT_TIMES = 10


def machine_directory(environ: dict | None = None) -> Path:
    """The machine directory, as `machine.machine_directory` finds it, without importing the ledger."""
    environ = os.environ if environ is None else environ
    if environ.get(DIRECTORY_VARIABLE):
        return Path(environ[DIRECTORY_VARIABLE])
    if environ.get("XDG_STATE_HOME"):
        return Path(environ["XDG_STATE_HOME"]) / "agent-skills" / "machine"
    if os.name == "nt" and environ.get("LOCALAPPDATA"):
        return Path(environ["LOCALAPPDATA"]) / "agent-skills" / "machine"
    home = Path(environ["HOME"]) if environ.get("HOME") else Path.home()
    return home / ".local" / "state" / "agent-skills" / "machine"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]


def key(host: str, token: str | None) -> str:
    """An account: the forge's web host and the token's digest, or gh's own sign-in."""
    return f"{host.lower()}:{digest(token) if token else 'gh-login'}"


def github_account(environ: dict) -> tuple[str, str | None]:
    """The host and token a `gh` call uses, by gh's own precedence: GH_TOKEN, else GITHUB_TOKEN, else gh's sign-in."""
    return environ.get("GH_HOST") or "github.com", environ.get("GH_TOKEN") or environ.get("GITHUB_TOKEN") or None


def shown_time(moment: float) -> str:
    return datetime.datetime.fromtimestamp(moment, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def empty_document(host: str, account: str) -> dict:
    return {"schemaVersion": SCHEMA, "host": host, "account": account, "limit": None, "windowSeconds": None,
            "remaining": None, "resetAt": None, "remainingAt": None, "backoffUntil": None, "backoffReason": None,
            "backoffSeconds": None, "calls": [], "waiting": []}


@dataclass(frozen=True)
class Admission:
    admitted: bool
    opens_at: float | None = None  # when the budget is next worth asking, when known
    why: str = ""


def _leaves(call: dict, window: float) -> float:
    """When a call leaves a window of `window` seconds: that long after its report, or after its caller's bound."""
    ended = call.get("reportedAt")
    if ended is None:
        ended = call["admittedAt"] + float(call.get("bound") or 0)
    return ended + window


def _live(waiting: list[dict], now: float) -> list[dict]:
    return [ticket for ticket in waiting if now - ticket["seen"] <= TICKET_SECONDS]


def _ahead(ticket: dict, other: dict) -> bool:
    rank = CLASSES.index
    return (rank(other["class"]), other["since"]) < (rank(ticket["class"]), ticket["since"])


def admit(document: dict, ticket: dict, now: float) -> Admission:
    """Whether the waiting `ticket` may call the forge now, and if not, when to ask again and why."""
    account = f"the forge budget for {document['host']} account {document['account']}"
    until = document.get("backoffUntil")
    if until is not None and now < until:
        return Admission(False, until, f"{account} is backing off ({document.get('backoffReason') or 'rate limited'}); "
                                       f"it opens at {shown_time(until)}")
    ahead = [other for other in _live(document.get("waiting") or [], now)
             if other["ticket"] != ticket["ticket"] and _ahead(ticket, other)]
    if ahead:
        first = min(ahead, key=lambda other: (CLASSES.index(other["class"]), other["since"]))
        return Admission(False, None, f"{account} has a {first['class']} call waiting ahead of it")
    cls = ticket["class"]
    held: list[tuple[float | None, str]] = []
    reset, remaining, limit = document.get("resetAt"), document.get("remaining"), document.get("limit")
    if remaining is not None and reset is not None and now < reset:
        since = document.get("remainingAt") or 0
        left = remaining - sum(1 for call in document["calls"] if call["admittedAt"] > since)
        reserve = RESERVE[cls] * (limit or 0)
        if left - 1 < reserve:
            held.append((reset, f"{account} has {remaining} of {limit if limit is not None else 'its'} left by the "
                                f"forge's count, and a {cls} call keeps {math.ceil(reserve)} in reserve; it resets at "
                                f"{shown_time(reset)}"))
    budget = document.get("set")
    if budget:
        window = float(budget["windowSeconds"])
        inside = sorted(_leaves(call, window) for call in document["calls"] if _leaves(call, window) > now)
        reserve = RESERVE[cls] * budget["calls"]
        if budget["calls"] - len(inside) - 1 < reserve:
            # Enough calls must leave the window to make room: the first time that many have.
            need = len(inside) - (budget["calls"] - 1 - math.ceil(reserve))
            opens = inside[min(max(need, 1), len(inside)) - 1] if inside else None
            held.append((opens, f"{account} has {len(inside)} of its {budget['calls']} calls in "
                                f"{window:g}s spent, and a {cls} call keeps {math.ceil(reserve)} in reserve"))
    if held:
        times = [moment for moment, _ in held]
        opens = None if None in times else max(times)
        return Admission(False, opens, "; ".join(why for _, why in held))
    return Admission(True)


def _retry_after(value: str | None, now: float) -> float | None:
    """The moment a Retry-After value names: seconds from now, or a date."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            return email.utils.parsedate_to_datetime(value).timestamp()
        except (TypeError, ValueError, OverflowError):
            return None
    return now + max(0.0, seconds) if seconds == seconds else None


def _number(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number == number else None


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.fstat(descriptor).st_size == 0:
            os.write(descriptor, b" ")
        deadline = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                if os.name == "nt":
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise OSError(f"could not take {path.name} within {LOCK_SECONDS:g}s") from None
                time.sleep(0.01)
        try:
            yield
        finally:
            if os.name == "nt":
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


class Budget:
    """One account's budget in one process, read and written under its lock, on the clock and sleep it is given."""

    def __init__(self, host: str, token: str | None, *, directory: Path | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 environ: dict | None = None) -> None:
        self.host = host.lower()
        self.key = key(host, token)
        self.account = digest(token)[:8] if token else "gh-login"
        self.folder = (directory or machine_directory(environ)) / FOLDER
        self.path = self.folder / (re.sub(r"[^A-Za-z0-9._-]", "_", self.key.replace(":", "_", 1)) + ".json")
        self.clock, self.sleep = clock, sleep
        self.ticket: dict | None = None
        self.call: str | None = None  # the admitted call not yet reported
        self.broken = False

    def _unusable(self, error: Exception) -> None:
        if not self.broken:
            print(f"forge budget: can't use {self.folder}: {error}; the call goes ahead without it", file=sys.stderr)
        self.broken = True

    @contextlib.contextmanager
    def _document(self) -> Iterator[dict]:
        """The account's document under its lock, written back as it is left, with stale tickets and calls dropped."""
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _locked(self.path.with_suffix(".lock")):
            try:
                document = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                document = None
            except ValueError:
                document = None  # a torn or foreign file starts over: the budget is advice, not a record
            if not isinstance(document, dict) or document.get("schemaVersion") != SCHEMA:
                document = empty_document(self.host, self.account)
            now = self.clock()
            document["waiting"] = _live(document.get("waiting") or [], now)
            window = max([float((document.get("set") or {}).get("windowSeconds") or 0), KEPT_SECONDS])
            document["calls"] = [call for call in document.get("calls") or [] if _leaves(call, window) > now]
            yield document
            temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
            os.replace(temporary, self.path)

    def read(self) -> dict:
        with self._document() as document:
            return json.loads(json.dumps(document))

    def enter(self, cls: str) -> dict:
        """This caller's waiting ticket, entered or refreshed."""
        if cls not in CLASSES:
            raise ValueError(f"a forge call's class is one of {', '.join(CLASSES)}, not {cls!r}")
        now = self.clock()
        if self.ticket is None or self.ticket["class"] != cls:
            self.ticket = {"ticket": uuid.uuid4().hex[:12], "pid": os.getpid(), "class": cls, "since": now}
        self.ticket["seen"] = now
        try:
            with self._document() as document:
                document["waiting"] = [t for t in document["waiting"] if t["ticket"] != self.ticket["ticket"]]
                document["waiting"].append(dict(self.ticket))
        except OSError as error:
            self._unusable(error)
        return self.ticket

    def acquire(self, cls: str, deadline: float) -> Admission:
        """Wait for admission until `deadline`, looking again at most every second. A call admitted counts at once;
        held, the caller's ticket is withdrawn and the answer says when the budget opens, when that is known."""
        started = self.clock()
        if self.ticket is None or self.ticket["class"] != cls:
            self.enter(cls)
        while True:
            if self.broken:
                self.ticket = None
                return Admission(True)
            now = self.clock()
            self.ticket["seen"] = now
            try:
                with self._document() as document:
                    document["waiting"] = [t for t in document["waiting"] if t["ticket"] != self.ticket["ticket"]]
                    answer = admit(document, self.ticket, now)
                    if answer.admitted:
                        self.call = uuid.uuid4().hex[:12]
                        document["calls"].append({"call": self.call, "class": cls, "admittedAt": now,
                                                  "bound": max(0.0, deadline - started)})
                    elif now < deadline and (answer.opens_at is None or answer.opens_at < deadline):
                        document["waiting"].append(dict(self.ticket))
            except OSError as error:
                self._unusable(error)
                continue
            if answer.admitted:
                self.ticket = None
                return answer
            if now >= deadline or (answer.opens_at is not None and answer.opens_at >= deadline):
                self.ticket = None
                opens = ("" if answer.opens_at is None or "opens at" in answer.why
                         else f"; it opens at {shown_time(answer.opens_at)}")
                return Admission(False, answer.opens_at, f"{answer.why}{opens}; not called within this call's wait")
            pause = POLL_SECONDS if answer.opens_at is None else max(0.0, min(POLL_SECONDS, answer.opens_at - now))
            self.sleep(min(pause, deadline - now))

    def report(self, status: int | None = None, headers: dict | None = None, *, limited: bool = False,
               reason: str = "") -> bool:
        """What the forge answered the admitted call, or any call: its status and headers, or `limited` when the
        caller read a rate-limit answer some other way. True when it was a rate-limit answer."""
        headers = {str(name).lower(): value for name, value in (headers or {}).items()}
        remaining = _number(headers.get("x-ratelimit-remaining"))
        limited = limited or status == 429 or (status == 403 and remaining == 0)
        if self.broken:
            self.call = None
            return False
        try:
            with self._document() as document:
                now = self.clock()
                for call in document["calls"]:
                    if call["call"] == self.call:
                        call["reportedAt"] = now
                limit, reset = _number(headers.get("x-ratelimit-limit")), _number(headers.get("x-ratelimit-reset"))
                if limit is not None:
                    document["limit"] = int(limit)
                if remaining is not None:
                    document["remaining"], document["remainingAt"] = int(remaining), now
                if reset is not None:
                    document["resetAt"] = reset
                window = _number(headers.get("x-ratelimit-window")) or _number(headers.get("x-ratelimit-interval"))
                if window is not None:
                    document["windowSeconds"] = window
                if limited:
                    until = _retry_after(headers.get("retry-after"), now)
                    if until is None and remaining == 0 and reset is not None:
                        until = reset
                    if until is None:
                        inside = document.get("backoffUntil") is not None and now < document["backoffUntil"]
                        length = min(2 * float(document.get("backoffSeconds") or BACKOFF_FIRST), BACKOFF_MOST) \
                            if inside else BACKOFF_FIRST
                        until = now + length
                    document["backoffUntil"] = max(until, document.get("backoffUntil") or 0)
                    document["backoffSeconds"] = document["backoffUntil"] - now
                    document["backoffReason"] = reason or (f"the forge answered {status}"
                                                           + (", a rate limit" if status != 429 else "")
                                                           if status else "rate limited")
        except OSError as error:
            self._unusable(error)
            limited = False
        self.call = None
        return limited

    def set_budget(self, calls: int, window_seconds: float) -> None:
        with self._document() as document:
            document["set"] = {"calls": int(calls), "windowSeconds": float(window_seconds)}

    def clear_budget(self) -> None:
        with self._document() as document:
            document.pop("set", None)


class Cache:
    """One account's kept forge answers, by address, for ``seconds``: a read within that age is served from the file
    without a call, and a reader removes any answer more than ten times that age. An age of 0 reads nothing and still
    keeps what it is given. Kept beside the budget under ``forge/cache/``, one file per account and address, named by
    the digest of both; files are mode 0600 in a folder of mode 0700, since an answer holds pull-request text."""

    def __init__(self, host: str, token: str | None, seconds: float, *, directory: Path | None = None,
                 clock: Callable[[], float] = time.time, environ: dict | None = None) -> None:
        self.key = key(host, token)
        self.seconds = float(seconds)
        self.folder = (directory or machine_directory(environ)) / FOLDER / CACHE_FOLDER
        self.clock = clock
        self.broken = False

    def _unusable(self, error: Exception) -> None:
        if not self.broken:
            print(f"forge cache: can't use {self.folder}: {error}; the forge is read instead", file=sys.stderr)
        self.broken = True

    def _path(self, address: str) -> Path:
        return self.folder / (hashlib.sha256(f"{self.key}\n{address}".encode("utf-8")).hexdigest()[:32] + ".json")

    @staticmethod
    def _stored(path: Path) -> dict | None:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(document, dict) or document.get("schemaVersion") != CACHE_SCHEMA \
                or _number(document.get("storedAt")) is None or not isinstance(document.get("body"), str):
            return None
        return document

    def prune(self, now: float) -> None:
        """Remove every kept answer more than ten times this reader's age; a file that can't be read is left."""
        oldest = now - CACHE_KEPT_TIMES * self.seconds
        for path in self.folder.glob("*.json"):
            document = self._stored(path)
            if document is not None and float(document["storedAt"]) < oldest:
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()

    def read(self, address: str) -> tuple[bytes, str | None] | None:
        """The kept answer's body and ``link`` header, when one within this cache's age is kept; else None."""
        if self.seconds <= 0 or self.broken:
            return None
        now = self.clock()
        try:
            self.prune(now)
        except OSError as error:
            self._unusable(error)
            return None
        document = self._stored(self._path(address))
        if document is None or not 0 <= now - float(document["storedAt"]) <= self.seconds:
            return None
        link = document.get("link")
        return document["body"].encode("utf-8"), link if isinstance(link, str) else None

    def write(self, address: str, body: bytes, headers: dict) -> None:
        """Keep a successful answer for ``address``: its body and its ``link`` header, which pages by."""
        if self.broken:
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return
        link = headers.get("link")
        document = {"schemaVersion": CACHE_SCHEMA, "storedAt": self.clock(), "link": link if isinstance(link, str)
                    else None, "body": text}
        path = self._path(address)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            self.folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.folder.mkdir(mode=0o700, exist_ok=True)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(document, sort_keys=True) + "\n")
            os.replace(temporary, path)
        except OSError as error:
            with contextlib.suppress(OSError):
                temporary.unlink()
            self._unusable(error)


def described(document: dict, now: float) -> tuple[bool, str]:
    """One account's line, and whether a backoff stands."""
    calls = [call for call in document.get("calls") or [] if call["admittedAt"] > now - KEPT_SECONDS]
    by_class = ", ".join(f"{cls} {count}" for cls in CLASSES
                         if (count := sum(1 for call in calls if call["class"] == cls)))
    parts = [f"{len(calls)} call{'' if len(calls) == 1 else 's'} in the last hour" + (f" ({by_class})" if by_class else "")]
    if document.get("limit") is not None or document.get("remaining") is not None:
        reset = document.get("resetAt")
        parts.append(f"the forge's limit {document.get('limit') if document.get('limit') is not None else 'unsaid'}, "
                     f"{document.get('remaining') if document.get('remaining') is not None else 'an unsaid number'} left"
                     + (f", resets at {shown_time(reset)}" if reset is not None else ""))
    else:
        parts.append("no limit the forge said")
    budget = document.get("set")
    parts.append(f"a set budget of {budget['calls']} calls in {float(budget['windowSeconds']):g}s" if budget
                 else "no set budget")
    until = document.get("backoffUntil")
    backing_off = until is not None and now < until
    parts.append(f"backoff until {shown_time(until)} ({document.get('backoffReason') or 'rate limited'})"
                 if backing_off else "no backoff")
    return backing_off, f"{document['host']} account {document['account']}: " + "; ".join(parts)


def row(host: str, token: str | None, *, environ: dict | None = None,
        clock: Callable[[], float] = time.time) -> tuple[str, str]:
    """Doctor's forge-budget row for one account: `warn` while a backoff stands, else `ok`."""
    budget = Budget(host, token, clock=clock, environ=environ)
    if not budget.path.exists():
        return "ok", f"{budget.host} account {budget.account}: no call through the budget yet; no limit the forge said"
    try:
        document = budget.read()
    except OSError as error:
        return "warn", f"can't read the forge budget in {budget.folder}: {error}"
    backing_off, line = described(document, clock())
    return ("warn" if backing_off else "ok"), line


def main(argv: list[str] | None = None, *, environ: dict | None = None,
         clock: Callable[[], float] = time.time) -> int:
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="forge_budget.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="every account's calls in the last hour, its limit, set budget and backoff")
    p = sub.add_parser("budget", help="set or clear an operator's budget for one account")
    p.add_argument("--host", required=True)
    p.add_argument("--token-env", help="the variable holding the account's token; without it, gh's own sign-in")
    p.add_argument("--calls", type=int)
    p.add_argument("--window-seconds", type=float)
    p.add_argument("--clear", action="store_true")
    args = parser.parse_args(argv)
    folder = machine_directory(environ) / FOLDER
    if args.command == "status":
        documents = []
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(document, dict) and document.get("schemaVersion") == SCHEMA:
                documents.append(document)
        if not documents:
            print(f"no forge account has a budget in {folder}")
        for document in sorted(documents, key=lambda d: (d["host"], d["account"])):
            print(described(document, clock())[1])
        return 0
    if args.clear == (args.calls is not None or args.window_seconds is not None):
        print("forge_budget.py: budget takes --clear, or --calls and --window-seconds", file=sys.stderr)
        return 2
    if not args.clear and (args.calls is None or args.window_seconds is None or args.calls < 1
                           or args.window_seconds <= 0):
        print("forge_budget.py: budget needs --calls and --window-seconds, both above 0", file=sys.stderr)
        return 2
    token = None
    if args.token_env:
        token = environ.get(args.token_env)
        if not token:
            print(f"forge_budget.py: {args.token_env} is unset, so its account isn't known", file=sys.stderr)
            return 2
    budget = Budget(args.host, token, clock=clock, environ=environ)
    if args.clear:
        budget.clear_budget()
        print(f"cleared the set budget of {budget.host} account {budget.account}")
    else:
        budget.set_budget(args.calls, args.window_seconds)
        print(f"set {budget.host} account {budget.account}'s budget to {args.calls} calls in {args.window_seconds:g}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
