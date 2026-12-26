#!/usr/bin/env python3
"""The messaging loop: posts the delivery's questions, answers, replies and the items only the operator clears to the
configured messaging channel, through a `messaging-adapter/1` command (references/config.md).

    python3 -B messaging.py serve --repo <checkout> --state <record> --delivery <key> [--once]

The supervisor starts it as a child when the configuration's `messaging` block names an adapter and, on a shared
record, only on the seat holding `delivery`. Every `pollSeconds` it publishes, then fetches. The channel is a
projection of the journal: only journal facts whose kind the registry gives a `messaging` member, and the operator's
"Needs you" edges, are posted, in the registry's and the wait table's words. No agent posts or reads the channel
itself; this loop is the only path.

It keeps `messaging.jsonl` beside the record, under its own lock: one line per outbound fact or item edge with its
`messageRef` and outcome (`post`, `amend`, `skip`, `failed`), and the home post's; one per inbound `messageRef` with
the journal id it became (`received`) or `dropped`; and the fetch cursor (`cursor`). Before attempting a private
question it binds its marker to the destination and policy (`routing`). A confirmed thread going on hold or
becoming usable again adds one `verification` line without changing the receipt. A transient failure stops the pass,
to be retried from there by the next; a permanent one writes `failed` and the pass goes on. A post whose answer was
lost is settled by the adapter's `markers`: one listed is recorded and not posted again, and one not listed is posted
on the next pass with the same marker.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

CONTRACT = "messaging-adapter/1"
LEDGER = "messaging.jsonl"
LOCK = "messaging.lock"
# An outbound fact or item edge: post, amend, skip or failed. An inbound reply: received (with the journal id it
# became) or dropped (a sender outside the roster, counted). The fetch cursor: cursor.
OUTCOMES = ("post", "amend", "skip", "failed", "received", "dropped", "cursor", "routing", "verification")
# The loop's three automatic replies, each journalled as a message.sent with its `auto` before it is posted.
# What a pass says on a seat that doesn't run the channel now: `serve` ends on it, so the supervisor drops the child.
NOT_HERE = "this seat does not hold delivery"
AUTO_WORDS = {
    "secret": "Your message held a configured secret, so its text was not kept. Revoke that secret now.",
    "session-only": "This question is answered in the lead's session, not here: give your answer to the lead there.",
    "not-listening": "The lead isn't listening right now. It reads this once it runs lead-wait for the {delivery} "
                     "delivery.",
}
ADAPTERS = ("discord",)
LINKS = ("none", "hosted")
FIELDS = ("adapter", "conversation", "tokenEnv", "pollSeconds", "quietSeconds", "roster", "sessionOnly", "link",
          "keepCharacters")
POLL_SECONDS, POLL_LEAST = 15, 5
QUIET_SECONDS, QUIET_LEAST = 300, 60
KEEP_CHARACTERS = 2000
ADAPTER_TIMEOUT_SECONDS = 60
# Statuses retried by a later pass, as the tracker publisher classes them; any other 4xx is permanent.
TRANSIENT = (401, 403, 409, 423, 429)
# The lease lead-wait keeps, and how long it reads as live, as run_delivery.py writes and reads it.
LEAD_WAIT_LEASE = "lead-wait.json"
LEASE_REFRESH_SECONDS = 60
LEASE_LIVE_SECONDS = 180
NEEDS_FILE = "needs-you.json"
TOOL = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(TOOL.parent / "orchestrate-work" / "scripts"))
import journal_words  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tracker_publisher  # noqa: E402


class Transient(Exception):
    """A failure a later pass retries: the pass stops here."""


class AdapterFailure(Exception):
    def __init__(self, message: str, status: int | None):
        super().__init__(message)
        self.status = status


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# -- configuration -------------------------------------------------------------------------

def reasons(registry: dict | None = None) -> list[str]:
    """The operator reasons a question may give, from the registry of kinds."""
    registry = journal_words.load_registry() if registry is None else registry
    return list(registry["types"]["questionReason"]["enum"])


def _number(block: dict, field: str, default: int, least: int, problems: list[str], integer: bool = False) -> int:
    value = block.get(field, default)
    if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)) or value < least:
        problems.append(f"messaging.{field} is {'a whole number' if integer else 'a number of seconds'} of at least "
                        f"{least}, not {value!r}")
        return default
    return value


def settings(own: dict, registry: dict | None = None) -> dict:
    """The `messaging` block of the delivery-flow file: {conf: the block with its defaults, or None when there is
    none, problems: each naming its field}. Nothing here runs the adapter; roster_problem and token_problem need it or
    the environment."""
    if "messaging" not in own or own.get("messaging") is None:
        return {"conf": None, "problems": []}
    block = own["messaging"]
    if not isinstance(block, dict):
        return {"conf": None, "problems": ["messaging must be an object"]}
    problems = [f"messaging.{field} isn't a field the messaging block has ({', '.join(FIELDS)})"
                for field in sorted(set(block) - set(FIELDS))]
    adapter = block.get("adapter")
    if isinstance(adapter, list):
        if not adapter or not all(isinstance(part, str) and part for part in adapter):
            problems.append("messaging.adapter, as an argv, is a non-empty list of non-empty strings")
            adapter = None
    elif adapter not in ADAPTERS:
        problems.append(f"messaging.adapter is {' or '.join(ADAPTERS)}, or an argv list of strings, not {adapter!r}")
        adapter = None
    conversation = block.get("conversation")
    if not isinstance(conversation, str) or not conversation.strip():
        problems.append("messaging.conversation names the destination, a non-empty string")
    token = block.get("tokenEnv")
    if token is not None and (not isinstance(token, str) or not token):
        problems.append(f"messaging.tokenEnv names an environment variable, not {token!r}")
        token = None
    elif token is None and adapter in ADAPTERS:
        problems.append(f"messaging.tokenEnv is required for the {adapter} adapter: it names the variable holding its "
                        "token")
    poll = _number(block, "pollSeconds", POLL_SECONDS, POLL_LEAST, problems)
    quiet = _number(block, "quietSeconds", QUIET_SECONDS, QUIET_LEAST, problems)
    keep = _number(block, "keepCharacters", KEEP_CHARACTERS, 1, problems, integer=True)
    roster = block.get("roster", [])
    if not isinstance(roster, list) or not all(
            isinstance(row, dict) and set(row) == {"sender", "label"}
            and all(isinstance(row[name], str) and row[name].strip() for name in ("sender", "label")) for row in roster):
        problems.append("messaging.roster is a list of {sender, label}, each a non-empty string")
        roster = []
    elif len({row["sender"] for row in roster}) != len(roster):
        problems.append("messaging.roster names a sender twice")
    only = block.get("sessionOnly", [])
    known = reasons(registry)
    if not isinstance(only, list) or not all(isinstance(reason, str) and reason in known for reason in only):
        problems.append(f"messaging.sessionOnly is a list of question reasons ({', '.join(known)})")
        only = []
    link = block.get("link", "none")
    if link not in LINKS:
        problems.append(f"messaging.link is {' or '.join(LINKS)}, not {link!r}")
        link = "none"
    conf = {"adapter": adapter, "conversation": conversation, "tokenEnv": token, "pollSeconds": poll,
            "quietSeconds": quiet, "roster": roster, "sessionOnly": only, "link": link, "keepCharacters": keep}
    return {"conf": conf, "problems": problems}


def roster_problem(conf: dict, described: dict) -> str | None:
    """An empty roster with an adapter that reads replies: nobody would be heard."""
    if described.get("fetch") and not conf["roster"]:
        return ("messaging.roster is empty, and the adapter reads replies, so no reply would ever be heard; list the "
                "operators' sender identities")
    return None


def token_problem(conf: dict, environ: dict | None = None) -> str | None:
    environ = os.environ if environ is None else environ
    name = conf.get("tokenEnv")
    if name and not environ.get(name):
        return f"messaging.tokenEnv names {name}, which is unset; export it"
    return None


def secret_values(root: Path, own: dict, conf: dict | None, environ: dict | None = None) -> list[str]:
    """The configured secrets' values no post may hold: the channel's token, the tracker's, and those the hosted
    view scrubs."""
    environ = os.environ if environ is None else environ
    names = {conf.get("tokenEnv")} if conf else set()
    tracker = own.get("tracker") if isinstance(own.get("tracker"), dict) else {}
    names |= {tracker.get("tokenEnv"), tracker.get("userEnv")}
    views = tracker_publisher._json(root / ".agents/delivery-views.json")
    scrub = views.get("scrubEnv")
    names |= set(name for name in scrub if isinstance(name, str)) if isinstance(scrub, list) else set()
    hosted = views.get("hosted")
    if isinstance(hosted, dict):
        names.add(hosted.get("tokenEnv"))
    return sorted({value for name in names if isinstance(name, str) and name and (value := environ.get(name))})


# -- the adapter ---------------------------------------------------------------------------

class Adapter:
    """One `messaging-adapter/1` command. Each operation prints one JSON object; a failure exits non-zero and prints
    {"error", "httpStatus"}, httpStatus null for a provider never reached."""

    def __init__(self, conf: dict, root: Path, environ: dict | None = None):
        token = ["--token-env", conf["tokenEnv"]] if conf.get("tokenEnv") else []
        if conf["adapter"] == "discord":
            self.prefix = [sys.executable, "-B", str(TOOL / "adapters" / "messaging_discord.py"), *token]
        else:
            self.prefix = [*(os.path.expanduser(part) for part in conf["adapter"]), *token]
        self.root, self.environ = root, environ if environ is not None else dict(os.environ)

    def call(self, *args: str) -> dict:
        try:
            done = subprocess.run([*self.prefix, *args], capture_output=True, text=True, cwd=self.root,
                                  env=self.environ, timeout=ADAPTER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise AdapterFailure(f"{args[0]} timed out after {ADAPTER_TIMEOUT_SECONDS}s", None) from None
        except OSError as error:
            raise AdapterFailure(f"the messaging adapter {self.prefix[0]} could not run: {error}", None) from None
        try:
            answer = json.loads(done.stdout or "null")
        except ValueError:
            answer = None
        if done.returncode == 0 and isinstance(answer, dict):
            return answer
        if done.returncode == 0:
            raise AdapterFailure(f"{args[0]} printed no JSON object (ran {' '.join(self.prefix)})", None)
        status = answer.get("httpStatus") if isinstance(answer, dict) else None
        reason = (answer.get("error") if isinstance(answer, dict) else None) or (done.stderr or done.stdout).strip()[-300:]
        raise AdapterFailure(f"{args[0]}: {reason or f'exited {done.returncode}'}", status)

    def describe(self) -> dict:
        return self.call("describe")

    def _with_body(self, args: list[str], body: str) -> dict:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as handle:
            handle.write(body)
        try:
            return self.call(*args, "--body-file", handle.name)
        finally:
            os.unlink(handle.name)

    def post(self, conversation: str, marker: str, body: str, reply_to: str | None) -> str:
        answer = self._with_body(["post", "--conversation", conversation, "--marker", marker,
                                  *(["--reply-to", reply_to] if reply_to else [])], body)
        ref = answer.get("messageRef")
        if not isinstance(ref, str) or not ref:
            raise AdapterFailure("post printed no messageRef", None)
        return ref

    def amend(self, ref: str, body: str) -> None:
        self._with_body(["amend", "--message", ref], body)

    def fetch(self, conversation: str, roots: list[str], after: str | None) -> tuple[list[dict], str | None]:
        answer = self.call("fetch", "--conversation", conversation, "--roots", ",".join(roots),
                           *(["--after", after] if after else []))
        messages = [message for message in answer.get("messages") or [] if isinstance(message, dict)
                    and all(isinstance(message.get(name), str) for name in ("messageRef", "senderRef", "replyTo"))]
        cursor = answer.get("cursor")
        return messages, cursor if isinstance(cursor, str) else None

    def markers(self, conversation: str, reply_to: str | None) -> dict[str, str]:
        answer = self.call("markers", "--conversation", conversation, *(["--reply-to", reply_to] if reply_to else []))
        if not isinstance(answer.get("markers"), list):
            raise AdapterFailure("missing notification markers", None)
        found, refs = {}, set()
        for row in answer["markers"]:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k]
                                                    for k in ("marker", "messageRef")):
                raise AdapterFailure("incomplete notification marker", None)
            stamp, ref = row["marker"], row["messageRef"]
            if stamp in found or ref in refs:
                raise AdapterFailure("ambiguous notification markers", None)
            found[stamp] = ref
            refs.add(ref)
        return found


def transient(status: int | None) -> bool:
    return status is None or status >= 500 or status in TRANSIENT or not 400 <= status < 500


# -- the ledger ----------------------------------------------------------------------------

@contextlib.contextmanager
def ledger_lock(state_dir: Path, wait: bool):
    """The ledger's lock. Yields whether it was taken: a try (wait=False) yields False while another holds it."""
    with open(state_dir / LOCK, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def read_ledger(state_dir: Path) -> list[dict]:
    path = state_dir / LEDGER
    if not path.exists():
        return []
    lines = []
    for text in path.read_text(encoding="utf-8").splitlines():
        # A line a crash cut short is ignored: its post is settled again by its marker.
        with contextlib.suppress(ValueError):
            line = json.loads(text)
            if isinstance(line, dict) and line.get("outcome") in OUTCOMES:
                lines.append(line)
    return lines


def append_ledger(state_dir: Path, line: dict) -> dict:
    if line.get("outcome") not in OUTCOMES or not isinstance(line.get("init"), str):
        raise ValueError(f"a ledger line names the record's init id and one of {', '.join(OUTCOMES)}")
    line = {**line, "at": now()}
    with open(state_dir / LEDGER, "a", encoding="utf-8") as ledger:
        ledger.write(tracker_publisher._fresh_line(state_dir / LEDGER) + json.dumps(line, ensure_ascii=True,
                                                                                  sort_keys=True) + "\n")
        ledger.flush()
        os.fsync(ledger.fileno())
    return line


def failed_lines(state_dir: Path) -> list[dict]:
    """The ledger's `failed` lines: what "Needs you" lists, as it lists the tracker ledger's."""
    return [line for line in read_ledger(state_dir) if line["outcome"] == "failed"]


def marker(delivery: str, init: str, what: str) -> str:
    """A post's marker: short, opaque, and the same on every pass, so an uncertain post is found again."""
    return "rd-" + hashlib.sha256(f"{delivery}\n{init}\n{what}".encode()).hexdigest()[:20]


# -- what is posted ------------------------------------------------------------------------

def lease_live(state_dir: Path, at: float) -> bool:
    """Whether lead-wait's lease is live at `at`, as run_delivery's lead_listener says: its pid alive, its `updatedAt`
    under LEASE_LIVE_SECONDS old, the process that started it still there, by pid and start time, when the lease records
    one, and not a `--follow` listener Claude Code started, or no host is named for, whose wakes may reach nobody."""
    try:
        lease = json.loads((state_dir / LEAD_WAIT_LEASE).read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(lease, dict) or not isinstance(lease.get("pid"), int) or isinstance(lease["pid"], bool):
        return False
    if lease.get("follow") and lease.get("host", "claude-code") == "claude-code":
        return False
    updated = None
    for pattern in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        with contextlib.suppress(TypeError, ValueError):
            updated = datetime.datetime.strptime(lease.get("updatedAt"), pattern).replace(
                tzinfo=datetime.timezone.utc).timestamp()
            break
    if updated is None or not -LEASE_REFRESH_SECONDS <= at - updated < LEASE_LIVE_SECONDS:
        return False
    return pid_alive(lease["pid"]) and not parent_gone(lease.get("parent"))


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def process_started(pid: int) -> str | None:
    """When the process with this pid started, as ps says it, in UTC and the C locale, as run_delivery reads it."""
    done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=False,
                          env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    return done.stdout.strip() or None


def parent_gone(parent: object) -> bool:
    """Whether the lease's starting process is gone, as run_delivery's parent_gone says: re-parented to pid 1 (unless
    the lease says pid 1 started it, when its start time judges it), ended, or its pid now naming a process that
    started at another time. A lease without one, from an older generation, has none to lose."""
    if not isinstance(parent, dict):
        return False
    pid = parent.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid < 1:
        return False
    started = parent.get("started")
    if pid == 1:
        return parent.get("starter") is not True or (isinstance(started, str) and process_started(1) != started)
    return not pid_alive(pid) if not isinstance(started, str) else process_started(pid) != started


def said(entry: dict, registry: dict) -> str:
    """What a post says of its entry: the kind's head and line in the registry's words."""
    try:
        made = journal_words.words(entry, registry)
    except journal_words.WordsError:
        return entry["kind"]
    return made["head"] + (f"\n\n{made['line']}" if made["line"] else "")


def item_words(item: dict) -> str:
    """An item's post: its headline, why and what clears it, worded for a reader with no seat where it has that."""
    words = item.get("saidAll") or item.get("said") or {}
    parts = [words.get(name) for name in ("headline", "why", "clears")]
    text = "\n\n".join(part for part in parts if isinstance(part, str) and part.strip())
    return text or str(item.get("text") or item.get("kind") or "An item waits on the operator")


def item_identity(item: dict) -> str:
    return "\n".join(str(item.get(name) or "") for name in ("kind", "source", "subject", "lane"))


def cut(body: str, limit: int | None, delivery: str, journal_id: int | None) -> str:
    """A body within the adapter's postLimit: whole when it fits, else cut, ending with a pointer to the record."""
    if limit is None or len(body) <= limit:
        return body
    where = f", journal entry {journal_id}" if journal_id is not None else ""
    pointer = f"\n\n[Cut to {limit} characters; the rest is in the {delivery} delivery record{where}.]"
    return body[:max(0, limit - len(pointer))] + pointer[:limit]


class Loop:
    """One messaging loop over one record. `pass_once` publishes what is due; `serve` passes every pollSeconds.

    `clock` gives the time in epoch seconds, so a test drives Not listening; `needs` gives this pass's "Needs you"
    items, worded; `hosted_url` the hosted view's address, or None; `runs_here` whether this seat runs the channel
    now, and `seat` this seat on a shared record."""

    def __init__(self, state_dir: Path, delivery: str, conf: dict, adapter, *, secrets: list[str] | None = None,
                 clock: Callable[[], float] = time.time, needs: Callable[[], list[dict] | None] | None = None,
                 hosted_url: Callable[[], str | None] | None = None, registry: dict | None = None,
                 runs_here: Callable[[], bool] | None = None, seat: str | None = None):
        self.state_dir, self.delivery, self.conf, self.adapter = state_dir, delivery, conf, adapter
        # On a shared record: whether this seat holds delivery and has taken what was carried to it, read under the
        # ledger's lock on every pass, so a pass that reaches the lock after a handover posts and fetches nothing; and
        # this seat, whose own `seat:`-scoped items are the only ones it posts.
        self.runs_here = runs_here
        self.seat = seat
        self.secrets = list(secrets or [])
        self.clock = clock
        self.needs = needs if needs is not None else lambda: read_needs(state_dir)
        self.hosted_url = hosted_url or (lambda: None)
        self.registry = journal_words.load_registry() if registry is None else registry
        # Not listening counts from the last lease this loop saw live, or from its own start: neither is kept across
        # a restart, so a restarted loop waits a full quietSeconds.
        self.started = clock()
        self.last_live: float | None = None
        self.limit: int | None = None
        self.can_fetch: bool | None = None
        self.posted = 0
        self.heard = 0
        self.private = False
        # Whether this stretch of not listening has had its one `auto: not-listening` reply.
        self.quiet_replied = False

    # Not listening.

    def not_listening(self) -> bool:
        """Whether the lead has not been listening: no lease live now, and none live for quietSeconds, counted from
        the last one this loop saw, or from its start."""
        at = self.clock()
        if lease_live(self.state_dir, at):
            self.last_live = at
            self.quiet_replied = False
            return False
        since = self.last_live if self.last_live is not None else self.started
        return at - since >= self.conf["quietSeconds"]

    # The pass.

    def pass_once(self) -> str:
        """Publish what is due, in journal order after the home post. Returns what it did, for the log."""
        quiet = self.not_listening()
        journal = sorted(read_journal(self.state_dir), key=lambda entry: entry["id"])
        if not journal:
            return "nothing journalled yet"
        with ledger_lock(self.state_dir, wait=False) as taken:
            if not taken:
                return "another holds the ledger"
            ready = self.runs_here() if self.runs_here is not None else runs_here(self.state_dir)
            if not ready:
                return NOT_HERE
            try:
                self.publish(journal, quiet)
                self.listen(quiet)
            except Transient as error:
                if self.private:
                    return "stopped, to retry: check the original notification route with the lead. Monitor Needs you."
                return f"stopped, to retry: {error}"
        held = " Check the original notification route for held questions." if self.held else ""
        return f"posted {self.posted}, heard {self.heard}" + held

    def publish(self, journal: list[dict], quiet: bool) -> None:
        self.init = tracker_publisher.init_id(journal)
        self.questions = {e["id"]: e for e in journal if e["kind"] == "question.asked" and e["data"].get("private")}
        self.answers = {e["id"]: e["data"]["question"] for e in journal if e["kind"] == "question.answered"
                        and e["data"]["question"] in self.questions}
        self.private = bool(self.questions)
        self.held, self.keep_cursor = set(), False
        self.origins = {entry["id"]: entry["origin"] for entry in journal if isinstance(entry.get("origin"), dict)}
        self.lines = [line for line in read_ledger(self.state_dir) if line.get("init") == self.init]
        self.known: dict[str | None, dict[str, str]] = {}
        by_id = {entry["id"]: entry for entry in journal}
        if self.private:
            self.check_routes(by_id)
        if self.limit is None:
            described = self.describe()
            self.limit, self.can_fetch = described.get("postLimit"), bool(described.get("fetch"))
        if self.home() is None:
            self.post_home()
        kinds = self.registry["kinds"]
        for entry in journal:
            rule = (kinds.get(entry["kind"]) or {}).get("messaging")
            if rule:
                self.publish_fact(entry, rule, by_id)
        self.publish_items(quiet)

    def check_routes(self, by_id):
        """Hold the whole destination on a switch and only the affected threads on a policy change."""
        import decisions
        if not decisions.trusted_receiver(self.adapter.root, self.state_dir, self.delivery, self.conf):
            raise Transient("check the original lead's notification route")
        self.route = decisions.model.digest(self.conf)
        self.destination = decisions.destination(self.conf)
        self.routed = {}
        for line in self.lines:
            if line["outcome"] != "routing":
                continue
            stamp = line.get("marker")
            if (line.get("destination") != self.destination or not isinstance(stamp, str) or not stamp
                    or not isinstance(line.get("route"), str) or stamp in self.routed):
                raise Transient("unconfirmed notification destination")
            self.routed[stamp] = line["route"]
        confirmed = {}
        for number, entry in self.questions.items():
            post = decisions.question_post(self.lines, self.delivery, self.init, entry, self.conf)
            if post is None:
                self.held.add(number)
                # Incomplete proof can be restored. Keep this policy's place until its thread is readable again.
                stamp = decisions.question_marker(self.delivery, self.init, entry)
                if self.routed.get(stamp, self.route) == self.route:
                    self.keep_cursor = True
            elif post.get("outcome") == "post":
                confirmed[number] = post

        # Earlier public questions can have been posted before the first private question. Only a
        # resolved one can carry over. Its thread still has to match the original journal marker.
        roots = dict(confirmed)
        for entry in by_id.values():
            if entry["kind"] == "question.answered" and entry["id"] not in self.answers:
                number = entry["data"]["question"]
                post = self.fact_line(number, "post")
                if post and post["outcome"] == "post":
                    roots[number] = post

        # The backing account can change behind identical settings. Read its root markers once this
        # pass before using the home, a cursor, or any previously confirmed question.
        home = self.home()
        verified = {}
        try:
            if home and self.settled("home", None) != home:
                raise Transient("unconfirmed notification destination")
            for number, post in roots.items():
                what, ref = self.stamp_of(number), post.get("messageRef")
                if (ref and "replyTo" not in post and post.get("marker") == marker(self.delivery, self.init, what)
                        and self.settled(what, None) == ref):
                    verified[number] = ref
                else:
                    self.held.add(number)
                    self.keep_cursor = True
            if not home and any(l["outcome"] in ("post", "cursor", "received", "dropped") for l in self.lines):
                if not self.can_retry_home(verified, by_id):
                    raise Transient("missing notification home")
        except Transient:
            for post in confirmed.values():
                self.verify_thread(post, held=True)
            raise
        for number, post in confirmed.items():
            self.verify_thread(post, held=number not in verified)

    def can_retry_home(self, verified, by_id):
        """If the first home failed, a confirmed question can still identify the original destination."""
        attempts = [line for line in self.lines if line.get("home")]
        if not attempts or not verified:
            return False
        stamp = marker(self.delivery, self.init, "home")
        if any(line["outcome"] != "failed" or line.get("marker") != stamp
               or "messageRef" not in line or line["messageRef"] is not None for line in attempts):
            return False
        roots = {}
        for line in self.lines:
            if line["outcome"] in ("cursor", "received", "dropped"):
                return False  # Fetching requires a home. This ledger has lost its original receipt.
            if line["outcome"] != "post":
                continue
            number, ref = line.get("journal"), line.get("messageRef")
            if (type(number) is not int or number not in by_id or not isinstance(ref, str) or not ref
                    or self.fact_line(number, "post") is not line):
                return False
            entry = by_id[number]
            if entry["kind"] == "question.asked":
                if number not in verified and number not in self.questions:
                    return False
                roots[number] = ref
                continue
            # An earlier reply belongs to one particular question. Never probe a held sibling.
            parent = entry["data"].get("question" if entry["kind"] == "question.answered" else "inReplyTo")
            what = self.stamp_of(number)
            if (parent not in roots or line.get("replyTo") != roots[parent]
                    or line.get("marker") != marker(self.delivery, self.init, what)):
                return False
            if parent in verified and self.settled(what, verified[parent]) != ref:
                return False
        return True

    def verify_thread(self, post, *, held):
        import decisions
        if decisions.thread_held(self.lines, post) != held:
            self.write(outcome="verification", marker=post["marker"], route=self.route, held=held)

    def describe(self) -> dict:
        try:
            return self.adapter.describe()
        except AdapterFailure as failure:
            raise Transient(f"describe: {failure}") from None

    # The ledger's view.

    def write(self, **line) -> dict:
        written = append_ledger(self.state_dir, {"init": self.init, **line})
        self.lines.append(written)
        return written

    def stamp_of(self, journal_id: int) -> str:
        """What a fact's marker names: its origin on a shared record, the same on every seat, else its journal id."""
        origin = self.origins.get(journal_id)
        return f"{origin['seat']}.{origin['seq']}" if origin else f"j{journal_id}"

    def home(self) -> str | None:
        return next((line.get("messageRef") for line in self.lines if line.get("home") and line["outcome"] == "post"),
                    None)

    def fact_line(self, journal_id: int, action: str) -> dict | None:
        return next((line for line in self.lines if line.get("journal") == journal_id and line.get("action") == action),
                    None)

    def fact_ref(self, journal_id: int) -> str | None:
        if journal_id in self.held:
            return None
        line = self.fact_line(journal_id, "post")
        return line.get("messageRef") if line and line["outcome"] == "post" else None

    # Posting.

    def checked(self, body: str, journal_id: int | None) -> tuple[str, str | None]:
        """The body as sent, and why it can't be: a configured secret's value anywhere in it."""
        if any(secret in body for secret in self.secrets):
            return body, "it holds a configured secret's value"
        if self.private and self.limit is not None and len(body) > self.limit:
            question = self.questions.get(self.answers.get(journal_id, journal_id))
            if question:
                action = "Answered." if journal_id in self.answers else "Ask the lead."
                short = f"{self.question_label(question)} · {action}"
                if len(short) > self.limit:
                    return "", "The notification limit cannot fit the question reference. Check Needs you with the lead."
                if any(secret in short for secret in self.secrets):
                    return "", "it holds a configured secret's value"
                return short, None
        return cut(body, self.limit, self.delivery, journal_id), None

    def settled(self, what: str, parent: str | None) -> str | None:
        """The messageRef of a post already made with this marker under `parent`, read once a pass from markers."""
        if parent not in self.known:
            try:
                self.known[parent] = self.adapter.markers(self.conf["conversation"], parent)
            except AdapterFailure as failure:
                raise Transient(f"markers: {failure}") from None
        return self.known[parent].get(marker(self.delivery, self.init, what))

    def send(self, what: str, body: str, parent: str | None, journal_id: int | None) -> tuple[str, str | None, str]:
        """Post once: (outcome, messageRef, reason). A post its marker shows made is recorded, not posted again."""
        body, refused = self.checked(body, journal_id)
        if refused:
            return "failed", None, refused
        made = self.settled(what, parent)
        if made:
            return "post", made, "settled by its marker"
        stamp = marker(self.delivery, self.init, what)
        try:
            ref = self.adapter.post(self.conf["conversation"], stamp, body, parent)
        except AdapterFailure as failure:
            if transient(failure.status):
                raise Transient(f"post: {failure}") from None
            return "failed", None, self.failure_reason(failure)
        if self.private and parent is None and ref in self.known[parent].values():
            raise Transient("ambiguous notification reference")
        self.known.setdefault(parent, {})[stamp] = ref
        self.posted += 1
        return "post", ref, ""

    def change(self, ref: str, body: str, journal_id: int | None) -> tuple[str, str]:
        body, refused = self.checked(body, journal_id)
        if refused:
            return "failed", refused
        try:
            self.adapter.amend(ref, body)
        except AdapterFailure as failure:
            if transient(failure.status):
                raise Transient(f"amend: {failure}") from None
            return "failed", self.failure_reason(failure)
        return "amend", ""

    def failure_reason(self, failure):
        return "Notification failed. Check the original route with the lead." if self.private else str(failure)

    def home_body(self) -> str:
        text = (f"The {self.delivery} delivery: the lead's questions to the operator, their answers, and what waits "
                "on the operator are posted here. Reply in a question's thread to answer it; a reply that is exactly "
                "one of its option ids chooses that option.")
        url = self.hosted_url() if self.conf["link"] == "hosted" else None
        return text + (f"\n\nLive view: {url}" if url else "")

    def post_home(self) -> None:
        """Tried on every pass while none is posted, so a record whose first home post failed still gets one; a
        failure the same as the last one writes no new line, so "Needs you" lists it once."""
        outcome, ref, reason = self.send("home", self.home_body(), None, None)
        last = next((line for line in reversed(self.lines) if line.get("home")), None)
        if outcome == "failed" and last is not None and last["outcome"] == "failed" and last.get("reason") == reason:
            return
        self.write(home=True, outcome=outcome, messageRef=ref, marker=marker(self.delivery, self.init, "home"),
                   **({"reason": reason} if reason else {}))

    def question_label(self, entry: dict) -> str:
        import decisions
        return f"{self.delivery} · {decisions.question_reference(self.delivery, self.init, entry)}"

    def question_body(self, entry: dict) -> str:
        text = said(entry, self.registry)
        if entry["data"].get("private"):
            return f"{self.question_label(entry)}\n\n{text}"
        options = entry["data"].get("options") or []
        if options:
            text += "\n\n" + "\n".join(f"{option['id']}: {option['label']}" for option in options)
        return text

    def fact_body(self, entry: dict) -> str:
        if entry["kind"] == "question.asked":
            return self.question_body(entry)
        if entry["kind"] == "question.answered":
            if entry["id"] in self.answers:
                asked = self.questions[self.answers[entry["id"]]]
                return f"{self.question_label(asked)} · Answer recorded with the lead."
            return f"Recorded: {said(entry, self.registry)}"
        return said(entry, self.registry)

    def parent_of(self, entry: dict, rule: dict, by_id: dict) -> tuple[bool, str | None]:
        """Where the fact's post goes: (known, messageRef or None for the top of the conversation). Unknown when the
        post it replies to was never made."""
        posts = rule["posts"]
        if posts == "root":
            return True, None
        if posts == "home":
            return True, self.home()
        named = entry["data"].get("question" if posts == "question" else "inReplyTo")
        target = by_id.get(named)
        if target is None:
            return False, None
        if target["kind"] == "message.received":
            # The loop's own post that message replied to, read from the journal and from nowhere else.
            ref = target["data"].get("replyTo")
            question = target["data"].get("question")
            if self.private and ref != (self.fact_ref(question) if question is not None else self.home()):
                return False, None
            return isinstance(ref, str) and bool(ref), ref
        ref = self.fact_ref(named)
        return ref is not None, ref

    def publish_fact(self, entry: dict, rule: dict, by_id: dict) -> None:
        journal_id = entry["id"]
        if self.held:
            target = by_id.get(entry["data"].get("inReplyTo"), entry)
            if target["data"].get("question", target["id"]) in self.held:
                return  # Hold replies and amendments without writing a permanent skip.
        if rule["posts"] == "home" and self.home() is None:
            return  # It waits for the home post, which every pass tries again.
        if self.fact_line(journal_id, "post") is None:
            known, parent = self.parent_of(entry, rule, by_id)
            if not known:
                self.write(journal=journal_id, action="post", outcome="skip", reason="the post it replies to was never made")
            else:
                stamp = marker(self.delivery, self.init, self.stamp_of(journal_id))
                proof = {}
                made = None
                if journal_id in self.questions or journal_id in self.answers:
                    made = self.settled(self.stamp_of(journal_id), parent)
                if journal_id in self.questions:
                    proof["route"] = self.route
                    if stamp not in self.routed:
                        if made:
                            # A marker without an attempt or receipt cannot prove which roster sent the question.
                            self.held.add(journal_id)
                            self.keep_cursor = True
                            return
                        self.write(outcome="routing", marker=stamp, route=self.route, destination=self.destination)
                        self.routed[stamp] = self.route
                if made:
                    # A verified attempt already landed. New limits and secret checks apply to new sends.
                    outcome, ref, reason = "post", made, "settled by its marker"
                else:
                    outcome, ref, reason = self.send(self.stamp_of(journal_id), self.fact_body(entry), parent, journal_id)
                self.write(journal=journal_id, action="post", outcome=outcome, messageRef=ref,
                           marker=stamp,
                           **proof, **({"replyTo": parent} if parent else {}), **({"reason": reason} if reason else {}))
        amends = rule.get("amends")
        if amends and self.fact_line(journal_id, "amend") is None:
            if amends == "home":
                target, body = self.home(), f"{self.home_body()}\n\n{said(entry, self.registry)}"
            else:
                asked = by_id.get(entry["data"].get("question"))
                target = self.fact_ref(asked["id"]) if asked else None
                if journal_id in self.answers:
                    body = self.fact_body(entry)
                else:
                    body = (f"{self.question_body(asked)}\n\nAnswered: journal entry {journal_id}." if asked else "")
            if target is None:
                self.write(journal=journal_id, action="amend", outcome="skip", reason="the post it amends was never made")
            else:
                outcome, reason = self.change(target, body, journal_id)
                self.write(journal=journal_id, action="amend", outcome=outcome, messageRef=target,
                           **({"reason": reason} if reason else {}))

    # Operator items.

    def open_items(self) -> dict[str, dict]:
        """Each item whose last edge is its appearing: identity -> that line."""
        opened: dict[str, dict] = {}
        for line in self.lines:
            if "item" in line:
                if line.get("edge") == "appear":
                    opened[line["item"]] = line
                else:
                    opened.pop(line["item"], None)
        return opened

    def due_items(self, needs: list[dict], quiet: bool, opened: dict[str, dict]) -> dict[str, dict]:
        """The items posted to the channel this pass: each the operator clears, but a question, whose own post
        stands for it; and the lead's listener item, once the lead has not been listening, and while it stays listed
        once posted, so a restarted loop's own quiet stretch doesn't call it cleared."""
        due = {}
        self.elsewhere = set()
        for item in needs:
            identity = item_identity(item)
            scope = item.get("scope") or ""
            if scope.startswith("seat:") and scope[len("seat:"):] != self.seat:
                # Another seat's own item: posted only while that seat holds delivery, and, where that seat posted it
                # before passing delivery on, left standing while it stays listed.
                self.elsewhere.add(identity)
                continue
            if (item.get("who") == "operator" and item.get("kind") != "question") or (
                    item.get("kind") == "listener" and (quiet or identity in opened)):
                due[identity] = item
        return due

    def publish_items(self, quiet: bool) -> None:
        # "Needs you" is read once a pass, so an item is judged on one sample; with no running list, nothing moves.
        needs = self.needs()
        if needs is None:
            return
        if self.home() is None:
            return  # Items reply to the home post: they wait for it, which every pass tries again.
        opened = self.open_items()
        due = self.due_items(needs, quiet, opened)
        home = self.home()
        for identity, item in due.items():
            if identity in opened:
                continue
            seq = sum(1 for line in self.lines if line.get("item") == identity and line.get("edge") == "appear") + 1
            what = f"item\n{identity}\n{seq}"
            body = item_words(item)
            outcome, ref, reason = self.send(what, body, home, None)
            self.write(item=identity, edge="appear", seq=seq, outcome=outcome, messageRef=ref, body=body,
                       marker=marker(self.delivery, self.init, what), **({"reason": reason} if reason else {}))
        for identity, line in opened.items():
            if identity in due or identity in self.elsewhere:
                continue
            if line["outcome"] != "post":
                self.write(item=identity, edge="clear", outcome="skip", reason="its post was never made")
                continue
            outcome, reason = self.change(line["messageRef"], f"{line.get('body', '')}\n\nCleared.".strip(), None)
            self.write(item=identity, edge="clear", outcome=outcome, messageRef=line["messageRef"],
                       **({"reason": reason} if reason else {}))


    # Inbound.

    def listen(self, quiet: bool) -> None:
        """Fetch the replies to the loop's own top-level posts since the cursor and journal each roster one as a
        message.received, with at most one automatic reply; then journal any `auto: secret` or `auto: session-only`
        reply a stopped pass left owed. `quiet` was sampled before anything from this fetch is journalled."""
        fresh: list[int] = []
        if self.can_fetch and self.home() is not None:
            journal = sorted(read_journal(self.state_dir), key=lambda entry: entry["id"])
            roots = [self.home(), *(ref for entry in journal if entry["kind"] == "question.asked"
                                    and (ref := self.fact_ref(entry["id"])))]
            # A policy that cannot read an older thread must not advance that thread's cursor.
            cursor = next((line["cursor"] for line in reversed(self.lines) if line["outcome"] == "cursor"
                           and (not self.private or line.get("route") == self.route)), None)
            try:
                messages, after = self.adapter.fetch(self.conf["conversation"], roots, cursor)
            except AdapterFailure as failure:
                raise Transient(str(failure)) from None  # The adapter's failure names its operation.
            fresh = [number for message in messages if (not self.private or message["replyTo"] in roots)
                     and (number := self.hear(message, journal)) is not None]
            if not self.keep_cursor and after is not None and after != cursor:
                self.write(cursor=after, outcome="cursor", **({"route": self.route} if self.private else {}))
        # A message gets at most one automatic reply: a secret's, else a session-only question's, else, once a
        # stretch, not listening, naming the oldest message of this fetch that has no other.
        replied = self.owed(sorted(read_journal(self.state_dir), key=lambda entry: entry["id"]))
        waiting = [number for number in fresh if number not in replied]
        if quiet and waiting and not self.quiet_replied:
            self.reply("not-listening", waiting[0])
            self.quiet_replied = True

    def roster(self) -> dict[str, str]:
        return {row["sender"]: row["label"] for row in self.conf["roster"]}

    def hear(self, message: dict, journal: list[dict]) -> int | None:
        """One fetched reply: dropped and counted from outside the roster, skipped once heard, and otherwise journalled.
        Returns the journal id of a message this fetch journalled, else None."""
        asked = next((entry for entry in journal if entry["kind"] == "question.asked"
                      and self.fact_ref(entry["id"]) == message["replyTo"]), None)
        private = asked and asked["data"].get("private")
        ref = message["messageRef"]
        if private:
            # A provider reference can itself contain the sender's identity.
            ref = "private-" + hashlib.sha256(ref.encode()).hexdigest()
        if any(line.get("inbound") == ref for line in self.lines):
            return None
        label = self.roster().get(message["senderRef"])
        if label is None:
            self.write(inbound=ref, outcome="dropped", senderRef="private" if private else message["senderRef"])
            return None
        known = next((entry for entry in journal if entry["kind"] == "message.received"
                      and entry["data"].get("messageRef") == ref), None)
        if known is not None:
            # Journalled by a pass stopped before its ledger line: the line is written, not the message again.
            self.write(inbound=ref, outcome="received", journal=known["id"])
            return None
        text = message.get("text") if isinstance(message.get("text"), str) else ""
        data: dict = {"sender": label, "senderRef": message["senderRef"], "messageRef": ref,
                      "replyTo": message["replyTo"], "truncated": False}
        if any(secret in text for secret in self.secrets):
            data["withheld"] = "secret"
        else:
            keep = self.conf["keepCharacters"]
            data["text"], data["truncated"] = text[:keep], len(text) > keep
        if asked is not None:
            data["question"] = asked["id"]
            offered = [option["id"] for option in asked["data"].get("options") or []]
            chosen = next((option for option in offered if option.casefold() == text.strip().casefold()), None)
            if chosen is not None and "withheld" not in data:
                data["choice"] = chosen
            if private:
                import decisions
                try:
                    data = decisions.keep_message(self.state_dir, asked, data, self.conf)
                except (OSError, ValueError, TypeError, KeyError):
                    raise Transient("private reply unavailable, check the lead's record") from None
        number = journal_fact(self.state_dir, "message.received", data)
        self.write(inbound=ref, outcome="received", journal=number)
        self.heard += 1
        return number

    def reply(self, auto: str, message_id: int) -> None:
        text = AUTO_WORDS[auto].format(delivery=self.delivery)
        journal_fact(self.state_dir, "message.sent", {"text": text, "inReplyTo": message_id, "auto": auto})

    def owed(self, journal: list[dict]) -> set[int]:
        """The `auto: secret` or `auto: session-only` reply each journalled message is owed while no automatic reply
        names it, so a pass stopped between the message and its reply journals the reply on the next. Not listening is
        decided only on the pass that fetches a message, and is never owed later."""
        answered = {entry["data"]["inReplyTo"] for entry in journal
                    if entry["kind"] == "message.sent" and entry["data"].get("auto")}
        reasons = {entry["id"]: entry["data"]["reason"] for entry in journal if entry["kind"] == "question.asked"}
        for entry in journal:
            if (entry["kind"] != "message.received" or entry["id"] in answered
                    or entry["data"].get("question") in self.held):
                continue
            if entry["data"].get("withheld") == "secret":
                self.reply("secret", entry["id"])
                answered.add(entry["id"])
            elif reasons.get(entry["data"].get("question")) in self.conf["sessionOnly"]:
                self.reply("session-only", entry["id"])
                answered.add(entry["id"])
        return answered


# A `delivery` handover carries the ledger in the giver's partition. Journal ids are each seat's own, so a carried line
# names its entry by origin, and the taker writes it back under its own id for that origin.

def carried_ledger(state_dir: Path, journal: list[dict]) -> list[dict] | None:
    """This seat's ledger as a handover carries it, each journal id as its entry's origin; None with no ledger."""
    if not (state_dir / LEDGER).is_file():
        return None
    origins = {entry["id"]: entry["origin"] for entry in journal if isinstance(entry.get("origin"), dict)}
    carried = []
    for line in read_ledger(state_dir):
        line = dict(line)
        if "journal" in line:
            origin = origins.get(line.pop("journal"))
            if origin is None:
                continue  # An entry with no origin can't be named on another seat.
            line["origin"] = {"seat": origin["seat"], "seq": origin["seq"]}
        carried.append(line)
    return carried


def taken_ledger(carried: list[dict] | None, journal: list[dict]) -> list[dict] | None:
    """The carried ledger under this seat's journal ids, or None while an entry it names has not arrived here."""
    if carried is None:
        return []
    local = {(entry["origin"]["seat"], entry["origin"]["seq"]): entry["id"]
             for entry in journal if isinstance(entry.get("origin"), dict)}
    taken = []
    for line in carried:
        line = dict(line)
        if "origin" in line:
            number = local.get((line["origin"].get("seat"), line["origin"].get("seq")))
            if number is None:
                return None
            del line["origin"]
            line["journal"] = number
        taken.append(line)
    return taken


def write_ledger(state_dir: Path, lines: list[dict]) -> None:
    """Replace the ledger with ``lines``, under the ledger's lock the caller holds."""
    path = state_dir / LEDGER
    staged = path.with_name(f".{LEDGER}.{os.getpid()}")
    staged.write_text("".join(json.dumps(line, ensure_ascii=True, sort_keys=True) + "\n" for line in lines), encoding="utf-8")
    os.replace(staged, path)


def journal_fact(state_dir: Path, kind: str, data: dict) -> int:
    import delivery_state
    return delivery_state.append_journal(state_dir, kind=kind, data=data)["id"]


def read_journal(state_dir: Path) -> list[dict]:
    import delivery_state
    return delivery_state.read_journal(state_dir)


def read_needs(state_dir: Path) -> list[dict] | None:
    """This pass's "Needs you" items, as the supervisor last wrote them; None while it isn't running or hasn't written a
    list, which says nothing about what waits: no item is posted or cleared on it."""
    written = tracker_publisher._json(state_dir / NEEDS_FILE)
    items = written.get("items") if written.get("running") is True else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else None


# -- the command ---------------------------------------------------------------------------

def hosted_link(root: Path, delivery: str) -> Callable[[], str | None]:
    def url() -> str | None:
        with contextlib.suppress(Exception):
            import run_delivery
            return run_delivery.hosted_info(run_delivery.Config(root, delivery)).get("url")
        return None
    return url


def runs_here(state_dir: Path) -> bool:
    """Whether this machine runs the channel now: on an unshared record always; on a shared one only where this seat
    holds delivery and has taken what was carried to it, as run-delivery's publishers judge it."""
    import delivery_state
    try:
        return delivery_state._collab().delivery_taken(state_dir) is not False
    except (delivery_state.StateError, OSError, ValueError):
        return True


def own_seat(state_dir: Path) -> str | None:
    import delivery_state
    try:
        collab = delivery_state.collab_of(delivery_state.read_state(state_dir))
        return delivery_state.local_seat(state_dir, collab["key"]) if collab else None
    except (delivery_state.StateError, OSError, ValueError):
        return None


def serve(args) -> int:
    root, state_dir = Path(args.repo).resolve(), Path(args.state).resolve()
    own, _named = tracker_publisher.own_config(root)
    found = settings(own)
    if found["conf"] is None or found["problems"]:
        print(f"{now()} messaging: not configured: {'; '.join(found['problems']) or 'no messaging block'}", flush=True)
        return 2
    conf = found["conf"]
    problem = token_problem(conf)
    if problem:
        print(f"{now()} messaging: {problem}", flush=True)
        return 2
    loop = Loop(state_dir, args.delivery, conf, Adapter(conf, root),
                secrets=secret_values(root, own, conf), hosted_url=hosted_link(root, args.delivery),
                runs_here=lambda: runs_here(state_dir), seat=own_seat(state_dir))
    while (state_dir / "state.json").is_file():
        said = loop.pass_once()
        print(f"{now()} messaging: {said}", flush=True)
        if args.once or said == NOT_HERE:
            # Passed on: this loop ends, and a later take starts a fresh one, which waits a full quietSeconds.
            break
        time.sleep(conf["pollSeconds"])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("serve", help="publish to the channel every pollSeconds")
    run.add_argument("--repo", required=True)
    run.add_argument("--state", required=True)
    run.add_argument("--delivery", required=True)
    run.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    return serve(args)


if __name__ == "__main__":
    sys.exit(main())
