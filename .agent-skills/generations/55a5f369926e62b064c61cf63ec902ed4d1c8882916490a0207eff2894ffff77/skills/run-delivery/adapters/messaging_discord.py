#!/usr/bin/env python3
"""run-delivery messaging adapter for Discord's HTTP API, under `messaging-adapter/1` (references/config.md).

  [--api <https base>] --token-env <name>, then one of:
  describe                                                            -> {"postLimit", "fetch"}
  post     --conversation C --marker M --body-file F [--reply-to REF] -> {"messageRef"}
  amend    --message REF --body-file F                                -> {}
  markers  --conversation C [--reply-to REF]                          -> {"markers": [{"marker", "messageRef"}]}
  fetch    --conversation C --roots REF,... [--after CURSOR]          -> {"messages": [...], "cursor"}

The token variable holds a bot token, sent as `Authorization: Bot <token>`. --api defaults to
https://discord.com/api/v10. The conversation is a text channel's id. A reference is `<channel id>/<message id>`: a
post at the top of the conversation names the conversation, and a reply names the thread it is in, whose id is the id
of the post it hangs from, as Discord makes it. `post --reply-to` posts in that post's thread, starting the thread only
when the post has none; a reply to a message inside a thread posts in that thread, as a reply to it. `fetch` reads the
thread of each named root, and the conversation for members' replies naming a root, after the cursor, and returns
them oldest first, each `replyTo` the root, never the bot's own messages or a system message. The cursor is a
snowflake taken before the first read, from the answer's `Date` where Discord sends one and otherwise this machine's
clock, less a margin, so a message posted while `fetch` reads is returned by this fetch or the next.

Discord keeps no hidden field on a message that reads back, so the marker rides as a trailing line of the message's
own text, `-# rd:<marker>`, Discord's small print; `postLimit` is Discord's 2,000 characters less that line's room.

A member's message with no content and nothing else either, no attachment, embed, component, poll, sticker or forwarded
snapshot, is what Discord shows when the Message Content intent is off. Discord marks no field for it, so the adapter
then reads the application's flags: with the intent off, the fetch fails naming it; on, the message is returned with
empty text, as are a member's attachment, sticker, embed, poll and forward.

A rate-limit answer is waited out when Discord asks for at most a few seconds, and is otherwise a failure. Prints one
JSON object; on a failure exits 3 and prints {"error", "httpStatus"}, httpStatus null when Discord wasn't reached. The
token is never printed.
"""

import argparse
import datetime
import email.utils
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True
API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://docs.discord.com/developers/reference, 1) run-delivery"
TEXT_LIMIT = 2000
CODE_PREFIX = "\n-# rd:"
MARKER_LIMIT = 193
CODE_ROOM = len(CODE_PREFIX) + MARKER_LIMIT
POST_LIMIT = TEXT_LIMIT - CODE_ROOM
MARKER = re.compile(r"[A-Za-z0-9._:@/+=-]{1,%d}" % MARKER_LIMIT)
CODE = re.compile(r"\n-# rd:([A-Za-z0-9._:@/+=-]{1,%d})\Z" % MARKER_LIMIT)
DISCORD_EPOCH_MS = 1420070400000
CURSOR_MARGIN_MS = 10000
PAGE_SIZE = 100
MAX_PAGES = 50
WAIT_LIMIT_SECONDS = 5.0
RATE_RETRIES = 3
TIMEOUT_SECONDS = 25
THREAD_NAME_LIMIT = 100
# Message types: DEFAULT and REPLY are what a member writes; every other type is Discord's own.
MEMBER_TYPES = (0, 19)
REPLY = 19
FORWARD = 1
HAS_THREAD = 1 << 5
CONTENT_INTENT = (1 << 18) | (1 << 19)
SETTING = "Message Content Intent"
TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{20,}")


class Failed(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def check_api(api):
    parts = urllib.parse.urlsplit(api)
    loopback = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and loopback):
        raise Failed("--api must be an https address, such as https://discord.com/api/v10")
    if not parts.hostname or parts.query or parts.fragment:
        raise Failed("--api must be a base address, with no query")
    return api.rstrip("/")


def snowflake(ms):
    return max(0, int(ms) - DISCORD_EPOCH_MS) << 22


def reference(value, name):
    channel, _, message = (value or "").partition("/")
    if not channel.isdigit() or not message.isdigit():
        raise Failed(f"{name} must be a reference this adapter printed, <channel id>/<message id>", 400)
    return channel, message


def digits(value, name):
    if not (value or "").isdigit():
        raise Failed(f"{name} must be a Discord id", 400)
    return value


class Discord:
    def __init__(self, api, token):
        self.api, self.token = api, token
        self.first_date_ms = None

    def shown(self, text):
        return TOKEN_SHAPE.sub("[redacted]", text.replace(self.token, "[redacted]"))[:300]

    def call(self, method, path, query=None, body=None, allow=()):
        """The decoded answer of one request; an answer whose Discord code is in `allow` is returned as None."""
        url = self.api + path + ("?" + urllib.parse.urlencode(query) if query else "")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bot {self.token}", "User-Agent": USER_AGENT, "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        for _attempt in range(RATE_RETRIES + 1):
            started_ms = time.time() * 1000
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            status, text, date = 200, "", None
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                    text, date = response.read().decode("utf-8"), response.headers.get("Date")
            except urllib.error.HTTPError as error:
                status, date = error.code, error.headers.get("Date") if error.headers else None
                try:
                    text = error.read().decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    text = ""
            except (OSError, ValueError) as error:
                raise Failed(f"Discord was not reached: {self.shown(str(error))}") from None
            self.note_clock(started_ms, date)
            try:
                answer = json.loads(text) if text else None
            except ValueError:
                answer = None
            if status == 429:
                wait = answer.get("retry_after") if isinstance(answer, dict) else None
                if isinstance(wait, (int, float)) and 0 <= wait <= WAIT_LIMIT_SECONDS:
                    time.sleep(wait)
                    continue
                shown = f"{wait} seconds" if isinstance(wait, (int, float)) else "an unstated time"
                raise Failed(f"Discord rate-limited {method} {path} for {shown}", 429)
            if 200 <= status < 300:
                return answer
            code = answer.get("code") if isinstance(answer, dict) else None
            if code in allow:
                return None
            message = answer.get("message") if isinstance(answer, dict) else None
            detail = f"{message} (code {code})" if message else f"HTTP {status}"
            raise Failed(f"Discord refused {method} {path}: {self.shown(str(detail))}", status)
        raise Failed(f"Discord rate-limited {method} {path} past {RATE_RETRIES} waits", 429)

    def note_clock(self, started_ms, date):
        """Keep the earliest clock reading of this run: Discord's `Date` where sent, else this machine's."""
        if self.first_date_ms is not None:
            return
        reading = started_ms
        if date:
            try:
                parsed = email.utils.parsedate_to_datetime(date)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                reading = min(reading, parsed.timestamp() * 1000)
            except (TypeError, ValueError, IndexError, OverflowError):
                pass
        self.first_date_ms = reading

    def own_id(self):
        user = self.call("GET", "/users/@me")
        if not isinstance(user, dict) or not str(user.get("id", "")).isdigit():
            raise Failed("Discord did not name the bot's own user", 502)
        return str(user["id"])

    def message(self, channel, message, allow=()):
        return self.call("GET", f"/channels/{channel}/messages/{message}", allow=allow)

    def history(self, channel, after=0, allow=()):
        """Every message in a channel or thread newer than `after`, read from the newest back, as Discord lists them
        newest first. None when Discord answers with a code in `allow`."""
        found, before = [], None
        for _page in range(MAX_PAGES):
            query = {"limit": PAGE_SIZE}
            if before is not None:
                query["before"] = before
            page = self.call("GET", f"/channels/{channel}/messages", query=query, allow=allow)
            if page is None:
                return None
            if not isinstance(page, list):
                raise Failed(f"Discord answered channel {channel}'s messages with no list", 502)
            ids = [int(item["id"]) for item in page if isinstance(item, dict) and str(item.get("id", "")).isdigit()]
            found.extend(item for item in page if isinstance(item, dict) and int(item.get("id", 0)) > after)
            if len(page) < PAGE_SIZE or not ids or min(ids) <= after:
                return found
            before = min(ids)
        raise Failed(f"channel {channel} holds more than {MAX_PAGES * PAGE_SIZE} messages to read; refusing to answer "
                     f"in part. The conversation should be a channel of its own for the delivery: see run-delivery's "
                     f"references/adopting.md, A messaging channel", 502)


def code_line(marker):
    if not MARKER.fullmatch(marker or ""):
        raise Failed(f"a marker is 1 to {MARKER_LIMIT} characters of letters, digits and ._:@/+=-", 400)
    return CODE_PREFIX + marker


def body_text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as error:
        raise Failed(f"cannot read the body file: {error}") from None
    if len(text) > POST_LIMIT:
        raise Failed(f"the body is {len(text)} characters, over this adapter's limit of {POST_LIMIT}", 400)
    return text


def marker_of(item, own):
    if not isinstance(item, dict) or str((item.get("author") or {}).get("id")) != own:
        return None
    found = CODE.search(item.get("content") or "")
    return found.group(1) if found else None


def thread_of(item):
    """The id of the thread hanging from a message, or None: its `thread`, or its HAS_THREAD flag, whose thread has
    the message's own id."""
    if not isinstance(item, dict):
        return None
    thread = item.get("thread")
    if isinstance(thread, dict) and str(thread.get("id", "")).isdigit():
        return str(thread["id"])
    if isinstance(item.get("flags"), int) and item["flags"] & HAS_THREAD:
        return str(item["id"])
    return None


def thread_name(content):
    stripped = CODE.sub("", content or "")
    first = next((line.strip() for line in stripped.splitlines() if line.strip()), "")
    return first[:THREAD_NAME_LIMIT] or "Replies"


def describe(_discord, _args):
    return {"postLimit": POST_LIMIT, "fetch": True}


def post(discord, args):
    conversation = digits(args.conversation, "--conversation")
    content = body_text(args.body_file) + code_line(args.marker)
    payload = {"content": content, "allowed_mentions": {"parse": []}}
    target = conversation
    if args.reply_to:
        channel, parent = reference(args.reply_to, "--reply-to")
        if channel == conversation:
            root = discord.message(channel, parent)
            target = thread_of(root)
            if target is None:
                started = discord.call("POST", f"/channels/{channel}/messages/{parent}/threads",
                                       body={"name": thread_name((root or {}).get("content"))}, allow=(160004,))
                target = str(started["id"]) if isinstance(started, dict) and started.get("id") else parent
        else:
            target = channel
            payload["message_reference"] = {"message_id": parent, "fail_if_not_exists": False}
    made = discord.call("POST", f"/channels/{target}/messages", body=payload)
    if not isinstance(made, dict) or not str(made.get("id", "")).isdigit():
        raise Failed("Discord did not name the message it made", 502)
    return {"messageRef": f"{target}/{made['id']}"}


def amend(discord, args):
    channel, message = reference(args.message, "--message")
    text = body_text(args.body_file)
    current = discord.message(channel, message)
    found = CODE.search((current or {}).get("content") or "")
    discord.call("PATCH", f"/channels/{channel}/messages/{message}",
                 body={"content": text + (found.group(0) if found else ""), "allowed_mentions": {"parse": []}})
    return {}


def markers(discord, args):
    conversation = digits(args.conversation, "--conversation")
    own = discord.own_id()
    if args.reply_to:
        channel, parent = reference(args.reply_to, "--reply-to")
        if channel == conversation:
            thread = thread_of(discord.message(channel, parent))
            if thread is None:
                return {"markers": []}
            scope = discord.history(thread)
            channel = thread
        else:
            scope = discord.history(channel)
    else:
        channel, scope = conversation, discord.history(conversation)
    listed = []
    for item in sorted(scope, key=lambda found: int(found["id"])):
        marker = marker_of(item, own)
        if marker:
            listed.append({"marker": marker, "messageRef": f"{channel}/{item['id']}"})
    return {"markers": listed}


def withheld(item):
    """A member's message carrying nothing at all: what Discord shows when the Message Content intent is off."""
    return not (item.get("content") or item.get("attachments") or item.get("embeds") or item.get("components")
                or item.get("poll") or item.get("sticker_items") or item.get("message_snapshots"))


def fetch(discord, args):
    conversation = digits(args.conversation, "--conversation")
    after = int(args.after) if (args.after or "").isdigit() else None
    if args.after and after is None:
        raise Failed("--after must be a cursor this adapter printed", 400)
    roots = []
    for value in [value for value in args.roots.split(",") if value]:
        channel, message = reference(value, "--roots")
        if channel == conversation and value not in [root[0] for root in roots]:
            roots.append((value, message))
    own = discord.own_id()
    cursor_ms = discord.first_date_ms - CURSOR_MARGIN_MS
    found = {}

    def keep(item, root):
        if not isinstance(item, dict) or item.get("type") not in MEMBER_TYPES:
            return
        if str((item.get("author") or {}).get("id")) == own:
            return
        found.setdefault(int(item["id"]), (item, root))

    for value, message in roots:
        floor = max(after or 0, int(message))
        thread = thread_of(discord.message(conversation, message, allow=(10008,)))
        if thread is None:
            continue
        for item in discord.history(thread, floor, allow=(10003,)) or []:
            keep(item, value)
    if roots:
        floor = max(after or 0, min(int(message) for _value, message in roots))
        named = {message: value for value, message in roots}
        for item in discord.history(conversation, floor):
            reply = item.get("message_reference") if isinstance(item, dict) else None
            if item.get("type") != REPLY or not isinstance(reply, dict) or reply.get("type", 0) == FORWARD:
                continue
            if str(reply.get("message_id")) in named:
                keep(item, named[str(reply["message_id"])])
    messages, checked = [], None
    for key in sorted(found):
        item, root = found[key]
        if withheld(item):
            if checked is None:
                application = discord.call("GET", "/applications/@me")
                flags = application.get("flags") if isinstance(application, dict) else None
                checked = isinstance(flags, int) and bool(flags & CONTENT_INTENT)
            if not checked:
                raise Failed(f"a member's message came with no content because the bot's {SETTING} is off; enable "
                             f"it in the application's Bot settings", 403)
        messages.append({"messageRef": f"{item.get('channel_id')}/{item['id']}",
                         "senderRef": str((item.get("author") or {}).get("id")), "replyTo": root,
                         "text": item.get("content") or "", "at": item.get("timestamp")})
    cursor = max(after or 0, snowflake(cursor_ms))
    return {"messages": messages, "cursor": str(cursor)}


OPERATIONS = {"describe": describe, "post": post, "amend": amend, "markers": markers, "fetch": fetch}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Failed(f"usage: {message}", 400)


def parser():
    top = Parser(prog="messaging_discord.py", add_help=False)
    top.add_argument("--api", default=API)
    top.add_argument("--token-env", required=True)
    operations = top.add_subparsers(dest="operation", required=True, parser_class=Parser)
    operations.add_parser("describe", add_help=False)
    made = operations.add_parser("post", add_help=False)
    made.add_argument("--conversation", required=True)
    made.add_argument("--marker", required=True)
    made.add_argument("--body-file", required=True)
    made.add_argument("--reply-to")
    edited = operations.add_parser("amend", add_help=False)
    edited.add_argument("--message", required=True)
    edited.add_argument("--body-file", required=True)
    listed = operations.add_parser("markers", add_help=False)
    listed.add_argument("--conversation", required=True)
    listed.add_argument("--reply-to")
    read = operations.add_parser("fetch", add_help=False)
    read.add_argument("--conversation", required=True)
    read.add_argument("--roots", required=True)
    read.add_argument("--after")
    return top


def run(argv):
    """(exit status, printed object) for one operation."""
    try:
        args = parser().parse_args(argv)
        if args.operation == "describe":
            return 0, describe(None, args)
        token = os.environ.get(args.token_env or "")
        if not token:
            raise Failed(f"the environment variable {args.token_env} is not set")
        return 0, OPERATIONS[args.operation](Discord(check_api(args.api), token), args)
    except Failed as failure:
        return 3, {"error": str(failure), "httpStatus": failure.status}


def main(argv=None):
    code, answer = run(sys.argv[1:] if argv is None else argv)
    sys.stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
