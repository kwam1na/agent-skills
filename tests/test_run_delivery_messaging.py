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
import subprocess
import sys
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

    def loop(self, needs=None, **given) -> messaging.Loop:
        """A loop on the record; `needs=False` reads "Needs you" from the record's needs-you.json, as in production."""
        chosen = None if needs is False else needs or (lambda: list(self.items))
        return messaging.Loop(self.state, "V-1", self.conf(**given), InProcessAdapter(self.channel),
                              secrets=self.secrets, clock=lambda: self.now[0], needs=chosen,
                              hosted_url=lambda: self.url)

    def write_needs(self, items: list[dict] | None) -> None:
        """needs-you.json as the supervisor writes it (delivery-needs-you/1): running with its items, or not running."""
        (self.state / messaging.NEEDS_FILE).write_text(json.dumps(
            {"spec": "delivery-needs-you/1", "running": items is not None, "pass": 1, "at": "2026-12-09T00:00:00Z",
             "items": items or []}, indent=2) + "\n")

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
        return next(line["messageRef"] for line in self.ledger() if line.get("home") and line["outcome"] == "post")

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
        item = {"kind": "laneAsks", "who": "operator", "source": "lane-2's state", "lane": "lane-2",
                "saidAll": {"headline": "lane-2 waits on the operator", "why": "Which port?", "clears": "An answer."}}
        # "Needs you" is sampled once a pass: an item there on the first read and gone on the next is judged on one.
        reads = []
        flicker = self.loop(needs=lambda: reads.append(1) or ([item] if len(reads) == 1 else []))
        flicker.pass_once()
        self.assertEqual((len(self.posts()), len(self.amends())), (2, 0), "the home post and the item, no amend")
        # An item already posted, on a pass whose second read would drop it, stays: no amend either.
        reads.clear()
        flicker.pass_once()
        self.assertEqual((len(self.posts()), len(self.amends())), (2, 0), "judged on the pass's one sample")
        self.channel = fake.FakeChannel(self.root / "fresh.json")
        (self.state / messaging.LEDGER).unlink()
        loop = self.loop()
        loop.pass_once()
        before = len(self.posts())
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
            c.flow_raw = {"messaging": block(link="public")}
            self.assertIsNone(supervisor.child_argv("messaging"), "a malformed block starts no loop")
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
        [question_amend] = [call for call in self.amends() if call["options"]["message"] == asked]
        self.assertIn(f"Answered: journal entry {answer}.", question_amend["body"])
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
        # The lead listens again: "Needs you" drops the item, and its post is amended.
        self.lease(loop.started + 600)
        self.items = []
        self.at(loop, 600)
        self.assertTrue(self.amends()[-1]["body"].endswith("Cleared."))

    def test_a_restarted_loop_keeps_an_open_listener_post_while_it_stays_listed(self) -> None:
        first = self.loop(quietSeconds=60)
        self.assertEqual(self.at(first, 60), 1)
        self.now[0] = first.started + 100
        restarted = self.loop(quietSeconds=60)
        self.assertEqual(self.at(restarted, 10), 1)
        self.assertEqual(self.amends(), [], "still not listening: never called cleared")

    def test_a_stale_lease_or_a_dead_pid_is_no_lease(self) -> None:
        loop = self.loop(quietSeconds=60)
        at = loop.started + 1000
        (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps(
            {"pid": os.getpid(), "updatedAt": stamp(at - messaging.LEASE_LIVE_SECONDS)}))
        self.assertFalse(messaging.lease_live(self.state, at), "a lease as old as LEASE_LIVE_SECONDS is not live")
        self.assertTrue(messaging.lease_live(self.state, at - 1))
        done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps(
            {"pid": int(done.stdout), "updatedAt": stamp(at)}))
        self.assertFalse(messaging.lease_live(self.state, at), "a fresh lease whose pid is gone is not live")
        # A stale lease leaves the lead not listening: the listener item is posted once quietSeconds pass.
        (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps(
            {"pid": os.getpid(), "updatedAt": stamp(loop.started - 200)}))
        self.assertEqual(self.at(loop, 60), 1)

    def test_a_restarted_loop_counts_from_its_restart_however_long_ago_the_last_lease(self) -> None:
        first = self.loop(quietSeconds=60)
        self.lease(first.started)
        self.at(first, 0)
        self.no_lease()
        self.now[0] = first.started + 10_000
        restarted = self.loop(quietSeconds=60)
        self.assertEqual(self.at(restarted, 30), 0)
        self.assertEqual(self.at(restarted, 61), 1)


class NeedsFileTests(Channel):
    """The loop's own source of items: needs-you.json as the supervisor writes it."""

    ITEM = {"holding": True, "source": "lane-2's state", "kind": "laneAsks", "who": "operator", "lane": "lane-2",
            "text": "lane-2 waits on the operator: Which port?", "clears": "the lane no longer waiting",
            "said": {"headline": "lane-2 waits on the operator", "why": "Which port?",
                     "clears": "Clears when lane-2 no longer waits.", "who": "The operator acts."}}

    def test_a_running_list_is_posted_and_a_stopped_or_missing_one_moves_nothing(self) -> None:
        loop = self.loop(needs=False)
        loop.pass_once()
        self.assertEqual(len(self.posts()), 1, "no list yet: only the home post")
        self.write_needs([self.ITEM, {**self.ITEM, "who": "lead", "source": "other", "kind": "laneBlocked"}])
        loop.pass_once()
        [posted] = self.posts()[1:]
        self.assertEqual((posted["options"]["reply-to"], posted["body"]),
                         (self.home_ref(), "lane-2 waits on the operator\n\nWhich port?\n\n"
                                           "Clears when lane-2 no longer waits."))
        # The supervisor stops, and a new one starts its loop before its first pass writes the list again.
        self.write_needs(None)
        loop.pass_once()
        restarted = self.loop(needs=False)
        restarted.pass_once()
        (self.state / messaging.NEEDS_FILE).unlink()
        restarted.pass_once()
        self.assertEqual((len(self.posts()), self.amends()), (2, []), "neither cleared nor posted again")
        self.write_needs([self.ITEM])
        restarted.pass_once()
        self.assertEqual((len(self.posts()), self.amends()), (2, []))
        self.write_needs([])
        restarted.pass_once()
        self.assertEqual(len(self.amends()), 1, "cleared once a running list drops it")


class FailureTests(Channel):
    def test_a_permanent_refusal_is_failed_and_the_pass_goes_on_and_a_transient_one_stops_it(self) -> None:
        loop = self.loop()
        loop.pass_once()
        refused, later = self.ask("Refused?"), self.ask("Later?")
        self.channel.fail("post", "forbidden", 400)
        loop.pass_once()
        line = next(line for line in self.ledger() if line.get("journal") == refused)
        self.assertEqual((line["outcome"], line["reason"]), ("failed", "post: forbidden"))
        self.assertIsNotNone(self.ref_of(later), "the pass went on to the later fact")
        for status in (429, 503):
            with self.subTest(status=status):
                question = self.ask(f"After {status}?")
                self.channel.fail("post", "busy", status)
                self.assertIn("stopped, to retry", loop.pass_once())
                self.assertFalse(any(line.get("journal") == question for line in self.ledger()))
                loop.pass_once()
                self.assertIsNotNone(self.ref_of(question))

    def test_a_failing_home_post_is_listed_once_and_tried_until_it_posts_and_what_replies_to_it_waits(self) -> None:
        self.ask()
        closed = self.journal("delivery.closed")
        self.items = [{"kind": "drafts", "who": "operator", "source": "acceptance",
                       "saidAll": {"headline": "APP-1 waits to be marked ready"}}]
        loop = self.loop()
        for _ in range(3):
            self.channel.fail("post", "unknown channel", 404)
            loop.pass_once()
        homes = [line for line in self.ledger() if line.get("home")]
        self.assertEqual([line["outcome"] for line in homes], ["failed"], "the same failure is one line")
        self.assertEqual(sum(1 for call in self.posts() if call["options"]["marker"] == homes[0]["marker"]), 3)
        self.assertEqual(len(run_delivery.messaging_needs(SimpleNamespace(state=self.state))), 1)
        self.assertFalse(any("item" in line or line.get("journal") == closed for line in self.ledger()),
                         "the item and the close wait for the home post")
        # The channel is fixed: the next pass posts the home post, then the item and the close under it.
        loop.pass_once()
        home = self.home_ref()
        landed = [call["options"].get("reply-to") for call in self.posts()[-2:]]
        self.assertEqual(landed, [home, home])
        self.assertEqual({call["options"]["message"] for call in self.amends()}, {home})


class SecretTests(Channel):
    """Configured secrets, from where the production loop reads them, kept out of every post and amend."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / ".agents").mkdir()
        (self.root / ".agents/delivery-views.json").write_text(json.dumps({"scrubEnv": ["VIEWS_SCRUBBED"]}))
        own = {"messaging": block(tokenEnv="CHANNEL_TOKEN"), "tracker": {"tokenEnv": "TRACKER_TOKEN"}}
        environ = {"CHANNEL_TOKEN": "channel-token-value", "TRACKER_TOKEN": "tracker-token-value",
                   "VIEWS_SCRUBBED": "scrubbed-value", "UNRELATED": "unrelated-value"}
        self.secrets = messaging.secret_values(self.root, own, self.conf(tokenEnv="CHANNEL_TOKEN"), environ)

    def needs_you(self) -> list[dict]:
        """needs_you itself on the record, nothing outside it answering, as test_waits runs it."""
        here = SimpleNamespace(release=waits.PRODUCT_ROOT, state=self.state, flow_log=self.root / "flow",
                               delivery="V-1", forge={})
        with mock.patch.multiple(run_delivery, tracker_conf=lambda c: {}, base_head=lambda c: None,
                                 full_health_running=lambda c: None, read_log=lambda *a, **k: [],
                                 lead_listener=lambda *a, **k: {"pid": 1},
                                 only_full_health_breaks=lambda journal: False), \
                mock.patch.object(run_delivery.tracker_publisher, "needs_you", lambda *a, **k: []):
            return run_delivery.needs_you(here, run_delivery.shown_record(waits.PRODUCT_ROOT, self.state))

    def test_each_configured_secret_is_refused_failed_and_listed_in_needs_you(self) -> None:
        self.assertEqual(sorted(self.secrets), ["channel-token-value", "scrubbed-value", "tracker-token-value"])
        loop = self.loop()
        loop.pass_once()
        asked = [self.ask(f"Rotate {secret}?") for secret in self.secrets]
        loop.pass_once()
        self.assertEqual(len(self.posts()), 1, "only the home post is sent")
        self.assertEqual([next(line for line in self.ledger() if line.get("journal") == number)["outcome"]
                          for number in asked], ["failed"] * 3)
        listed = [item for item in self.needs_you() if item["kind"] == "messagingLedger"]
        self.assertEqual(sorted(item["said"]["why"] for item in listed),
                         sorted(f"journal entry {number}: it holds a configured secret's value." for number in asked))

    def test_an_amend_holding_a_secret_is_failed_and_never_sent(self) -> None:
        question = self.ask()
        loop = self.loop()
        loop.pass_once()
        answer = self.answer(question)
        with mock.patch.object(messaging, "said", lambda entry, registry: f"words with {self.secrets[0]}"):
            loop.pass_once()
        line = next(line for line in self.ledger() if line.get("journal") == answer and line["action"] == "amend")
        self.assertEqual(line["outcome"], "failed")
        self.assertEqual(self.amends(), [])
        self.assertFalse(any(self.secrets[0] in call["body"] for call in self.posts()))

    def test_a_secret_lying_across_the_post_limit_is_still_refused(self) -> None:
        self.channel.configure(post_limit=200)
        loop = self.loop()
        loop.pass_once()
        secret = self.secrets[0]
        # The cut keeps the body's first 200 characters less the pointer's: the secret starts just before that.
        kept = 200 - len("\n\n[Cut to 200 characters; the rest is in the V-1 delivery record.]")
        text = "x" * (kept - 4) + secret + "y" * 100
        self.items = [{"kind": "laneAsks", "who": "operator", "source": "s", "saidAll": {"headline": text}}]
        loop.pass_once()
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse(any(secret[:8] in call["body"] for call in self.posts()))
        self.assertEqual(self.ledger()[-1]["outcome"], "failed")


class HostedLinkTests(unittest.TestCase):
    def test_the_production_link_is_the_hosted_views_url(self) -> None:
        seen = []
        with mock.patch.object(run_delivery, "Config", lambda root, delivery: seen.append((root, delivery)) or "c"), \
                mock.patch.object(run_delivery, "hosted_info", lambda c: {"state": "published", "url": "https://h.test/V-1"}):
            self.assertEqual(messaging.hosted_link(Path("/repo"), "V-1")(), "https://h.test/V-1")
        self.assertEqual(seen, [(Path("/repo"), "V-1")])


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

    def test_a_failing_describe_is_a_wrong_row(self) -> None:
        self.channel.fail("describe", "unreachable", None)
        status, detail = self.doctor(self.config(block(adapter=self.channel.argv())))
        self.assertEqual(status, "wrong")
        self.assertIn("messaging.adapter's describe failed", detail)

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
