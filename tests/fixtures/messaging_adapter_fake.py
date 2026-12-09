"""A file-backed `messaging-adapter/1` command for tests. It reaches no provider.

Run it as the configured `argv` adapter, its state file named before the operation:

    python3 tests/fixtures/messaging_adapter_fake.py --state STATE.json describe

or call `run([...])` in process, which returns the exit status and the printed object.
Every call is recorded in the state with its arguments and, for `post` and `amend`,
the body it read. The state file is created on first use.

Tests drive the far side through `FakeChannel`, which records what a member writes:
`reply` puts a member's message in a post's thread, `reply_later` records one that
lands while the next `fetch` is reading another thread, and `fail` scripts the next
answers of an operation. The adapter's own identity is `FAKE_SELF`; its posts are
never fetched.

The fake keeps the contract's shapes and promises exactly and nothing more:

- `describe` prints `{"postLimit", "fetch"}` from the state's settings (2,000 and
  true by default).
- A post is refused with 400 when its body is longer than `postLimit`, and with 404
  when `--reply-to` names no message in the conversation. A reply to a message inside
  a thread lands in that thread, so every message belongs to one root: a top-level
  post is its own root.
- `markers` lists the adapter's own posts carrying a marker, at the top level of the
  conversation without `--reply-to`, and in that post's thread with it.
- `amend` is refused with 404 for an unknown message and 403 for another sender's.
- `fetch` takes its cursor before its first read, then reads each named root's
  thread in the order named. It returns members' messages after `--after`, oldest
  first, each `replyTo` the root it hangs from, and never the adapter's own posts.
  A named root with no replies, or none the conversation holds, adds nothing.
- With `--token-env NAME` before the operation, a missing or empty variable is a 401.

A scripted failure answers `{"error", "httpStatus"}` with exit 1. One scripted with
`"applied": true` makes the change first, as a post the provider kept whose answer
was lost; `httpStatus` may be null, for a provider never reached.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator

CONTRACT = "messaging-adapter/1"
FAKE_SELF = "fake-adapter"
DEFAULT_POST_LIMIT = 2000
OPERATIONS = ("describe", "post", "amend", "markers", "fetch")
BASE_TIME = 1_700_000_000


class Refused(Exception):
    def __init__(self, error: str, status: int | None) -> None:
        super().__init__(error)
        self.error = error
        self.status = status


def _empty_state() -> dict[str, Any]:
    return {
        "contract": CONTRACT,
        "settings": {"postLimit": DEFAULT_POST_LIMIT, "fetch": True},
        "sequence": 0,
        "messages": [],
        "pending": [],
        "failures": {},
        "calls": [],
    }


@contextlib.contextmanager
def _locked_state(path: Path) -> Iterator[dict[str, Any]]:
    """Read, hand out and write back the state under an exclusive lock beside it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock:
        try:
            import fcntl
        except ImportError:  # Windows is not validated; the fake then runs unlocked.
            fcntl = None
        if fcntl is not None:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else _empty_state()
            yield state
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(temporary, path)
        finally:
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _stamp(sequence: int) -> str:
    import datetime

    moment = datetime.datetime.fromtimestamp(BASE_TIME + sequence, tz=datetime.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _record(state: dict[str, Any], conversation: str, sender: str, text: str,
            parent: str | None, marker: str | None) -> dict[str, Any]:
    root = None
    if parent is not None:
        target = _find(state, parent)
        if target is None or target["conversation"] != conversation:
            raise Refused(f"no message {parent} in conversation {conversation}", 404)
        root = target["root"]
    state["sequence"] += 1
    reference = f"m{state['sequence']}"
    message = {
        "messageRef": reference,
        "conversation": conversation,
        "sender": sender,
        "text": text,
        "parent": parent,
        "root": root or reference,
        "marker": marker,
        "sequence": state["sequence"],
        "at": _stamp(state["sequence"]),
    }
    state["messages"].append(message)
    return message


def _find(state: dict[str, Any], reference: str) -> dict[str, Any] | None:
    return next((message for message in state["messages"] if message["messageRef"] == reference), None)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="messaging_adapter_fake", add_help=False)
    parser.add_argument("--state", required=True)
    parser.add_argument("--token-env")
    operations = parser.add_subparsers(dest="operation", required=True)
    operations.add_parser("describe", add_help=False)
    post = operations.add_parser("post", add_help=False)
    post.add_argument("--conversation", required=True)
    post.add_argument("--marker", required=True)
    post.add_argument("--body-file", required=True)
    post.add_argument("--reply-to")
    amend = operations.add_parser("amend", add_help=False)
    amend.add_argument("--message", required=True)
    amend.add_argument("--body-file", required=True)
    markers = operations.add_parser("markers", add_help=False)
    markers.add_argument("--conversation", required=True)
    markers.add_argument("--reply-to")
    fetch = operations.add_parser("fetch", add_help=False)
    fetch.add_argument("--conversation", required=True)
    fetch.add_argument("--roots", required=True)
    fetch.add_argument("--after")
    return parser


def _operate(state: dict[str, Any], args: argparse.Namespace, body: str | None) -> dict[str, Any]:
    settings = state["settings"]
    if args.operation == "describe":
        return {"postLimit": settings["postLimit"], "fetch": settings["fetch"]}
    if args.operation == "post":
        if len(body) > settings["postLimit"]:
            raise Refused(f"body of {len(body)} characters is over the limit of {settings['postLimit']}", 400)
        message = _record(state, args.conversation, FAKE_SELF, body, args.reply_to, args.marker)
        return {"messageRef": message["messageRef"]}
    if args.operation == "amend":
        message = _find(state, args.message)
        if message is None:
            raise Refused(f"no message {args.message}", 404)
        if message["sender"] != FAKE_SELF:
            raise Refused(f"message {args.message} is not the adapter's own", 403)
        if len(body) > settings["postLimit"]:
            raise Refused(f"body of {len(body)} characters is over the limit of {settings['postLimit']}", 400)
        message["text"] = body
        return {}
    if args.operation == "markers":
        if args.reply_to is not None:
            parent = _find(state, args.reply_to)
            if parent is None or parent["conversation"] != args.conversation:
                raise Refused(f"no message {args.reply_to} in conversation {args.conversation}", 404)
            scope = [message for message in state["messages"]
                     if message["root"] == parent["root"] and message["messageRef"] != parent["root"]]
        else:
            scope = [message for message in state["messages"]
                     if message["conversation"] == args.conversation and message["parent"] is None]
        return {"markers": [{"marker": message["marker"], "messageRef": message["messageRef"]}
                            for message in scope if message["sender"] == FAKE_SELF and message["marker"]]}
    # fetch
    if not settings["fetch"]:
        raise Refused("this adapter cannot fetch", 400)
    after = _cursor(args.after)
    cursor = state["sequence"]
    roots = [root for root in args.roots.split(",") if root]
    found: list[dict[str, Any]] = []
    for index, root in enumerate(roots):
        if index == 1:
            _land_pending(state)
        found.extend(message for message in state["messages"]
                     if message["conversation"] == args.conversation and message["root"] == root
                     and message["messageRef"] != root and message["sender"] != FAKE_SELF
                     and message["sequence"] > after)
    if len(roots) < 2:
        _land_pending(state)
    found.sort(key=lambda message: message["sequence"])
    return {
        "messages": [{"messageRef": message["messageRef"], "senderRef": message["sender"],
                      "replyTo": message["root"], "text": message["text"], "at": message["at"]}
                     for message in found],
        "cursor": str(cursor),
    }


def _cursor(value: str | None) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except ValueError:
        raise Refused(f"unreadable cursor {value!r}", 400) from None


def _land_pending(state: dict[str, Any]) -> None:
    """Record the replies a test asked to land while a fetch reads its second thread."""
    pending, state["pending"] = state["pending"], []
    for item in pending:
        _record(state, item["conversation"], item["sender"], item["text"], item["parent"], None)


def run(argv: list[str]) -> tuple[int, dict[str, Any]]:
    """Run one operation in process; return its exit status and the object it prints."""
    parser = _parser()
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            args = parser.parse_args(argv)
    except SystemExit:
        return 2, {"error": "usage: " + " ".join(argv), "httpStatus": None}
    body = None
    if args.operation in ("post", "amend"):
        try:
            body = Path(args.body_file).read_text(encoding="utf-8")
        except OSError as error:
            return 1, {"error": f"cannot read the body file: {error}", "httpStatus": None}
    with _locked_state(Path(args.state)) as state:
        call = {"operation": args.operation, "argv": list(argv)}
        if body is not None:
            call["body"] = body
        state["calls"].append(call)
        if args.token_env and not os.environ.get(args.token_env):
            return 1, {"error": f"{args.token_env} is not set", "httpStatus": 401}
        scripted = state["failures"].get(args.operation) or []
        failure = scripted.pop(0) if scripted else None
        try:
            if failure is not None and not failure.get("applied"):
                raise Refused(failure["error"], failure.get("httpStatus"))
            answer = _operate(state, args, body)
            if failure is not None:
                raise Refused(failure["error"], failure.get("httpStatus"))
        except Refused as refusal:
            return 1, {"error": refusal.error, "httpStatus": refusal.status}
        return 0, answer


class FakeChannel:
    """The far side of one fake adapter's state: what members write, and what the adapter was asked."""

    def __init__(self, state: Path, conversation: str = "conversation-1") -> None:
        self.state = Path(state)
        self.conversation = conversation

    def argv(self, python: str = sys.executable) -> list[str]:
        """The command an `argv` adapter configuration names."""
        return [python, "-B", str(Path(__file__).resolve()), "--state", str(self.state)]

    def run(self, *args: str) -> tuple[int, dict[str, Any]]:
        return run(["--state", str(self.state), *args])

    def configure(self, *, post_limit: int | None = None, fetch: bool | None = None) -> None:
        with _locked_state(self.state) as state:
            if post_limit is not None:
                state["settings"]["postLimit"] = post_limit
            if fetch is not None:
                state["settings"]["fetch"] = fetch

    def reply(self, parent: str, sender: str, text: str, *, conversation: str | None = None) -> str:
        """A member's message answering `parent`, in the thread `parent` belongs to; returns its reference."""
        with _locked_state(self.state) as state:
            return _record(state, conversation or self.conversation, sender, text, parent, None)["messageRef"]

    def post(self, sender: str, text: str, *, conversation: str | None = None) -> str:
        """A member's top-level message in the conversation, answering nothing."""
        with _locked_state(self.state) as state:
            return _record(state, conversation or self.conversation, sender, text, None, None)["messageRef"]

    def reply_later(self, parent: str, sender: str, text: str) -> None:
        """A member's reply that lands while the next `fetch` reads its second named thread."""
        with _locked_state(self.state) as state:
            state["pending"].append({"conversation": self.conversation, "sender": sender,
                                     "text": text, "parent": parent})

    def fail(self, operation: str, error: str, status: int | None, *, applied: bool = False) -> None:
        """Script the next answer of `operation` as a failure; `applied` makes the change first."""
        if operation not in OPERATIONS:
            raise ValueError(f"unknown operation {operation}")
        with _locked_state(self.state) as state:
            state["failures"].setdefault(operation, []).append(
                {"error": error, "httpStatus": status, "applied": applied})

    def snapshot(self) -> dict[str, Any]:
        with _locked_state(self.state) as state:
            return json.loads(json.dumps(state))

    def calls(self, operation: str | None = None) -> list[dict[str, Any]]:
        """Each recorded call, oldest first, as `{"operation", "argv", "options"[, "body"]}`."""
        found = []
        for call in self.snapshot()["calls"]:
            if operation is not None and call["operation"] != operation:
                continue
            argv = call["argv"]
            start = argv.index(call["operation"]) + 1
            options = {argv[index][2:]: argv[index + 1] for index in range(start, len(argv) - 1, 2)
                       if argv[index].startswith("--")}
            found.append({**call, "options": options})
        return found

    def message(self, reference: str) -> dict[str, Any] | None:
        return _find(self.snapshot(), reference)


def main(argv: list[str] | None = None) -> int:
    code, answer = run(list(sys.argv[1:] if argv is None else argv))
    sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
