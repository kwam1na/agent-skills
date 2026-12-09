"""The shipped messaging adapters against their exchanges: Discord, against the shapes in tests/fixtures/messaging.

The shapes were derived from Discord's documentation and then checked against a live exchange, which is kept beside them
(tests/fixtures/messaging/NOTE.md). The adapter runs in process against a local fake Discord that answers with those
shapes and records every request it is sent.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.fixtures.messaging import fake_discord
from tests.fixtures.messaging.fake_discord import BOT, CHANNEL, MEMBER, OTHER_MEMBER, FakeDiscord
from tests.test_messaging_contract import MessagingAdapterConformance

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "skills/run-delivery/adapters/messaging_discord.py"
SPEC = importlib.util.spec_from_file_location("messaging_discord", ADAPTER)
discord_adapter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(discord_adapter)
TOKEN_ENV = "FX_DISCORD_TOKEN"


class DiscordHarness:
    member = MEMBER
    provider_limit = fake_discord.TEXT_LIMIT

    def __init__(self, discord: FakeDiscord) -> None:
        self.discord = discord
        self.conversation = CHANNEL

    def run(self, *args: str):
        with mock.patch.dict(os.environ, {TOKEN_ENV: self.discord.token}):
            return discord_adapter.run(["--api", self.discord.api, "--token-env", TOKEN_ENV, *args])

    def split(self, parent: str) -> tuple[str, str | None]:
        """(the root's id, the message answered inside its thread or None) for a reference."""
        channel, message = parent.split("/")
        return (message, None) if channel == CHANNEL else (channel, message)

    def reply(self, parent: str, sender: str, text: str) -> str:
        root, answering = self.split(parent)
        return f"{root}/{self.discord.thread_reply(root, sender, text, answering=answering)}"

    def reply_during_fetch(self, parent: str, sender: str, text: str) -> None:
        self.discord.land_while_reading(self.split(parent)[0], sender, text)

    def posts(self) -> list[dict]:
        return self.discord.outgoing("POST", r"/channels/\d+/messages$")

    def sent_text(self, answer: dict) -> str:
        return self.posts()[-1]["body"]["content"]

    def last_parent(self) -> str:
        request = self.posts()[-1]
        thread = request["path"].split("/")[-2]
        reference = (request["body"] or {}).get("message_reference")
        return f"{thread}/{reference['message_id']}" if reference else f"{CHANNEL}/{thread}"

    def last_amended(self) -> str:
        parts = self.discord.outgoing("PATCH")[-1]["path"].split("/")
        return f"{parts[-3]}/{parts[-1]}"

    def fail_next(self, operation: str) -> None:
        method, path = {"post": ("POST", r"/api/v10/channels/\d+/messages"),
                        "amend": ("PATCH", r"/api/v10/channels/\d+/messages/\d+"),
                        "markers": ("GET", r"/api/v10/users/@me"),
                        "fetch": ("GET", r"/api/v10/users/@me")}[operation]
        self.discord.fail(method, path, 503)


class DiscordFixture(unittest.TestCase):
    intent = True

    def setUp(self) -> None:
        super().setUp()
        self.discord = FakeDiscord(intent=self.intent)
        self.addCleanup(self.discord.close)
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)
        self.harness = DiscordHarness(self.discord)
        self.written = 0

    def file(self, text: str) -> str:
        self.written += 1
        path = self.tmp / f"body-{self.written}.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def adapter(self, *args: str) -> tuple[int, dict]:
        return self.harness.run(*args)

    def ok(self, *args: str) -> dict:
        code, answer = self.adapter(*args)
        self.assertEqual(code, 0, answer)
        return answer

    def post(self, marker: str, text: str = "a post", reply_to: str | None = None) -> str:
        args = ["post", "--conversation", CHANNEL, "--marker", marker, "--body-file", self.file(text)]
        return self.ok(*args, *(["--reply-to", reply_to] if reply_to else []))["messageRef"]

    def fetch(self, roots: list[str], after: str | None = None) -> dict:
        args = ["fetch", "--conversation", CHANNEL, "--roots", ",".join(roots)]
        return self.ok(*args, *(["--after", after] if after else []))

    @staticmethod
    def id_of(reference: str) -> str:
        return reference.split("/")[1]


class DiscordConformanceTests(MessagingAdapterConformance, DiscordFixture):
    def make_harness(self) -> DiscordHarness:
        return self.harness


class DiscordThreadTests(DiscordFixture):
    """Contract, Discord: starting a thread, reusing one, and the markers read inside it."""

    def thread_starts(self) -> list[dict]:
        return self.discord.outgoing("POST", r"/threads$")

    def test_a_reply_to_a_root_without_a_thread_starts_it_and_posts_in_it(self) -> None:
        root = self.post("q-1", "Ship the release?\nmore detail")
        reply = self.post("q-1:answered", "Recorded: yes", reply_to=root)
        root_id = self.id_of(root)
        starts = self.thread_starts()
        self.assertEqual([request["path"] for request in starts], [f"/api/v10/channels/{CHANNEL}/messages/{root_id}/threads"])
        self.assertEqual(starts[0]["body"], {"name": "Ship the release?"})
        self.assertEqual(self.harness.posts()[-1]["path"], f"/api/v10/channels/{root_id}/messages")
        self.assertEqual(reply.split("/")[0], root_id)
        self.assertEqual(self.discord.messages[self.id_of(reply)]["channel_id"], root_id)

    def test_a_thread_is_named_for_the_roots_first_line_within_discords_limit(self) -> None:
        for body, name in (("w" * 150 + "\nsecond line", "w" * 100), ("", "Replies"), ("\n\n  \n", "Replies")):
            with self.subTest(name=name[:10]):
                code, answer = self.adapter("post", "--conversation", CHANNEL, "--marker", f"m-{len(body)}",
                                            "--body-file", self.file(body))
                self.assertEqual(code, 0, answer)
                self.post(f"r-{len(body)}", "a reply", reply_to=answer["messageRef"])
                self.assertEqual(self.thread_starts()[-1]["body"], {"name": name})

    def test_a_thread_started_meanwhile_is_used_not_started_again(self) -> None:
        # The adapter read the root before an operator's reply started its thread, so its start request is refused
        # with 160004, and it posts in the thread that now exists.
        root = self.post("q")
        root_id = self.id_of(root)
        stale = self.discord.visible(self.discord.messages[root_id])
        self.harness.reply(root, MEMBER, "I got there first")
        self.discord.script("GET", rf"/api/v10/channels/{CHANNEL}/messages/{root_id}", 200, stale)
        reply = self.post("q:reply", "an answer", reply_to=root)
        self.assertEqual(len(self.thread_starts()), 1)
        self.assertEqual(self.harness.posts()[-1]["path"], f"/api/v10/channels/{root_id}/messages")
        self.assertEqual(reply.split("/")[0], root_id)

    def test_either_sign_of_a_thread_is_enough(self) -> None:
        for kept in ("thread", "flags"):
            with self.subTest(kept=kept):
                root = self.post(f"q-{kept}")
                root_id = self.id_of(root)
                self.harness.reply(root, MEMBER, "a thread exists")
                shown = self.discord.visible(self.discord.messages[root_id])
                if kept == "thread":
                    shown["flags"] = 0
                else:
                    shown.pop("thread")
                self.discord.script("GET", rf"/api/v10/channels/{CHANNEL}/messages/{root_id}", 200, shown)
                before = len(self.thread_starts())
                self.post(f"r-{kept}", "a reply", reply_to=root)
                self.assertEqual(len(self.thread_starts()), before)
                self.assertEqual(self.harness.posts()[-1]["path"], f"/api/v10/channels/{root_id}/messages")

    def test_a_reply_to_a_root_whose_thread_exists_starts_none(self) -> None:
        for starter in ("the adapter's own earlier reply", "an operator's reply"):
            with self.subTest(starter=starter):
                root = self.post(f"q-{len(starter)}")
                if starter == "an operator's reply":
                    self.harness.reply(root, MEMBER, "I'll answer here")
                else:
                    self.post(f"first-{len(starter)}", "first", reply_to=root)
                before = len(self.thread_starts())
                reply = self.post(f"second-{len(starter)}", "second", reply_to=root)
                self.assertEqual(len(self.thread_starts()), before)
                self.assertEqual(reply.split("/")[0], self.id_of(root))
                self.assertIn("/", reply)
        # Only the adapter's own first reply started a thread.
        self.assertEqual(len(self.thread_starts()), 1)

    def test_the_post_that_started_the_thread_is_listed_under_its_parent(self) -> None:
        root = self.post("home")
        reply = self.post("home:first", "the first reply", reply_to=root)
        self.harness.reply(root, MEMBER, "pasted from the bot\n-# rd:home:first-copy")
        listed = self.ok("markers", "--conversation", CHANNEL, "--reply-to", root)["markers"]
        self.assertEqual(listed, [{"marker": "home:first", "messageRef": reply}])

    def test_markers_under_a_root_with_no_thread_are_none(self) -> None:
        root = self.post("alone")
        self.assertEqual(self.ok("markers", "--conversation", CHANNEL, "--reply-to", root), {"markers": []})

    def test_a_reply_to_a_message_inside_a_thread_answers_it_there(self) -> None:
        root = self.post("q")
        inside = self.harness.reply(root, MEMBER, "a question back")
        reply = self.post("q:reply", "an answer", reply_to=inside)
        request = self.harness.posts()[-1]
        self.assertEqual(request["path"], f"/api/v10/channels/{self.id_of(root)}/messages")
        self.assertEqual(request["body"]["message_reference"], {"message_id": self.id_of(inside), "fail_if_not_exists": False})
        self.assertEqual(reply.split("/")[0], self.id_of(root))
        self.assertEqual(self.ok("markers", "--conversation", CHANNEL, "--reply-to", inside)["markers"],
                         [{"marker": "q:reply", "messageRef": reply}])
        self.assertEqual(self.ok("markers", "--conversation", CHANNEL)["markers"], [{"marker": "q", "messageRef": root}])


class DiscordFetchTests(DiscordFixture):
    """Contract, Discord: what fetch returns, in what order, and what it leaves out."""

    def test_a_root_with_a_thread_and_one_without(self) -> None:
        threaded, quiet = self.post("a"), self.post("b")
        sent = self.harness.reply(threaded, MEMBER, "yes")
        answer = self.fetch([threaded, quiet])
        self.assertEqual([(m["messageRef"], m["replyTo"]) for m in answer["messages"]], [(sent, threaded)])

    def test_a_reply_inside_a_thread_hangs_from_the_root_and_a_channel_reply_names_its_root(self) -> None:
        root = self.post("q")
        first = self.harness.reply(root, MEMBER, "first")
        second = self.harness.reply(first, OTHER_MEMBER, "answering the first")
        channel = self.discord.channel_reply(self.id_of(root), MEMBER, "from the channel")
        messages = self.fetch([root])["messages"]
        self.assertEqual([(m["messageRef"], m["replyTo"], m["senderRef"]) for m in messages],
                         [(first, root, MEMBER), (second, root, OTHER_MEMBER), (f"{CHANNEL}/{channel}", root, MEMBER)])

    def test_left_out_other_roots_other_members_messages_old_replies_and_system_messages(self) -> None:
        named, unnamed = self.post("named"), self.post("unnamed")
        member_post = self.discord.post(MEMBER, "a member's own message")
        old = self.harness.reply(named, MEMBER, "before the cursor")
        cursor = self.fetch([named])["cursor"]
        self.discord.channel_reply(self.id_of(unnamed), MEMBER, "a channel reply to a post not named")
        self.discord.channel_reply(member_post, OTHER_MEMBER, "a channel reply to a member's message")
        # Discord's own messages pointing at the root: a thread-created notice in the channel, and the starter
        # message inside the root's thread, which Discord wrote when the thread began.
        self.discord.make(CHANNEL, MEMBER, "", kind=18, reference=self.id_of(named))
        kept = self.harness.reply(named, MEMBER, "after the cursor")
        messages = self.fetch([named], after=cursor)["messages"]
        self.assertEqual([m["messageRef"] for m in messages], [kept])
        self.assertNotIn(old, [m["messageRef"] for m in messages])
        starters = [m for m in self.discord.channels[self.id_of(named)] if m["type"] == 21]
        self.assertEqual(len(starters), 1, "the thread opened with Discord's starter message")
        everything = self.fetch([named, unnamed])["messages"]
        self.assertNotIn(starters[0]["id"], [m["messageRef"].split("/")[1] for m in everything])
        self.assertTrue(all(m["senderRef"] != BOT for m in everything))

    def test_interleaved_replies_come_back_as_one_oldest_first_list_with_a_cursor_past_them(self) -> None:
        first, second = self.post("first"), self.post("second")
        cursor = self.fetch([first, second])["cursor"]
        made = [self.harness.reply(first, MEMBER, "1"), self.harness.reply(second, MEMBER, "2"),
                f"{CHANNEL}/{self.discord.channel_reply(self.id_of(first), OTHER_MEMBER, '3')}",
                self.harness.reply(second, OTHER_MEMBER, "4"), self.harness.reply(first, MEMBER, "5")]
        answer = self.fetch([first, second], after=cursor)
        self.assertEqual([m["messageRef"] for m in answer["messages"]], made)
        self.assertEqual([m["text"] for m in answer["messages"]], ["1", "2", "3", "4", "5"])
        self.assertGreater(int(answer["cursor"]), max(int(ref.split("/")[1]) for ref in made))
        self.assertEqual(self.fetch([first, second], after=answer["cursor"])["messages"], [])

    def test_a_reply_landing_in_a_read_thread_while_another_is_read_is_returned_next(self) -> None:
        # Both roots have threads, so the reply lands while the second root's thread is read, after the first's was,
        # and requests still follow it. In the second case the clock moves a second at a time and message ids are
        # stamped eight seconds behind the `Date` clock, so only the cursor's margin keeps the reply after the cursor.
        for lag_ms, step_ms in ((0, fake_discord.STEP_MS), (8000, 1000)):
            with self.subTest(lag_ms=lag_ms):
                self.discord.id_lag_ms = lag_ms
                self.discord.message_step_ms = self.discord.request_step_ms = step_ms
                first, second = self.post(f"q-a-{lag_ms}"), self.post(f"q-b-{lag_ms}")
                self.harness.reply(first, MEMBER, "first thread")
                self.harness.reply(second, MEMBER, "second thread")
                cursor = self.fetch([first, second])["cursor"]
                landed = f"landed meanwhile {lag_ms}"
                self.harness.reply_during_fetch(first, MEMBER, landed)
                answer = self.fetch([first, second], after=cursor)
                self.assertNotIn(landed, [m["text"] for m in answer["messages"]])
                following = self.fetch([first, second], after=answer["cursor"])
                self.assertIn(landed, [m["text"] for m in following["messages"]])

    def test_a_deleted_root_or_thread_leaves_the_other_roots_replies(self) -> None:
        for refusal in ("root", "thread"):
            with self.subTest(refusal=refusal):
                gone, live = self.post(f"gone-{refusal}"), self.post(f"live-{refusal}")
                self.harness.reply(gone, MEMBER, "under the gone root")
                kept = self.harness.reply(live, MEMBER, "under the live root")
                gone_id = self.id_of(gone)
                if refusal == "root":
                    self.discord.fail("GET", rf"/api/v10/channels/{CHANNEL}/messages/{gone_id}", 404, code=10008,
                                      message="Unknown Message")
                else:
                    self.discord.fail("GET", rf"/api/v10/channels/{gone_id}/messages", 404, code=10003,
                                      message="Unknown Channel")
                answer = self.fetch([gone, live])
                self.assertEqual([m["messageRef"] for m in answer["messages"]], [kept])

    def test_a_history_past_the_page_limit_is_refused_not_answered_in_part(self) -> None:
        root = self.post("busy")
        for index in range(101):
            self.harness.reply(root, MEMBER, f"reply {index}")
        with mock.patch.object(discord_adapter, "MAX_PAGES", 1):
            code, answer = self.adapter("fetch", "--conversation", CHANNEL, "--roots", root)
        self.assertEqual((code, answer["httpStatus"]), (3, 502))
        self.assertIn("channel of its own", answer["error"])
        # It points at the guide's section that says why the channel is the delivery's own, and that section is there.
        self.assertIn("references/adopting.md, A messaging channel", answer["error"])
        guide = (ROOT / "skills/run-delivery/references/adopting.md").read_text(encoding="utf-8")
        self.assertIn("\n### A messaging channel (optional)\n", guide)
        self.assertIn("it reads at most 5,000 messages", " ".join(guide.split()))

    def test_the_cursor_is_read_from_discords_clock(self) -> None:
        root = self.post("q")
        answer = self.fetch([root])
        # The fake's clock runs years behind this machine's, so a cursor from this machine's clock would be far ahead.
        self.assertLess(int(answer["cursor"]) >> 22, self.discord.clock_ms - fake_discord.DISCORD_EPOCH_MS)
        self.assertGreater(int(answer["cursor"]), int(self.id_of(root)))

    def test_a_long_thread_and_a_long_roots_list_are_read_in_full(self) -> None:
        root = self.post("busy")
        made = [self.harness.reply(root, MEMBER, f"reply {index}") for index in range(230)]
        roots = [self.post(f"root-{index}") for index in range(25)]
        made += [self.harness.reply(other, OTHER_MEMBER, "one each") for other in roots]
        answer = self.fetch([root, *roots])
        self.assertEqual([m["messageRef"] for m in answer["messages"]], made)
        pages = self.discord.outgoing("GET", rf"/channels/{self.id_of(root)}/messages$")
        self.assertGreaterEqual(len(pages), 3)
        self.assertTrue(all(int(page["query"]["limit"]) <= 100 for page in pages))


class DiscordContentTests(DiscordFixture):
    """With the Message Content intent on, a member's message carrying no text is returned with empty text."""

    def textless(self, thread: str, shape: str) -> None:
        extra = {
            "an attachment": {"attachments": [fake_discord.shape("attachment", id="1")]},
            "a sticker": {"sticker_items": [fake_discord.shape("sticker_item", id="2")]},
            "an embed": {"embeds": [fake_discord.shape("embed")]},
            "a poll": {"poll": fake_discord.shape("poll", timestamp="2024-01-02T00:00:00.000+00:00")},
            "a forward": {"message_snapshots": [fake_discord.shape("message_snapshot",
                                                                  timestamp="2024-01-01T00:00:00.000+00:00")]},
        }[shape]
        if shape == "a forward":
            elsewhere = self.discord.post(OTHER_MEMBER, "the original")
            self.discord.make(thread, MEMBER, "", reference=elsewhere, forward=True, **extra)
        else:
            self.discord.make(thread, MEMBER, "", **extra)

    def test_each_textless_shape_is_returned_with_empty_text_and_the_next_reply_too(self) -> None:
        for shape in ("an attachment", "a sticker", "an embed", "a poll", "a forward"):
            with self.subTest(shape=shape):
                root = self.post(f"q-{shape.split()[-1]}")
                self.harness.reply(root, MEMBER, "opening the thread")
                self.textless(self.id_of(root), shape)
                after = self.harness.reply(root, MEMBER, "and then words")
                messages = self.fetch([root])["messages"]
                self.assertEqual([m["text"] for m in messages], ["opening the thread", "", "and then words"])
                self.assertEqual(messages[-1]["messageRef"], after)

    def test_a_message_with_nothing_in_it_is_returned_when_either_content_flag_is_set(self) -> None:
        for name, flags in (("GATEWAY_MESSAGE_CONTENT_LIMITED", 1 << 19), ("GATEWAY_MESSAGE_CONTENT", 1 << 18)):
            with self.subTest(flag=name):
                self.discord.flags = flags
                root = self.post(f"q-{name}")
                self.harness.reply(root, MEMBER, "words")
                self.discord.make(self.id_of(root), MEMBER, "")
                messages = self.fetch([root])["messages"]
                self.assertEqual([m["text"] for m in messages], ["words", ""])

    def test_a_forward_in_the_channel_is_not_a_reply(self) -> None:
        # The documentation does not state a forward's message type, so a forward of the root is left out whether it
        # comes as DEFAULT or as REPLY: only its reference's type FORWARD tells it from a reply.
        for kind in (0, 19):
            with self.subTest(kind=kind):
                root = self.post(f"q-{kind}")
                self.discord.make(CHANNEL, MEMBER, "", kind=kind, reference=self.id_of(root), forward=True,
                                  message_snapshots=[fake_discord.shape("message_snapshot",
                                                                        timestamp="2024-01-01T00:00:00.000+00:00")])
                self.assertEqual(self.fetch([root])["messages"], [])


class DiscordWithoutContentIntentTests(DiscordFixture):
    intent = False

    def test_a_members_message_withheld_for_want_of_the_setting_fails_naming_it(self) -> None:
        root = self.post("q")
        self.harness.reply(root, MEMBER, "the operator's answer")
        code, answer = self.adapter("fetch", "--conversation", CHANNEL, "--roots", root)
        self.assertEqual(code, 3)
        self.assertEqual(set(answer), {"error", "httpStatus"})
        self.assertIn("Message Content Intent", answer["error"])
        self.assertEqual(len(self.discord.outgoing("GET", r"/applications/@me$")), 1)

    def test_the_adapters_own_posts_and_markers_still_read(self) -> None:
        root = self.post("q")
        self.assertEqual(self.ok("markers", "--conversation", CHANNEL)["markers"], [{"marker": "q", "messageRef": root}])
        self.assertEqual(self.fetch([root])["messages"], [])


class DiscordRequestTests(DiscordFixture):
    """What the adapter sends, and how it answers Discord's refusals."""

    def test_a_post_carries_its_marker_last_and_pings_no_one(self) -> None:
        self.post("agent-delivery:EPIC-1:2026-12-09T10:00:00Z:42:post", "@everyone look")
        body = self.harness.posts()[-1]["body"]
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertTrue(body["content"].endswith("\n-# rd:agent-delivery:EPIC-1:2026-12-09T10:00:00Z:42:post"))
        self.assertTrue(body["content"].startswith("@everyone look"))

    def test_post_limit_leaves_the_markers_room(self) -> None:
        limit = self.ok("describe")["postLimit"]
        longest = "m" * discord_adapter.MARKER_LIMIT
        self.post(longest, "x" * limit)
        self.assertEqual(len(self.harness.posts()[-1]["body"]["content"]), fake_discord.TEXT_LIMIT)
        code, answer = self.adapter("post", "--conversation", CHANNEL, "--marker", "m", "--body-file", self.file("x" * (limit + 1)))
        self.assertEqual((code, answer["httpStatus"]), (3, 400))
        for marker in ("m" * (discord_adapter.MARKER_LIMIT + 1), "has space", "line\nbreak", ""):
            with self.subTest(marker=marker):
                code, answer = self.adapter("post", "--conversation", CHANNEL, "--marker", marker, "--body-file", self.file("x"))
                self.assertEqual((code, answer["httpStatus"]), (3, 400))

    def test_an_amend_keeps_the_marker_and_markers_still_list_it(self) -> None:
        root = self.post("q-7", "Ship it?")
        self.ok("amend", "--message", root, "--body-file", self.file("Ship it? (answered)"))
        self.assertEqual(self.discord.outgoing("PATCH")[-1]["body"],
                         {"content": "Ship it? (answered)\n-# rd:q-7", "allowed_mentions": {"parse": []}})
        self.assertEqual(self.ok("markers", "--conversation", CHANNEL)["markers"], [{"marker": "q-7", "messageRef": root}])

    def test_amending_someone_elses_message_is_discords_refusal(self) -> None:
        member = self.discord.post(MEMBER, "mine")
        code, answer = self.adapter("amend", "--message", f"{CHANNEL}/{member}", "--body-file", self.file("x"))
        self.assertEqual((code, answer["httpStatus"]), (3, 403))
        self.assertIn("50005", answer["error"])

    def test_a_short_rate_limit_is_waited_out_and_a_long_one_fails(self) -> None:
        root = self.post("q")
        self.discord.rate_limit("GET", r"/api/v10/users/@me", 0.01)
        self.assertEqual(self.fetch([root])["messages"], [])
        self.discord.rate_limit("GET", r"/api/v10/users/@me", 60)
        code, answer = self.adapter("fetch", "--conversation", CHANNEL, "--roots", root)
        self.assertEqual((code, answer["httpStatus"]), (3, 429))
        self.discord.rate_limit("GET", r"/api/v10/users/@me", 0.01, times=discord_adapter.RATE_RETRIES + 1)
        code, answer = self.adapter("fetch", "--conversation", CHANNEL, "--roots", root)
        self.assertEqual((code, answer["httpStatus"]), (3, 429))

    def test_a_missing_token_an_unreached_discord_and_a_plain_http_address(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(TOKEN_ENV, None)
            code, answer = discord_adapter.run(["--api", self.discord.api, "--token-env", TOKEN_ENV, "markers",
                                                "--conversation", CHANNEL])
        self.assertEqual((code, answer["httpStatus"]), (3, None))
        self.assertIn(TOKEN_ENV, answer["error"])
        with mock.patch.dict(os.environ, {TOKEN_ENV: "t"}):
            code, answer = discord_adapter.run(["--api", "http://discord.example/api", "--token-env", TOKEN_ENV,
                                                "markers", "--conversation", CHANNEL])
            self.assertEqual((code, answer["httpStatus"]), (3, None))
            closed = self.discord.api.replace(str(self.discord.server.server_address[1]), "9")
            code, answer = discord_adapter.run(["--api", closed, "--token-env", TOKEN_ENV, "markers",
                                                "--conversation", CHANNEL])
            self.assertEqual((code, answer["httpStatus"]), (3, None))

    def test_the_token_is_never_printed(self) -> None:
        self.discord.fail("GET", r"/api/v10/users/@me", 500, message=f"echo {self.discord.token}")
        code, answer = self.adapter("markers", "--conversation", CHANNEL)
        self.assertEqual(code, 3)
        self.assertNotIn(self.discord.token, json.dumps(answer))

    def test_a_reference_it_did_not_print_is_refused(self) -> None:
        for bad in ("123", "a/b", "/1", ""):
            with self.subTest(bad=bad):
                code, answer = self.adapter("amend", "--message", bad, "--body-file", self.file("x"))
                self.assertEqual((code, answer["httpStatus"]), (3, 400))

    def test_the_command_form_prints_one_json_object(self) -> None:
        environ = {**os.environ, TOKEN_ENV: self.discord.token}
        done = subprocess.run([sys.executable, "-B", str(ADAPTER), "--api", self.discord.api, "--token-env", TOKEN_ENV,
                               "post", "--conversation", CHANNEL, "--marker", "m", "--body-file", self.file("hi")],
                              capture_output=True, text=True, env=environ, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(set(json.loads(done.stdout)), {"messageRef"})


class DiscordFixtureNoteTests(unittest.TestCase):
    """The exchange says plainly what it is, every shape names its page, and the captured shapes hold what Discord sent."""

    CAPTURE = ROOT / "tests/fixtures/messaging/discord-capture-2026-12-09.json"

    def test_the_note_says_what_was_documented_and_what_was_captured(self) -> None:
        note = " ".join((ROOT / "tests/fixtures/messaging/NOTE.md").read_text(encoding="utf-8").split())
        self.assertIn("first **derived from Discord's developer documentation on 2026-12-09**", note)
        self.assertIn("then **checked against a live exchange with Discord on 2026-12-09**, before the first real question", note)
        for fact in ("Starting a thread from a message", "The message text limit", "The field that keeps the marker",
                     "The field naming the message a reply answers", "How a bot edits its own message",
                     "The rate-limit answer", "Reading members' text, and telling withheld from empty",
                     "What the live exchange confirmed"):
            with self.subTest(fact=fact):
                self.assertIn(fact, note)

    def test_every_shape_names_a_documentation_page(self) -> None:
        shapes = json.loads((ROOT / "tests/fixtures/messaging/discord-shapes.json").read_text(encoding="utf-8"))
        for name, entry in shapes["shapes"].items():
            with self.subTest(shape=name):
                self.assertTrue(entry["source"].startswith("https://docs.discord.com/developers/"))

    def test_each_captured_shape_holds_every_field_discord_sent(self) -> None:
        shapes = json.loads((ROOT / "tests/fixtures/messaging/discord-shapes.json").read_text(encoding="utf-8"))["shapes"]
        exchange = json.loads(self.CAPTURE.read_text(encoding="utf-8"))["exchange"]
        member = next(item["author"] for step in exchange if isinstance(step["answer"], list)
                      for item in step["answer"] if not item["author"].get("bot"))
        live = {
            "user": next(step["answer"] for step in exchange if step["path"] == "/users/@me"),
            "member": member,
            "message": next(step["answer"] for step in exchange if step["op"] == "root" and step["method"] == "POST"),
            "thread": next(step["answer"] for step in exchange if step["path"].endswith("/threads")),
            "error": next(step["answer"] for step in exchange if step["status"] == 404),
        }
        self.assertEqual({name for name, entry in shapes.items() if entry.get("captured")}, set(live))
        for name, answer in live.items():
            with self.subTest(shape=name):
                self.assertLessEqual(set(answer), set(shapes[name]["value"]))

    def test_the_capture_matches_what_the_adapter_returns_against_the_fake(self) -> None:
        capture = json.loads(self.CAPTURE.read_text(encoding="utf-8"))
        results = capture["results"]
        self.assertEqual(results["describe"], {"postLimit": discord_adapter.POST_LIMIT, "fetch": True})
        self.assertEqual([item["text"] for item in results["fetch1"]["messages"]], ["ok"])
        self.assertEqual(results["fetch0"]["messages"], [])
        self.assertEqual([item["marker"] for item in results["markersThread"]["markers"]], ["capture.reply1", "capture.reply2"])
        threads = [step for step in capture["exchange"] if step["path"].endswith("/threads")]
        self.assertEqual(len(threads), 1, "the second reply went into the existing thread")
        listed = next(step["answer"] for step in capture["exchange"]
                      if step["op"] == "fetch1" and isinstance(step["answer"], list) and len(step["answer"]) > 1)
        self.assertEqual([int(item["id"]) for item in listed], sorted((int(item["id"]) for item in listed), reverse=True))
        self.assertIn(21, [item["type"] for item in listed])
        self.assertNotIn("Authorization", json.dumps(capture))


class MessagingDocsBlockTests(unittest.TestCase):
    """The messaging blocks the adoption guide and the configuration reference teach are ones the tool accepts, with
    the defaults and floors it applies."""

    @classmethod
    def setUpClass(cls) -> None:
        import re
        scripts = str(ROOT / "skills/run-delivery/scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import messaging
        cls.messaging, cls.re = messaging, re
        cls.guide = (ROOT / "skills/run-delivery/references/adopting.md").read_text(encoding="utf-8")
        cls.reference = (ROOT / "skills/run-delivery/references/config.md").read_text(encoding="utf-8")

    def section(self, text: str, heading: str) -> str:
        start = text.index(f"\n{heading}\n")
        level = heading.split(" ", 1)[0]
        rest = text[start + len(heading) + 2:]
        ends = [rest.find(f"\n{marks} ") for marks in ("#" * n for n in range(1, len(level) + 1))]
        ends = [end for end in ends if end >= 0]
        return rest[:min(ends)] if ends else rest

    def block(self, section: str, fence: str) -> str:
        found = self.re.search(rf"^```{self.re.escape(fence)}\n(.*?)^```$", section, self.re.S | self.re.M)
        self.assertIsNotNone(found, fence)
        return found.group(1)

    def test_the_guides_block_is_accepted_and_its_token_is_the_one_exported(self) -> None:
        section = self.section(self.guide, "### A messaging channel (optional)")
        block = json.loads(self.block(section, "json example outline"))
        self.assertEqual(self.messaging.settings(block)["problems"], [])
        exported = self.re.search(r"^export (\w+)=", self.block(section, "sh example outline ~/.zshenv"), self.re.M)
        self.assertEqual(block["messaging"]["tokenEnv"], exported.group(1))

    def test_the_references_block_is_accepted_with_the_defaults_and_floors_the_tool_applies(self) -> None:
        text = self.block(self.section(self.reference, "## The messaging channel"), "jsonc")
        block = json.loads(self.re.sub(r"\s*//[^\n]*", "", text))
        found = self.messaging.settings(block)
        self.assertEqual(found["problems"], [])
        m = self.messaging
        for field, default, least in (("pollSeconds", m.POLL_SECONDS, m.POLL_LEAST),
                                      ("quietSeconds", m.QUIET_SECONDS, m.QUIET_LEAST)):
            self.assertIn(f'"{field}": {default},', text)
            self.assertRegex(text, rf'"{field}": {default},\s*// default {default}, at least {least}\n')
            self.assertEqual(found["conf"][field], default)
        self.assertIn(f'"keepCharacters": {m.KEEP_CHARACTERS} ', text)
        self.assertEqual(found["conf"]["keepCharacters"], m.KEEP_CHARACTERS)

    def test_the_guide_links_the_adapter_contract_by_its_heading(self) -> None:
        self.assertIn("(config.md#the-messaging-adapter-contract-messaging-adapter1)", self.guide)
        self.assertIn("\n## The messaging adapter contract (`messaging-adapter/1`)\n", self.reference)


if __name__ == "__main__":
    unittest.main()
