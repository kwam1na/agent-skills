"""The `messaging-adapter/1` contract: one conformance class every adapter passes.

`MessagingAdapterConformance` holds the shape and value rows. An adapter's test
class mixes it into `unittest.TestCase` and supplies a harness from
`make_harness()`, an object with:

- `conversation`: the conversation every row posts in;
- `run(*args) -> (exit status, printed object)`: one operation, its arguments after the
  operation's name exactly as the contract writes them;
- `member`: a sender identity outside the adapter, as the provider reports it in `senderRef`;
- `reply(parent, sender, text) -> messageRef`: a member's message answering `parent`;
- `reply_during_fetch(parent, sender, text)`: a member's reply to `parent` that lands
  while the next `fetch` is reading another named root's thread;
- `sent_text(post_answer) -> str`: the message text the provider received for that post,
  marker included wherever the adapter carries it in the text;
- `provider_limit`: the provider's own limit on that text;
- `last_parent() -> str`: the post the last `post --reply-to` named in what it sent;
- `last_amended() -> str`: the message the last `amend` named in what it sent;
- `fail_next(operation)`: make the next answer of `operation` a provider failure.

The fake below answers from its own recorded arguments; an adapter for a real provider
answers from its recorded exchange.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fixtures import messaging_adapter_fake as fake

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "skills/run-delivery/references/config.md"


class MessagingAdapterConformance:
    """The rows every `messaging-adapter/1` adapter passes. Mix into `unittest.TestCase`."""

    def make_harness(self):  # pragma: no cover - each adapter supplies its own
        raise NotImplementedError

    def setUp(self) -> None:
        super().setUp()
        self.adapter = self.make_harness()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name)
        self.bodies = 0

    # helpers

    def body(self, text: str) -> str:
        self.bodies += 1
        path = self.folder / f"body-{self.bodies}.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def ok(self, *args: str) -> dict:
        code, answer = self.adapter.run(*args)
        self.assertEqual(code, 0, answer)
        return answer

    def post(self, marker: str, text: str = "a post", reply_to: str | None = None) -> str:
        args = ["post", "--conversation", self.adapter.conversation, "--marker", marker,
                "--body-file", self.body(text)]
        if reply_to is not None:
            args += ["--reply-to", reply_to]
        return self.ok(*args)["messageRef"]

    def fetch(self, roots: list[str], after: str | None = None) -> dict:
        args = ["fetch", "--conversation", self.adapter.conversation, "--roots", ",".join(roots)]
        if after is not None:
            args += ["--after", after]
        return self.ok(*args)

    # Contract, shape

    def test_every_operation_prints_exactly_its_keys(self) -> None:
        described = self.ok("describe")
        self.assertEqual(set(described), {"postLimit", "fetch"})
        self.assertIsInstance(described["postLimit"], int)
        self.assertIsInstance(described["fetch"], bool)
        root = self.post("shape-root")
        self.assertEqual(set(self.ok("post", "--conversation", self.adapter.conversation, "--marker", "shape-reply",
                                     "--body-file", self.body("reply"), "--reply-to", root)), {"messageRef"})
        self.assertEqual(self.ok("amend", "--message", root, "--body-file", self.body("amended")), {})
        listed = self.ok("markers", "--conversation", self.adapter.conversation)
        self.assertEqual(set(listed), {"markers"})
        for entry in listed["markers"]:
            self.assertEqual(set(entry), {"marker", "messageRef"})
        threaded = self.ok("markers", "--conversation", self.adapter.conversation, "--reply-to", root)
        self.assertEqual(set(threaded), {"markers"})
        self.adapter.reply(root, self.adapter.member, "an answer")
        fetched = self.fetch([root])
        self.assertEqual(set(fetched), {"messages", "cursor"})
        self.assertIsInstance(fetched["cursor"], str)
        self.assertTrue(fetched["messages"])
        for message in fetched["messages"]:
            self.assertEqual(set(message), {"messageRef", "senderRef", "replyTo", "text", "at"})

    def test_a_failure_exits_non_zero_with_error_and_status(self) -> None:
        self.adapter.fail_next("post")
        code, answer = self.adapter.run("post", "--conversation", self.adapter.conversation, "--marker", "m",
                                        "--body-file", self.body("refused"))
        self.assertNotEqual(code, 0)
        self.assertEqual(set(answer), {"error", "httpStatus"})
        self.assertIsInstance(answer["error"], str)
        self.assertTrue(answer["error"])
        self.assertTrue(answer["httpStatus"] is None or isinstance(answer["httpStatus"], int))

    # Contract, values

    def test_a_posted_marker_is_listed_with_the_same_reference(self) -> None:
        reference = self.post("home-1")
        listed = self.ok("markers", "--conversation", self.adapter.conversation)["markers"]
        self.assertIn({"marker": "home-1", "messageRef": reference}, listed)

    def test_a_threaded_marker_is_listed_under_its_parent(self) -> None:
        root = self.post("root-1")
        reply = self.post("reply-1", "a reply", reply_to=root)
        threaded = self.ok("markers", "--conversation", self.adapter.conversation, "--reply-to", root)["markers"]
        self.assertIn({"marker": "reply-1", "messageRef": reply}, threaded)
        self.assertNotIn("root-1", [entry["marker"] for entry in threaded])
        top = self.ok("markers", "--conversation", self.adapter.conversation)["markers"]
        self.assertNotIn("reply-1", [entry["marker"] for entry in top])

    def test_a_reply_names_its_parent_and_an_amend_its_target(self) -> None:
        root = self.post("root-2")
        self.post("reply-2", "a reply", reply_to=root)
        self.assertEqual(self.adapter.last_parent(), root)
        self.ok("amend", "--message", root, "--body-file", self.body("answered"))
        self.assertEqual(self.adapter.last_amended(), root)

    def test_a_fetched_reply_names_its_root_and_its_sender(self) -> None:
        root = self.post("question-1")
        sent = self.adapter.reply(root, self.adapter.member, "yes")
        messages = self.fetch([root])["messages"]
        self.assertEqual([message["messageRef"] for message in messages], [sent])
        self.assertEqual(messages[0]["replyTo"], root)
        self.assertEqual(messages[0]["senderRef"], self.adapter.member)
        self.assertEqual(messages[0]["text"], "yes")

    def test_fetch_leaves_out_other_roots_old_replies_and_its_own_posts(self) -> None:
        first, second, unnamed = self.post("q-a"), self.post("q-b"), self.post("q-c")
        early = self.adapter.reply(first, self.adapter.member, "early")
        cursor = self.fetch([first, second])["cursor"]
        later_second = self.adapter.reply(second, self.adapter.member, "second root")
        self.adapter.reply(unnamed, self.adapter.member, "not named")
        self.post("own-reply", "the adapter's own reply", reply_to=first)
        later_first = self.adapter.reply(first, self.adapter.member, "first root")
        messages = self.fetch([first, second], after=cursor)["messages"]
        self.assertEqual([message["messageRef"] for message in messages], [later_second, later_first])
        self.assertNotIn(early, [message["messageRef"] for message in messages])
        self.assertEqual([message["replyTo"] for message in messages], [second, first])

    def test_a_reply_landing_during_a_fetch_is_returned_by_the_next(self) -> None:
        first, second = self.post("q-d"), self.post("q-e")
        self.adapter.reply_during_fetch(first, self.adapter.member, "landed meanwhile")
        answer = self.fetch([first, second])
        seen = [message["text"] for message in answer["messages"]]
        following = self.fetch([first, second], after=answer["cursor"])
        later = [message["text"] for message in following["messages"]]
        self.assertIn("landed meanwhile", seen + later)
        self.assertIn("landed meanwhile", later)

    def test_a_root_with_no_replies_is_not_a_failure(self) -> None:
        root = self.post("quiet")
        self.assertEqual(self.fetch([root])["messages"], [])

    def test_a_body_at_the_post_limit_is_sent_within_the_providers_limit(self) -> None:
        limit = self.ok("describe")["postLimit"]
        answer = self.ok("post", "--conversation", self.adapter.conversation, "--marker", "limit-1",
                         "--body-file", self.body("x" * limit))
        self.assertLessEqual(len(self.adapter.sent_text(answer)), self.adapter.provider_limit)


class FakeHarness:
    member = "member-1"

    def __init__(self, folder: Path) -> None:
        self.channel = fake.FakeChannel(folder / "fake-state.json")
        self.conversation = self.channel.conversation
        self.provider_limit = fake.DEFAULT_POST_LIMIT

    def run(self, *args: str):
        return self.channel.run(*args)

    def reply(self, parent: str, sender: str, text: str) -> str:
        return self.channel.reply(parent, sender, text)

    def reply_during_fetch(self, parent: str, sender: str, text: str) -> None:
        self.channel.reply_later(parent, sender, text)

    def sent_text(self, answer: dict) -> str:
        return self.channel.calls("post")[-1]["body"]

    def last_parent(self) -> str:
        return self.channel.calls("post")[-1]["options"]["reply-to"]

    def last_amended(self) -> str:
        return self.channel.calls("amend")[-1]["options"]["message"]

    def fail_next(self, operation: str) -> None:
        self.channel.fail(operation, "scripted refusal", 503)


class FakeAdapterConformanceTests(MessagingAdapterConformance, unittest.TestCase):
    def make_harness(self) -> FakeHarness:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        return FakeHarness(Path(holder.name))


class FakeAdapterTests(unittest.TestCase):
    """What the loop's tests lean on beyond the conformance rows."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = Path(holder.name)
        self.channel = fake.FakeChannel(self.folder / "state.json")
        self.body = self.folder / "body.txt"
        self.body.write_text("hello", encoding="utf-8")

    def post(self, marker: str, *extra: str) -> tuple[int, dict]:
        return self.channel.run("post", "--conversation", self.channel.conversation, "--marker", marker,
                                "--body-file", str(self.body), *extra)

    def test_the_command_form_prints_one_json_object(self) -> None:
        completed = subprocess.run([*self.channel.argv(), "post", "--conversation", "c", "--marker", "m",
                                    "--body-file", str(self.body)], capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), {"messageRef": "m1"})
        refused = subprocess.run([*self.channel.argv(), "amend", "--message", "m9", "--body-file", str(self.body)],
                                 capture_output=True, text=True, check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(json.loads(refused.stdout)["httpStatus"], 404)

    def test_an_applied_failure_keeps_the_post_and_markers_lists_it(self) -> None:
        self.channel.fail("post", "timed out", None, applied=True)
        code, answer = self.post("uncertain-1")
        self.assertEqual((code, answer), (1, {"error": "timed out", "httpStatus": None}))
        code, listed = self.channel.run("markers", "--conversation", self.channel.conversation)
        self.assertEqual(listed["markers"], [{"marker": "uncertain-1", "messageRef": "m1"}])
        self.assertEqual(self.post("next")[0], 0)

    def test_an_unapplied_failure_keeps_nothing(self) -> None:
        self.channel.fail("post", "unavailable", 503)
        self.assertEqual(self.post("lost-1"), (1, {"error": "unavailable", "httpStatus": 503}))
        self.assertEqual(self.channel.run("markers", "--conversation", self.channel.conversation)[1],
                         {"markers": []})

    def test_refusals_carry_the_providers_status(self) -> None:
        self.channel.configure(post_limit=3)
        self.assertEqual(self.post("long")[1]["httpStatus"], 400)
        self.channel.configure(post_limit=100)
        self.assertEqual(self.post("orphan", "--reply-to", "m42")[1]["httpStatus"], 404)
        member = self.channel.post("member-1", "a member's message")
        code, answer = self.channel.run("amend", "--message", member, "--body-file", str(self.body))
        self.assertEqual((code, answer["httpStatus"]), (1, 403))
        own = self.post("own")[1]["messageRef"]
        elsewhere = self.channel.post("member-1", "in another conversation", conversation="elsewhere")
        self.assertEqual(self.post("across", "--reply-to", elsewhere)[1]["httpStatus"], 404)
        self.assertEqual(self.channel.run("markers", "--conversation", self.channel.conversation,
                                          "--reply-to", "m42")[1]["httpStatus"], 404)
        long = self.folder / "long.txt"
        long.write_text("x" * 101, encoding="utf-8")
        code, answer = self.channel.run("amend", "--message", own, "--body-file", str(long))
        self.assertEqual((code, answer["httpStatus"]), (1, 400))
        self.assertEqual(self.channel.message(own)["text"], "hello")
        code, answer = self.channel.run("fetch", "--conversation", self.channel.conversation, "--roots", own,
                                        "--after", "x")
        self.assertEqual((code, answer["httpStatus"]), (1, 400))

    def test_an_amend_replaces_only_the_named_posts_text(self) -> None:
        first, second = self.post("first")[1]["messageRef"], self.post("second")[1]["messageRef"]
        amended = self.folder / "amended.txt"
        amended.write_text("answered", encoding="utf-8")
        self.assertEqual(self.channel.run("amend", "--message", first, "--body-file", str(amended)), (0, {}))
        self.assertEqual(self.channel.message(first)["text"], "answered")
        self.assertEqual(self.channel.message(second)["text"], "hello")

    def test_an_outbound_only_setup_says_so_and_cannot_fetch(self) -> None:
        self.channel.configure(fetch=False, post_limit=500)
        self.assertEqual(self.channel.run("describe"), (0, {"postLimit": 500, "fetch": False}))
        code, answer = self.channel.run("fetch", "--conversation", "c", "--roots", "m1")
        self.assertEqual(code, 1)
        self.assertEqual(set(answer), {"error", "httpStatus"})

    def test_a_reply_inside_a_thread_hangs_from_the_root(self) -> None:
        root = self.post("q")[1]["messageRef"]
        first = self.channel.reply(root, "member-1", "first")
        second = self.channel.reply(first, "member-2", "answering the first")
        messages = self.channel.run("fetch", "--conversation", self.channel.conversation, "--roots", root)[1]
        self.assertEqual([(m["messageRef"], m["replyTo"], m["senderRef"]) for m in messages["messages"]],
                         [(first, root, "member-1"), (second, root, "member-2")])

    def test_another_conversation_is_never_fetched(self) -> None:
        root = self.post("q")[1]["messageRef"]
        self.channel.reply(root, "member-1", "here")
        code, answer = self.channel.run("fetch", "--conversation", "elsewhere", "--roots", root)
        self.assertEqual((code, answer["messages"]), (0, []))

    def test_a_token_variable_named_must_be_set(self) -> None:
        variable = "MESSAGING_FAKE_TEST_TOKEN"
        os.environ.pop(variable, None)
        code, answer = fake.run(["--state", str(self.channel.state), "--token-env", variable, "describe"])
        self.assertEqual((code, answer["httpStatus"]), (1, 401))
        os.environ[variable] = "present"
        self.addCleanup(os.environ.pop, variable, None)
        self.assertEqual(fake.run(["--state", str(self.channel.state), "--token-env", variable, "describe"])[0], 0)

    def test_every_call_is_recorded_with_its_arguments_and_body(self) -> None:
        self.post("recorded")
        calls = self.channel.calls("post")
        self.assertEqual(calls[-1]["options"]["marker"], "recorded")
        self.assertEqual(calls[-1]["body"], "hello")


class ContractDocumentTests(unittest.TestCase):
    def section(self) -> str:
        text = CONFIG.read_text(encoding="utf-8")
        start = text.index("## The messaging adapter contract (`messaging-adapter/1`)")
        end = text.find("\n#", start + 1)
        return " ".join(text[start:end if end != -1 else None].split())

    def test_the_contract_section_names_every_operation_and_field(self) -> None:
        section = self.section()
        for phrase in (
            '`describe` prints `{"postLimit", "fetch"}`',
            "`post --conversation C --marker M --body-file F [--reply-to REF]` prints `{\"messageRef\"}`",
            "`amend --message REF --body-file F` prints `{}`",
            '`markers --conversation C [--reply-to REF]` prints `{"markers": [{"marker", "messageRef"}]}`',
            "`fetch --conversation C --roots REF,... [--after CURSOR]`",
            '`{"messages": [{"messageRef", "senderRef", "replyTo", "text", "at"}], "cursor"}`',
            "`replyTo`",
            "never the adapter's own posts",
            "taken before its first read",
            "A named root that has no replies yet is not a failure.",
            'A failure exits non-zero and prints `{"error", "httpStatus"}`',
            "An adapter that cannot fetch is outbound-only",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, section)

    def test_the_contract_section_names_no_provider(self) -> None:
        # The neutral contract carries no provider shape: every provider field lives in its adapter.
        section = self.section().lower()
        for word in ("discord", "slack", "channel_id", "thread_ts", "guild", "webhook"):
            with self.subTest(word=word):
                self.assertNotIn(word, section)


if __name__ == "__main__":
    unittest.main()
