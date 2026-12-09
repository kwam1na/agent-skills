"""The messaging loop's outbound half: the `messaging` block and its refusals in doctor, lead-setup and lead-init, the
supervisor child, the home post, each fact posted once where it belongs, the operator's items posted and amended,
uncertain posts settled by markers, what a post may hold, and the `listener` item under Not listening.

Every loop row runs in this process against the file-backed fake `messaging-adapter/1` command, called through the
loop's own adapter wrapper, on a real record the state tool writes; the loop's clock is the test's. No test reaches a
provider.
"""

from __future__ import annotations

import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import test_waits as waits
from tests.fixtures import messaging_adapter_fake as fake

run_delivery, state_tool = waits.run_delivery, waits.state_tool
messaging = run_delivery.messaging
BASE = {"base": {"ref": "main", "head": "a" * 40}}
OPTIONS = [{"id": "ship", "label": "Ship it today"}, {"id": "hold", "label": "Hold it a week"}]


class InProcessAdapter(messaging.Adapter):
    """The loop's adapter wrapper, its command run in this process: the fake's `run` stands for the subprocess."""

    def __init__(self, channel: fake.FakeChannel):
        self.channel = channel
        self.prefix = ["fake"]

    def call(self, *args: str) -> dict:
        status, answer = self.channel.run(*args)
        if status == 0:
            return answer
        raise messaging.AdapterFailure(f"{args[0]}: {answer.get('error')}", answer.get("httpStatus"))


def stamp(at: float) -> str:
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def block(**given) -> dict:
    return {"adapter": ["fake"], "conversation": "conversation-1", "roster": [{"sender": "u-ama", "label": "Ama"}],
            **given}


class Channel(unittest.TestCase):
    """A fresh record and fake channel for each case, and loops run against them in this process."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.state = self.root / "state"
        state_tool.init(self.state, "Messaging")
        state_tool.append_journal(self.state, kind="record.started", data=BASE)
        self.channel = fake.FakeChannel(self.root / "fake.json")
        self.items: list[dict] = []
        self.now = [1_000_000.0]
        self.secrets: list[str] = []
        self.url: str | None = None

    def conf(self, **given) -> dict:
        found = messaging.settings({"messaging": block(**given)})
        self.assertEqual(found["problems"], [])
        return found["conf"]

    def loop(self, **given) -> messaging.Loop:
        return messaging.Loop(self.state, "V-1", self.conf(**given), InProcessAdapter(self.channel),
                              secrets=self.secrets, clock=lambda: self.now[0], needs=lambda: list(self.items),
                              hosted_url=lambda: self.url)

    def journal(self, kind: str, subject: str | None = None, **data) -> int:
        return state_tool.append_journal(self.state, kind=kind, data=data, subject=subject)["id"]

    def ask(self, text: str = "Ship the candidate?", **data) -> int:
        return self.journal("question.asked", text=text, recommendation="Ship it.", reason="release-approval",
                            holding=True, **data)

    def answer(self, question: int, **data) -> int:
        return self.journal("question.answered", question=question, answer="Ship it.", by="Ama", via="session", **data)

    def received(self, reply_to: str, ref: str, **data) -> int:
        return self.journal("message.received", sender="Ama", senderRef="u-ama", messageRef=ref, replyTo=reply_to,
                            text="How far along is it?", truncated=False, **data)

    def posts(self) -> list[dict]:
        return self.channel.calls("post")

    def amends(self) -> list[dict]:
        return self.channel.calls("amend")

    def ledger(self) -> list[dict]:
        return messaging.read_ledger(self.state)

    def ref_of(self, journal_id: int) -> str:
        return next(line["messageRef"] for line in self.ledger()
                    if line.get("journal") == journal_id and line.get("action") == "post")

    def home_ref(self) -> str:
        return next(line["messageRef"] for line in self.ledger() if line.get("home"))

    def lease(self, at: float) -> None:
        (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps({"pid": os.getpid(), "updatedAt": stamp(at)}))

    def no_lease(self) -> None:
        (self.state / messaging.LEAD_WAIT_LEASE).unlink(missing_ok=True)


class OutboundOnceTests(Channel):
    def test_each_fact_posts_once_across_two_runs_and_a_question_item_adds_no_post(self) -> None:
        question = self.ask()
        self.items = [{"kind": "question", "who": "operator", "source": f"journal entry {question}",
                       "saidAll": {"headline": f"Question {question} for the operator"}}]
        first = self.loop()
        first.pass_once()
        message = self.received(self.ref_of(question), "m-1")
        self.journal("decision.recorded", text="Hold the close", why="The operator asked")
        self.journal("message.sent", text="It is nearly done.", inReplyTo=question)
        self.answer(question)
        self.journal("message.sent", text="Thanks.", inReplyTo=message)
        self.journal("delivery.closed")
        first.pass_once()
        second = self.loop()
        second.pass_once()
        second.pass_once()
        facts = [entry for entry in state_tool.read_journal(self.state)
                 if entry["kind"] in ("question.asked", "question.answered", "message.sent", "delivery.closed")]
        self.assertEqual(len(self.posts()), len(facts) + 1, "each fact once, and the home post")
        self.assertEqual(len({call["options"]["marker"] for call in self.posts()}), len(self.posts()))

    def test_a_record_with_entries_and_no_home_post_gets_one_first_and_only_once(self) -> None:
        self.ask()
        self.ask("Hold the release?")
        self.loop().pass_once()
        self.loop().pass_once()
        first = self.posts()[0]
        self.assertNotIn("reply-to", first["options"])
        self.assertIn("The V-1 delivery", first["body"])
        self.assertEqual(sum(1 for line in self.ledger() if line.get("home")), 1)
        self.assertEqual(len(self.posts()), 3)

    def test_an_operator_item_posts_on_appearing_and_amends_on_clearing_and_a_flicker_posts_nothing(self) -> None:
        loop = self.loop()
        loop.pass_once()
        before = len(self.posts())
        # Between two passes an item appears and clears again: no pass saw it, so nothing is posted.
        loop.pass_once()
        self.assertEqual(len(self.posts()), before)
        item = {"kind": "laneAsks", "who": "operator", "source": "lane-2's state", "lane": "lane-2",
                "saidAll": {"headline": "lane-2 waits on the operator", "why": "Which port?", "clears": "An answer."}}
        self.items = [item]
        loop.pass_once()
        loop.pass_once()
        self.assertEqual(len(self.posts()), before + 1)
        posted = self.posts()[-1]
        self.assertEqual(posted["options"]["reply-to"], self.home_ref())
        self.assertEqual(posted["body"], "lane-2 waits on the operator\n\nWhich port?\n\nAn answer.")
        self.items = []
        loop.pass_once()
        loop.pass_once()
        self.assertEqual(len(self.posts()), before + 1)
        [amended] = self.amends()
        self.assertEqual(amended["options"]["message"], self.ledger()[-2]["messageRef"])
        self.assertTrue(amended["body"].endswith("Cleared."))
        # It appears again: a post of its own, with a marker of its own.
        self.items = [item]
        loop.pass_once()
        self.assertEqual(len(self.posts()), before + 2)
        self.assertNotEqual(self.posts()[-1]["options"]["marker"], posted["options"]["marker"])

    def test_with_no_messaging_block_no_loop_starts_and_no_ledger_is_written(self) -> None:
        c = SimpleNamespace(flow_raw={}, root=self.root, state=self.state, release=waits.PRODUCT_ROOT, delivery="V-1")
        supervisor = run_delivery.Supervisor.__new__(run_delivery.Supervisor)
        supervisor.c = c
        with mock.patch.object(run_delivery, "planning_phase", lambda c: False), \
                mock.patch.object(run_delivery, "seat_roles", lambda c: None), \
                mock.patch.object(run_delivery, "binding_state", lambda c: None):
            self.assertNotIn("messaging", supervisor.wanted_children())
            self.assertIsNone(supervisor.child_argv("messaging"))
            c.flow_raw = {"messaging": block()}
            self.assertIn("messaging", supervisor.wanted_children())
            argv = supervisor.child_argv("messaging")
            self.assertEqual(argv[2:4], [str(c.release / "skills/run-delivery/scripts/messaging.py"), "serve"])
            self.assertEqual(argv[argv.index("--delivery") + 1], "V-1")
        with mock.patch.object(run_delivery, "planning_phase", lambda c: False), \
                mock.patch.object(run_delivery, "seat_roles", lambda c: {"delivery": False, "queue": False}), \
                mock.patch.object(run_delivery, "binding_state", lambda c: None):
            self.assertNotIn("messaging", supervisor.wanted_children(), "a seat without delivery runs no loop")
        self.assertFalse((self.state / messaging.LEDGER).exists())


class OutboundWhereTests(Channel):
    def test_each_post_lands_where_its_fact_belongs(self) -> None:
        question = self.ask(options=OPTIONS)
        loop = self.loop()
        loop.pass_once()
        home, asked = self.home_ref(), self.ref_of(question)
        under_home = self.received(home, "m-home")
        under_question = self.received(asked, "m-question")
        replies = [self.journal("message.sent", text="On it.", inReplyTo=under_home),
                   self.journal("message.sent", text="Nearly.", inReplyTo=under_question),
                   self.journal("message.sent", text="Soon.", inReplyTo=question)]
        answer = self.answer(question, choice="ship")
        self.items = [{"kind": "laneAsks", "who": "operator", "source": "lane-1's state",
                       "saidAll": {"headline": "lane-1 waits on the operator"}}]
        closed = self.journal("delivery.closed")
        loop.pass_once()
        posts = self.posts()
        self.assertNotIn("reply-to", posts[0]["options"])
        self.assertNotIn("reply-to", posts[1]["options"], "a question is a post of its own")
        self.assertIn("ship: Ship it today", posts[1]["body"])
        landed = {line["journal"]: line.get("replyTo") for line in self.ledger()
                  if line.get("action") == "post" and "journal" in line}
        self.assertEqual([landed[reply] for reply in replies], [home, asked, asked],
                         "a reply to a message lands under the post that message replied to, never the message")
        self.assertEqual(landed[answer], asked)
        self.assertEqual(landed[closed], home)
        by_marker = {call["options"]["marker"]: call for call in posts}
        answered = by_marker[messaging.marker("V-1", messaging.tracker_publisher.init_id(
            state_tool.read_journal(self.state)), f"j{answer}")]
        self.assertTrue(answered["body"].startswith("Recorded: "))
        self.assertNotIn("m-home", json.dumps([call["options"] for call in posts]))
        self.assertNotIn("m-question", json.dumps([call["options"] for call in posts]))
        self.assertEqual(posts[-1]["options"]["reply-to"], home, "the operator item replies to the home post")
        amended = {call["options"]["message"] for call in self.amends()}
        self.assertEqual(amended, {asked, home}, "the answer amends its question, the close amends the home post")


class UncertainPostTests(Channel):
    def test_a_post_markers_lists_is_recorded_and_not_posted_again(self) -> None:
        loop = self.loop()
        loop.pass_once()
        question = self.ask()
        self.channel.fail("post", "the answer was lost", None, applied=True)
        self.assertIn("stopped, to retry", loop.pass_once())
        made = len(self.posts())
        loop.pass_once()
        loop.pass_once()
        self.assertEqual(len(self.posts()), made, "settled by its marker, never posted twice")
        self.assertEqual(self.ref_of(question), self.channel.snapshot()["messages"][-1]["messageRef"])

    def test_a_post_markers_does_not_list_is_posted_on_the_next_pass_once_with_the_same_marker(self) -> None:
        loop = self.loop()
        loop.pass_once()
        self.ask()
        self.channel.fail("post", "the provider was down", None)
        loop.pass_once()
        tried = self.posts()[-1]["options"]["marker"]
        loop.pass_once()
        loop.pass_once()
        markers = [call["options"]["marker"] for call in self.posts()]
        self.assertEqual(markers.count(tried), 2, "tried once, failed, posted once more with the same marker")
        self.assertEqual(sum(1 for message in self.channel.snapshot()["messages"] if message["marker"] == tried), 1)


class WhatAPostHoldsTests(Channel):
    def test_only_the_home_post_carries_the_hosted_link_and_only_with_link_hosted(self) -> None:
        self.url = "https://example.test/d/V-1"
        self.ask()
        self.loop(link="hosted").pass_once()
        self.assertIn(self.url, self.posts()[0]["body"])
        self.assertFalse(any(self.url in call["body"] for call in self.posts()[1:]))
        other = fake.FakeChannel(self.root / "other.json")
        self.channel = other
        (self.state / messaging.LEDGER).unlink()
        self.loop(link="none").pass_once()
        self.assertNotIn(self.url, other.calls("post")[0]["body"])

    def test_a_post_holding_a_configured_secret_is_failed_listed_and_never_sent(self) -> None:
        self.secrets = ["s3cret-token-value"]
        question = self.ask("Rotate s3cret-token-value now?")
        self.loop().pass_once()
        self.assertFalse(any("s3cret-token-value" in call["body"] for call in self.posts()))
        [line] = [line for line in self.ledger() if line.get("journal") == question]
        self.assertEqual((line["outcome"], line["reason"]), ("failed", "it holds a configured secret's value"))
        [item] = run_delivery.messaging_needs(SimpleNamespace(state=self.state))
        self.assertEqual((item["kind"], item["who"], item["holding"]), ("messagingLedger", "lead", False))
        self.assertIn(f"journal entry {question}", item["fields"]["detail"])

    def test_a_body_of_the_post_limit_is_sent_whole_and_a_longer_one_is_cut_to_it_with_a_pointer(self) -> None:
        self.channel.configure(post_limit=120)
        loop = self.loop()
        loop.pass_once()
        exact, longer = "x" * 120, "y" * 121
        for text in (exact, longer):
            self.items = [{"kind": "laneAsks", "who": "operator", "source": text[:1], "saidAll": {"headline": text}}]
            loop.pass_once()
        whole, cut = self.posts()[-2]["body"], self.posts()[-1]["body"]
        self.assertEqual(whole, exact)
        self.assertEqual(len(cut), 120)
        self.assertTrue(cut.endswith("the rest is in the V-1 delivery record.]"))


class ListenerTests(Channel):
    """The `listener` item, posted only once the lead has not been listening for quietSeconds; the loop's clock is
    the test's."""

    def setUp(self) -> None:
        super().setUp()
        self.items = [{"kind": "listener", "who": "lead", "source": "lead-wait.json in the record",
                       "saidAll": {"headline": "The lead isn't listening"}}]

    def listener_posts(self) -> int:
        return sum(1 for call in self.posts() if call["body"].startswith("The lead isn't listening"))

    def at(self, loop: messaging.Loop, seconds: float) -> int:
        self.now[0] = loop.started + seconds
        loop.pass_once()
        return self.listener_posts()

    def test_on_a_first_start_with_no_lease_it_waits_a_full_quiet_stretch(self) -> None:
        loop = self.loop(quietSeconds=60)
        self.assertEqual(self.at(loop, 30), 0)
        self.assertEqual(self.at(loop, 60), 1)
        self.assertEqual(self.at(loop, 90), 1, "posted once while it stands")

    def test_a_wake_shorter_than_the_quiet_stretch_posts_nothing_on_a_loop_long_started(self) -> None:
        loop = self.loop(quietSeconds=60)
        self.lease(loop.started + 500)
        self.at(loop, 500)
        self.no_lease()
        self.assertEqual(self.at(loop, 530), 0)
        self.assertEqual(self.at(loop, 559), 0)
        self.assertEqual(self.at(loop, 560), 1)
        # The lead listens again: the item clears and its post is amended.
        self.lease(loop.started + 600)
        self.at(loop, 600)
        self.assertTrue(self.amends()[-1]["body"].endswith("Cleared."))

    def test_a_restarted_loop_counts_from_its_restart_however_long_ago_the_last_lease(self) -> None:
        first = self.loop(quietSeconds=60)
        self.lease(first.started)
        self.at(first, 0)
        self.no_lease()
        self.now[0] = first.started + 10_000
        restarted = self.loop(quietSeconds=60)
        self.assertEqual(self.at(restarted, 30), 0)
        self.assertEqual(self.at(restarted, 61), 1)


class ProfileTests(unittest.TestCase):
    def test_the_loop_ships_in_run_delivery_linear_and_jira_and_not_in_core_or_bootstrap(self) -> None:
        loop = "skills/run-delivery/scripts/messaging.py"
        root = waits.PRODUCT_ROOT
        for profile, ships in (("run-delivery", True), ("linear", True), ("jira", True), ("core", False),
                               ("bootstrap", False)):
            with self.subTest(profile=profile):
                files = json.loads((root / "profiles" / f"{profile}.json").read_text())["expectedFiles"]
                self.assertEqual(loop in files, ships)


class SettingsTests(unittest.TestCase):
    """The block and its refusals: doctor, lead-setup and lead-init refuse the same block, naming the field, and
    leave its bytes as they were."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.channel = fake.FakeChannel(self.root / "fake.json")

    def config(self, messaging_block: object) -> SimpleNamespace:
        path = self.root / "run-delivery.json"
        path.write_text(json.dumps({"messaging": messaging_block}, indent=2) + "\n")
        return SimpleNamespace(flow_raw=json.loads(path.read_text()), root=self.root, state=None, path=path)

    def doctor(self, c: SimpleNamespace) -> tuple[str, str]:
        doctor = run_delivery.Doctor.__new__(run_delivery.Doctor)
        doctor.c, doctor.delivery = c, None
        return doctor.messaging()

    def setup_refuses(self, c: SimpleNamespace) -> str:
        """lead-setup's refusal: drafting stops before anything is written."""
        c.bases, c.binding_base = [], None
        with mock.patch.object(run_delivery, "tracker_conf", lambda c: {"unrunnable": []}), \
                self.assertRaises(run_delivery.Stop) as refused:
            run_delivery.draft_delivery(c, SimpleNamespace(base=None, key="V-1"))
        return str(refused.exception)

    def init_problems(self, c: SimpleNamespace) -> list[str]:
        """lead-init's problems, everything but the messaging block standing."""
        c.stories, c.shelf = [], SimpleNamespace(json=lambda rel: None)
        with mock.patch.object(run_delivery, "plan_problems", lambda c, keys: []), \
                mock.patch.object(run_delivery, "context_problems", lambda c: []), \
                mock.patch.object(run_delivery, "ready_problem", lambda c: None), \
                mock.patch.object(run_delivery, "node_problem", lambda release: None), \
                mock.patch.object(run_delivery, "remote_base_problem", lambda c: None):
            c.release = waits.PRODUCT_ROOT
            return run_delivery.setup_problems(c)

    def test_an_absent_block_is_an_ok_row(self) -> None:
        c = SimpleNamespace(flow_raw={}, root=self.root, state=None)
        self.assertEqual(messaging.settings({}), {"conf": None, "problems": []})
        self.assertEqual(self.doctor(c)[0], "ok")

    def test_each_malformed_field_is_refused_by_doctor_lead_setup_and_lead_init_naming_it(self) -> None:
        argv = self.channel.argv()
        for field, given in (
                ("adapter", {"adapter": "slack"}),
                ("adapter", {"adapter": []}),
                ("conversation", {"conversation": " "}),
                ("tokenEnv", {"adapter": "discord", "tokenEnv": None}),
                ("pollSeconds", {"pollSeconds": 4}),
                ("quietSeconds", {"quietSeconds": 59}),
                ("keepCharacters", {"keepCharacters": 0}),
                ("roster", {"roster": [{"sender": "u-ama"}]}),
                ("sessionOnly", {"sessionOnly": ["curiosity"]}),
                ("link", {"link": "public"}),
                ("channel", {"channel": "C-1"})):
            with self.subTest(field=field, given=given):
                c = self.config({k: v for k, v in {**block(adapter=argv), **given}.items() if v is not None})
                before = c.path.read_bytes()
                named = f"messaging.{field}"
                status, detail = self.doctor(c)
                self.assertEqual(status, "wrong")
                self.assertIn(named, detail)
                self.assertIn(named, self.setup_refuses(c))
                self.assertTrue(any(named in problem for problem in self.init_problems(c)))
                self.assertEqual(c.path.read_bytes(), before, "nothing writes the block")

    def test_an_argv_block_without_a_token_variable_is_ok(self) -> None:
        status, detail = self.doctor(self.config(block(adapter=self.channel.argv())))
        self.assertEqual(status, "ok", detail)

    def test_an_empty_roster_is_refused_with_an_adapter_that_fetches_and_accepted_with_one_that_does_not(self) -> None:
        c = self.config(block(adapter=self.channel.argv(), roster=[]))
        status, detail = self.doctor(c)
        self.assertEqual(status, "wrong")
        self.assertIn("messaging.roster is empty", detail)
        self.channel.configure(fetch=False)
        status, detail = self.doctor(c)
        self.assertEqual(status, "warn", detail)
        self.assertIn("outbound-only", detail)

    def test_a_missing_token_is_refused_where_the_loop_runs_and_a_warning_on_another_seat(self) -> None:
        c = self.config(block(adapter=self.channel.argv(), tokenEnv="MESSAGING_TEST_TOKEN_UNSET"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MESSAGING_TEST_TOKEN_UNSET", None)
            for roles, status in ((None, "wrong"), ({"delivery": True}, "wrong"), ({"delivery": False}, "warn")):
                with self.subTest(roles=roles), mock.patch.object(run_delivery, "seat_roles", lambda c, r=roles: r):
                    found, detail = self.doctor(c)
                    self.assertEqual(found, status)
                    self.assertIn("MESSAGING_TEST_TOKEN_UNSET", detail)
                    if status == "warn":
                        self.assertIn("this seat runs no messaging loop", detail)


if __name__ == "__main__":
    unittest.main()
