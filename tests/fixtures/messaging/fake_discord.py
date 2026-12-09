"""A local Discord for the messaging adapter's tests, answering with the documented shapes in discord-shapes.json.

It reaches nothing outside this machine. It answers these documented endpoints: `GET /users/@me`,
`GET /applications/@me`, `GET` and `POST /channels/{id}/messages`, `GET` and `PATCH
/channels/{id}/messages/{id}`, and `POST /channels/{id}/messages/{id}/threads`. Each request is recorded as
`{"method", "path", "query", "body"}` in `requests`.

Its clock is its own. Each request it answers and each message it makes moves the clock a minute on, and its ids are snowflakes of that clock, so
order and cursors are exact. Its `Date` header reads the same clock. Listings come newest first, as the documentation
says. `members` are senders other than the bot: a test makes them reply in a thread (starting it if none exists),
reply in the channel, post system messages, and post the textless shapes. `rate_limit`, `fail` and `script` set the next
answers to a path, and `land_while_reading` lands a reply when the adapter first reads another channel.
"""

from __future__ import annotations

import copy
import email.utils
import http.server
import json
import re
import threading
import urllib.parse
from pathlib import Path
from typing import Any

SHAPES = json.loads((Path(__file__).with_name("discord-shapes.json")).read_text(encoding="utf-8"))
DISCORD_EPOCH_MS = 1420070400000
START_MS = 1704067200000  # 2024-01-01, well before any machine's clock
STEP_MS = 60000
GUILD = "900000000000000001"
CHANNEL = "900000000000000010"
BOT = "900000000000000100"
APPLICATION = "900000000000000101"
MEMBER = "900000000000000200"
OTHER_MEMBER = "900000000000000201"
TEXT_LIMIT = 2000
CODES = SHAPES["codes"]
TYPES = SHAPES["messageTypes"]
HAS_THREAD = SHAPES["flags"]["HAS_THREAD"]
CONTENT_FLAGS = SHAPES["flags"]["GATEWAY_MESSAGE_CONTENT"]


def shape(shape_name: str, /, **values: Any) -> Any:
    """A documented shape with its `$` placeholders filled from `values`."""

    def fill(item: Any) -> Any:
        if isinstance(item, str) and item.startswith("$"):
            return values[item[1:]]
        if isinstance(item, dict):
            return {key: fill(value) for key, value in item.items()}
        if isinstance(item, list):
            return [fill(value) for value in item]
        return item

    return fill(copy.deepcopy(SHAPES["shapes"][shape_name]["value"]))


class FakeDiscord:
    def __init__(self, *, intent: bool = True) -> None:
        self.clock_ms = START_MS
        self.sequence = 0
        self.flags = CONTENT_FLAGS if intent else 0
        self.channels: dict[str, list[dict]] = {CHANNEL: []}
        self.messages: dict[str, dict] = {}
        self.requests: list[dict] = []
        self.scripted: list[dict] = []
        self.landing: list[dict] = []
        self.withhold = not intent
        # How far behind the `Date` clock message ids are stamped, as two of Discord's clocks may disagree.
        self.id_lag_ms = 0
        # How far the clock moves for each message made and each request answered.
        self.message_step_ms = STEP_MS
        self.request_step_ms = STEP_MS
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:
                return

            def date_time_string(self, timestamp: float | None = None) -> str:
                return email.utils.formatdate(fake.clock_ms / 1000, usegmt=True)

            def handle_one(self, method: str) -> None:
                parts = urllib.parse.urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                with fake.lock:
                    status, answer = fake.answer(method, parts.path, dict(urllib.parse.parse_qsl(parts.query)), body,
                                                 self.headers.get("Authorization"))
                data = json.dumps(answer).encode("utf-8") if answer is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.handle_one("GET")

            def do_POST(self) -> None:
                self.handle_one("POST")

            def do_PATCH(self) -> None:
                self.handle_one("PATCH")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.api = f"http://127.0.0.1:{self.server.server_address[1]}/api/v10"
        self.token = "fake-bot-token-for-tests"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # the far side

    def _id(self) -> str:
        self.clock_ms += self.message_step_ms
        self.sequence += 1
        return str(((self.clock_ms - self.id_lag_ms - DISCORD_EPOCH_MS) << 22) | (self.sequence & 0xFFF))

    def stamp(self) -> str:
        return email.utils.formatdate(self.clock_ms / 1000, usegmt=True)

    def _iso(self) -> str:
        import datetime

        moment = datetime.datetime.fromtimestamp(self.clock_ms / 1000, tz=datetime.timezone.utc)
        return moment.isoformat(timespec="milliseconds")

    def _user(self, sender: str) -> dict:
        return shape("user", id=BOT, username="run-delivery") if sender == BOT else \
            shape("member", id=sender, username=f"member-{sender[-3:]}")

    def make(self, channel: str, sender: str, content: str, *, kind: int = 0, reference: str | None = None,
             forward: bool = False, **extra: Any) -> dict:
        if channel not in self.channels:
            raise KeyError(channel)
        message_id = self._id()
        message = shape("message", id=message_id, channel_id=channel, author=self._user(sender), content=content,
                        timestamp=self._iso(), type=kind)
        if reference is not None:
            target = self.messages[reference]
            message["message_reference"] = shape("message_reference", message_id=reference,
                                                 channel_id=target["channel_id"], guild_id=GUILD)
            if forward:
                message["message_reference"]["type"] = 1
            elif kind == TYPES["REPLY"] or kind == TYPES["THREAD_STARTER_MESSAGE"]:
                message["referenced_message"] = copy.deepcopy(target)
        message.update(extra)
        self.messages[message_id] = message
        self.channels[channel].append(message)
        return message

    def start_thread(self, parent: str, owner: str) -> str:
        message = self.messages[parent]
        thread = shape("thread", id=parent, guild_id=GUILD, parent_id=message["channel_id"], owner_id=owner,
                       name="Replies", last_message_id=parent, timestamp=self._iso())
        message["thread"] = thread
        message["flags"] = message.get("flags", 0) | HAS_THREAD
        self.channels[parent] = []
        # A thread started from a message opens with Discord's own starter message pointing at it.
        self.make(parent, owner, "", kind=TYPES["THREAD_STARTER_MESSAGE"], reference=parent)
        return parent

    def thread_reply(self, root: str, sender: str, text: str, *, answering: str | None = None, **extra: Any) -> str:
        """A member's message in the root's thread, which the member starts when there is none."""
        if root not in self.channels:
            self.start_thread(root, sender)
        kind = TYPES["REPLY"] if answering else TYPES["DEFAULT"]
        return self.make(root, sender, text, kind=kind, reference=answering, **extra)["id"]

    def channel_reply(self, target: str, sender: str, text: str) -> str:
        """A member's message in the channel using Discord's reply to `target`."""
        return self.make(CHANNEL, sender, text, kind=TYPES["REPLY"], reference=target)["id"]

    def post(self, sender: str, text: str) -> str:
        return self.make(CHANNEL, sender, text)["id"]

    def land_while_reading(self, root: str, sender: str, text: str) -> None:
        self.landing.append({"root": root, "sender": sender, "text": text})

    def rate_limit(self, method: str, path: str, retry_after: float, times: int = 1) -> None:
        for _ in range(times):
            self.scripted.append({"method": method, "path": path, "status": 429,
                                  "answer": shape("rate_limited", retry_after=retry_after)})

    def script(self, method: str, path: str, status: int, answer: Any) -> None:
        """Answer the next request matching `method` and the `path` pattern with exactly this."""
        self.scripted.append({"method": method, "path": path, "status": status, "answer": answer})

    def fail(self, method: str, path: str, status: int, code: int = 0, message: str = "Service unavailable") -> None:
        self.scripted.append({"method": method, "path": path, "status": status,
                              "answer": shape("error", message=message, code=code)})

    def outgoing(self, method: str, pattern: str = "") -> list[dict]:
        return [request for request in self.requests if request["method"] == method
                and re.search(pattern, request["path"])]

    # the documented endpoints

    def error(self, status: int, code: int, message: str) -> tuple[int, dict]:
        return status, shape("error", message=message, code=code)

    def visible(self, message: dict) -> dict:
        shown = copy.deepcopy(message)
        if self.withhold and message["author"]["id"] != BOT:
            # Without the Message Content intent: empty content, embeds, attachments and components, and no poll.
            shown.update({"content": "", "embeds": [], "attachments": []})
            shown.pop("poll", None)
            if "components" in shown:
                shown["components"] = []
        return shown

    def answer(self, method: str, path: str, query: dict, body: Any, authorization: str | None) -> tuple[int, Any]:
        # Time passes between requests, as it does on the wire.
        self.clock_ms += self.request_step_ms
        self.requests.append({"method": method, "path": path, "query": query, "body": body})
        if authorization != f"Bot {self.token}":
            return self.error(401, 0, "401: Unauthorized")
        for index, scripted in enumerate(self.scripted):
            if scripted["method"] == method and re.fullmatch(scripted["path"], path):
                del self.scripted[index]
                return scripted["status"], scripted["answer"]
        route = path.removeprefix("/api/v10")
        if method == "GET" and route == "/users/@me":
            return 200, self._user(BOT)
        if method == "GET" and route == "/applications/@me":
            return 200, shape("application", id=APPLICATION, flags=self.flags)
        found = re.fullmatch(r"/channels/(\d+)/messages(?:/(\d+)(/threads)?)?", route)
        if not found:
            return self.error(404, 0, "404: Not Found")
        channel, message_id, threads = found.groups()
        if channel not in self.channels:
            return self.error(404, CODES["unknownChannel"], "Unknown Channel")
        if threads:
            if method != "POST":
                return self.error(405, 0, "405: Method Not Allowed")
            if message_id not in self.messages or self.messages[message_id]["channel_id"] != channel:
                return self.error(404, CODES["unknownMessage"], "Unknown Message")
            if message_id in self.channels:
                return self.error(400, CODES["threadAlreadyCreated"], "A thread has already been created for this message")
            name = (body or {}).get("name")
            if not isinstance(name, str) or not 1 <= len(name) <= 100:
                return self.error(400, 50035, "Invalid Form Body")
            self.start_thread(message_id, BOT)
            return 201, self.messages[message_id]["thread"]
        if message_id:
            message = self.messages.get(message_id)
            if message is None or message["channel_id"] != channel:
                return self.error(404, CODES["unknownMessage"], "Unknown Message")
            if method == "GET":
                return 200, self.visible(message)
            if method == "PATCH":
                if message["author"]["id"] != BOT:
                    return self.error(403, CODES["cannotEditOthers"], "Cannot edit a message authored by another user")
                content = (body or {}).get("content")
                if not isinstance(content, str) or len(content) > TEXT_LIMIT:
                    return self.error(400, 50035, "Invalid Form Body")
                message["content"] = content
                message["edited_timestamp"] = self._iso()
                return 200, self.visible(message)
            return self.error(405, 0, "405: Method Not Allowed")
        if method == "GET":
            pending = [item for item in self.landing if item["root"] != channel]
            if pending:
                self.landing = [item for item in self.landing if item["root"] == channel]
                for item in pending:
                    self.thread_reply(item["root"], item["sender"], item["text"])
            limit = int(query.get("limit", 50))
            if not 1 <= limit <= 100:
                return self.error(400, 50035, "Invalid Form Body")
            listed = sorted(self.channels[channel], key=lambda item: int(item["id"]), reverse=True)
            if "before" in query:
                listed = [item for item in listed if int(item["id"]) < int(query["before"])]
            if "after" in query:
                # The documentation names no order of page for `after`; this fake gives the newest page, which an
                # adapter relying on `after` paging would get wrong.
                listed = [item for item in listed if int(item["id"]) > int(query["after"])]
            return 200, [self.visible(item) for item in listed[:limit]]
        if method == "POST":
            content = (body or {}).get("content")
            if not isinstance(content, str) or not content or len(content) > TEXT_LIMIT:
                return self.error(400, 50035, "Invalid Form Body")
            reference = (body or {}).get("message_reference")
            target = reference.get("message_id") if isinstance(reference, dict) else None
            if target is not None and (target not in self.messages or self.messages[target]["channel_id"] != channel):
                return self.error(400, 50035, "Invalid Form Body")
            made = self.make(channel, BOT, content, kind=TYPES["REPLY"] if target else TYPES["DEFAULT"],
                             reference=target)
            return 200, made
        return self.error(405, 0, "405: Method Not Allowed")
