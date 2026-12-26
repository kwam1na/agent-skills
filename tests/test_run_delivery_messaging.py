"""The messaging loop. Its outbound half: the `messaging` block and its refusals in doctor, lead-setup and lead-init, the
supervisor child, the home post, each fact posted once where it belongs, the operator's items posted and amended,
uncertain posts settled by markers, what a post may hold, and the `listener` item under Not listening.

Every loop row runs in this process against the file-backed fake `messaging-adapter/1` command, called through the
loop's own adapter wrapper, on a real record the state tool writes; the loop's clock is the test's. No test reaches a
provider.

Its inbound half: replies fetched under the loop's own posts, the roster, what a message keeps, its binding to a
question and an option, the three automatic replies, and `lead-answer --message` with `sessionOnly`.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import test_run_delivery_questions as questions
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
        self.root = channel.state.parent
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

    def ask(self, text: str = "Ship the candidate?", reason: str = "release-approval", **data) -> int:
        return self.journal("question.asked", text=text, recommendation="Ship it.", reason=reason, holding=True, **data)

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
        item_lines = [line for line in self.ledger() if "item" in line]
        self.assertEqual(amended["options"]["message"], item_lines[-2]["messageRef"])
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

    def test_a_lease_whose_starting_process_is_gone_is_no_lease_as_run_delivery_reads_it(self) -> None:
        # A detached wait, its starter gone or its starter's pid reused, stops no not-listening reply; the loop and
        # run_delivery's lead_listener read the same lease the same way.
        at = self.loop(quietSeconds=60).started + 1000
        done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        started = messaging.process_started(os.getppid())
        self.assertIsNotNone(started)
        for name, parent, live in (("a live starter", {"pid": os.getppid(), "started": started}, True),
                                   ("an older lease, with none", None, True),
                                   ("a live starter whose start time wasn't read", {"pid": os.getppid(), "started": None}, True),
                                   ("its pid ended", {"pid": int(done.stdout), "started": started}, False),
                                   ("its pid started at another time", {"pid": os.getppid(), "started": "Thu Jan  1 00:00:00 1970"}, False),
                                   ("re-parented to pid 1", {"pid": 1, "started": None}, False),
                                   ("started by pid 1", {"pid": 1, "started": messaging.process_started(1), "starter": True},
                                    True),
                                   ("started by a pid 1 that started at another time",
                                    {"pid": 1, "started": "Thu Jan  1 00:00:00 1970", "starter": True}, False),
                                   ("started by pid 1, its start time not read", {"pid": 1, "started": None, "starter": True},
                                    True),
                                   ("a pid 1 whose starter mark isn't true",
                                    {"pid": 1, "started": messaging.process_started(1), "starter": "yes"}, False)):
            with self.subTest(name):
                lease = {"pid": os.getpid(), "updatedAt": stamp(at), **({"parent": parent} if parent else {})}
                (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps(lease))
                self.assertIs(messaging.lease_live(self.state, at), live)
                self.assertIs(waits.run_delivery.lead_listener(self.state, at) is not None, live)

    def test_every_kind_of_lease_reads_the_same_here_and_for_the_supervisor(self) -> None:
        """The two readings can't share a module, so one table holds them together."""
        at = self.loop(quietSeconds=60).started + 1000
        ended = subprocess.Popen([sys.executable, "-c", "pass"])
        ended.wait()
        for name, fields, live in (("a one-shot wait", {"follow": False, "host": "claude-code"}, True),
                                   ("a one-shot wait on another host", {"follow": False, "host": None}, True),
                                   ("a one-shot wait with no host", {"follow": False}, True),
                                   ("Claude Code's follow", {"follow": True, "host": "claude-code"}, False),
                                   ("another host's follow", {"follow": True, "host": None}, True),
                                   ("a follow with no host", {"follow": True}, False),
                                   ("a wait with neither field", {}, True),
                                   ("a process that ended", {"follow": False, "host": None, "pid": ended.pid}, False),
                                   ("an old lease", {"follow": False, "host": None, "updatedAt": stamp(at - 180)}, False),
                                   ("one not yet old", {"follow": False, "host": None, "updatedAt": stamp(at - 179)}, True)):
            with self.subTest(name):
                (self.state / messaging.LEAD_WAIT_LEASE).write_text(json.dumps(
                    {"pid": os.getpid(), "updatedAt": stamp(at), **fields}))
                self.assertIs(messaging.lease_live(self.state, at), live)
                self.assertIs(waits.run_delivery.lead_listener(self.state, at) is not None, live)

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

    def test_a_home_failure_with_another_reason_writes_a_line_of_its_own(self) -> None:
        self.ask()
        loop = self.loop()
        for status, error in ((404, "unknown channel"), (404, "unknown channel"), (400, "bad request")):
            self.channel.fail("post", error, status)
            loop.pass_once()
        self.assertEqual([line["reason"] for line in self.ledger() if line.get("home")],
                         ["post: unknown channel", "post: bad request"])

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


class Inbound(Channel):
    """A loop that has posted its home post and two questions, the second offering options, and members' replies the
    fake channel holds for its fetch."""

    def setUp(self) -> None:
        super().setUp()
        self.first = self.ask("First?")
        self.second = self.ask("Second?", options=OPTIONS, reason="scope-change")

    def started(self, **given) -> messaging.Loop:
        loop = self.loop(**given)
        loop.pass_once()
        return loop

    def received_all(self) -> list[dict]:
        return [entry for entry in state_tool.read_journal(self.state) if entry["kind"] == "message.received"]

    def autos(self) -> list[dict]:
        return [entry for entry in state_tool.read_journal(self.state)
                if entry["kind"] == "message.sent" and entry["data"].get("auto")]

    def drop_lines(self, test) -> None:
        path = self.state / messaging.LEDGER
        kept = [line for line in path.read_text().splitlines() if not test(json.loads(line))]
        path.write_text("".join(f"{line}\n" for line in kept))


class InboundBindingTests(Inbound):
    def test_a_reply_carries_the_question_whose_post_it_answers_and_only_that(self) -> None:
        loop = self.started()
        self.channel.reply(self.ref_of(self.first), "u-ama", "ship")
        self.channel.reply(self.home_ref(), "u-ama", "ship")
        loop.pass_once()
        first, home = self.received_all()
        self.assertEqual((first["data"]["question"], "choice" in first["data"]), (self.first, False))
        self.assertNotIn("question", home["data"], "a reply to the home post answers no question")
        self.assertNotIn("choice", home["data"])
        self.assertEqual((first["data"]["sender"], first["data"]["senderRef"]), ("Ama", "u-ama"))

    def test_a_reply_to_an_operator_items_post_names_no_question_even_as_an_option_id(self) -> None:
        self.items = [{"kind": "drafts", "who": "operator", "source": "acceptance",
                       "saidAll": {"headline": "APP-1 waits to be marked ready"}}]
        loop = self.started()
        item_post = next(line["messageRef"] for line in self.ledger() if "item" in line)
        self.channel.reply(item_post, "u-ama", "hold")
        loop.pass_once()
        [entry] = self.received_all()
        self.assertEqual(entry["data"]["replyTo"], self.home_ref())
        self.assertFalse({"question", "choice"} & set(entry["data"]))

    def test_an_exact_option_id_in_any_case_and_spacing_is_the_choice_and_a_near_one_is_none(self) -> None:
        loop = self.started()
        asked = self.ref_of(self.second)
        for text in ("  SHIP ", "ship it", "shipp"):
            self.channel.reply(asked, "u-ama", text)
        loop.pass_once()
        self.assertEqual([entry["data"].get("choice") for entry in self.received_all()], ["ship", None, None])
        self.assertEqual({entry["data"]["question"] for entry in self.received_all()}, {self.second})

    def test_end_to_end_replies_land_under_the_post_the_message_replied_to(self) -> None:
        self.secrets = ["s3cret-token-value"]
        loop = self.started()
        home, asked = self.home_ref(), self.ref_of(self.first)
        self.channel.reply(home, "u-ama", "How far along?")
        self.channel.reply(asked, "u-ama", "Why?")
        self.channel.reply(home, "u-ama", "my key is s3cret-token-value")
        loop.pass_once()
        under_home, under_question, secret = self.received_all()
        here = SimpleNamespace(release=waits.PRODUCT_ROOT, state=self.state)
        with mock.patch.object(run_delivery, "cfg", lambda: here), mock.patch.object(run_delivery, "CFG", None), \
                mock.patch.dict(sys.modules, {"delivery_state": state_tool}), \
                mock.patch.object(run_delivery, "print", lambda *a, **k: None, create=True):
            for entry in (under_home, under_question):
                run_delivery.lead_reply(SimpleNamespace(to=str(entry["id"]), text="On it."))
        loop.pass_once()
        landed = {line["journal"]: line.get("replyTo") for line in self.ledger() if line.get("action") == "post"}
        replies = [entry for entry in state_tool.read_journal(self.state) if entry["kind"] == "message.sent"]
        by_target = {entry["data"]["inReplyTo"]: landed[entry["id"]] for entry in replies}
        self.assertEqual(by_target, {under_home["id"]: home, under_question["id"]: asked, secret["id"]: home})
        sent = json.dumps([call["options"] for call in self.posts()])
        for entry in (under_home, under_question, secret):
            self.assertNotIn(f'"{entry["data"]["messageRef"]}"', sent, "never the sender's own message")


class InboundFetchTests(Inbound):
    def test_a_failing_fetch_stops_the_pass_to_retry_journals_nothing_and_the_next_pass_hears_the_reply(self) -> None:
        loop = self.started()
        self.channel.reply(self.home_ref(), "u-ama", "held")
        lines = len(self.ledger())
        self.channel.fail("fetch", "rate limited", 429)
        self.assertEqual(loop.pass_once(), "stopped, to retry: fetch: rate limited")
        self.assertEqual((self.received_all(), len(self.ledger())), ([], lines))
        loop.pass_once()
        self.assertEqual([entry["data"]["text"] for entry in self.received_all()], ["held"])

    def test_an_adapter_that_cannot_fetch_is_never_asked_to_and_its_passes_carry_on(self) -> None:
        self.channel.configure(fetch=False)
        loop = self.loop(roster=[])
        for _ in range(2):
            self.assertFalse(loop.pass_once().startswith("stopped"))
        self.assertEqual(self.channel.calls("fetch"), [])
        self.assertTrue(self.home_ref())


class InboundKeptTests(Inbound):
    def test_a_sender_outside_the_roster_is_dropped_counted_and_wakes_nothing(self) -> None:
        loop = self.started()
        self.channel.reply(self.home_ref(), "u-stranger", "hello")
        loop.pass_once()
        loop.pass_once()
        self.assertEqual(self.received_all(), [])
        self.assertEqual([(line["outcome"], line["senderRef"]) for line in self.ledger() if "inbound" in line],
                         [("dropped", "u-stranger")])

    def test_a_reply_fetched_twice_or_journalled_without_its_line_is_journalled_once(self) -> None:
        loop = self.started()
        self.channel.reply(self.home_ref(), "u-ama", "once")
        loop.pass_once()
        loop.pass_once()
        afters = [call["options"].get("after") for call in self.channel.calls("fetch")]
        cursors = [line["cursor"] for line in self.ledger() if line["outcome"] == "cursor"]
        self.assertEqual(afters, [None, *cursors][:len(afters)], "each fetch starts at the cursor the last one gave")
        self.drop_lines(lambda line: line["outcome"] == "cursor")
        loop.pass_once()
        self.assertEqual(len(self.received_all()), 1, "fetched again from the start: skipped by its ledger line")
        self.assertEqual(len([line for line in self.ledger() if line["outcome"] == "received"]), 1)
        self.drop_lines(lambda line: line["outcome"] in ("cursor", "received"))
        loop.pass_once()
        self.assertEqual(len(self.received_all()), 1, "journalled before: its line is written, not the message")
        [line] = [line for line in self.ledger() if line["outcome"] == "received"]
        self.assertEqual(line["journal"], self.received_all()[0]["id"])

    def test_text_is_kept_to_keep_characters_and_marked_when_cut(self) -> None:
        loop = self.started(keepCharacters=10)
        self.channel.reply(self.home_ref(), "u-ama", "x" * 10)
        self.channel.reply(self.home_ref(), "u-ama", "y" * 11)
        loop.pass_once()
        self.assertEqual([(entry["data"]["text"], entry["data"]["truncated"]) for entry in self.received_all()],
                         [("x" * 10, False), ("y" * 10, True)])

    def test_a_secret_anywhere_in_the_full_text_is_withheld_and_answered_once(self) -> None:
        self.secrets = ["s3cret-token-value"]
        loop = self.started(keepCharacters=10)
        self.channel.reply(self.home_ref(), "u-ama", "s3cret-token-value")
        self.channel.reply(self.home_ref(), "u-ama", "123456s3cret-token-value")
        loop.pass_once()
        loop.pass_once()
        for entry in self.received_all():
            self.assertEqual(entry["data"]["withheld"], "secret")
            self.assertNotIn("text", entry["data"])
        self.assertEqual(sorted((entry["data"]["auto"], entry["data"]["inReplyTo"]) for entry in self.autos()),
                         sorted(("secret", entry["id"]) for entry in self.received_all()))

    def test_a_secret_reply_to_a_session_only_question_while_not_listening_gets_only_the_secret_reply(self) -> None:
        self.secrets = ["s3cret-token-value"]
        loop = self.started(sessionOnly=["release-approval"], quietSeconds=60)
        self.now[0] = loop.started + 120
        self.channel.reply(self.ref_of(self.first), "u-ama", "s3cret-token-value")
        loop.pass_once()
        loop.pass_once()
        self.assertEqual([entry["data"]["auto"] for entry in self.autos()], ["secret"])

    def test_a_loop_stopped_before_a_secrets_line_and_reply_writes_the_line_and_replies_once(self) -> None:
        self.secrets = ["s3cret-token-value"]
        loop = self.started()
        home = self.home_ref()
        ref = self.channel.reply(home, "u-ama", "s3cret-token-value")
        # The stopped pass journalled the message, and wrote neither its ledger line nor its reply.
        state_tool.append_journal(self.state, kind="message.received", data={
            "sender": "Ama", "senderRef": "u-ama", "messageRef": ref, "replyTo": home, "withheld": "secret",
            "truncated": False})
        restarted = self.loop()
        restarted.pass_once()
        self.assertEqual([entry["data"]["auto"] for entry in self.autos()], ["secret"])
        self.assertEqual(len(self.received_all()), 1)
        restarted.pass_once()
        self.assertEqual(self.posts()[-1]["options"]["reply-to"], home)
        restarted.pass_once()
        self.assertEqual(len(self.autos()), 1)


class SessionOnlyTests(Inbound):
    def test_a_reply_to_a_session_only_question_gets_one_reply_naming_the_session_and_another_none(self) -> None:
        loop = self.started(sessionOnly=["release-approval"])
        self.channel.reply(self.ref_of(self.first), "u-ama", "ship")
        self.channel.reply(self.ref_of(self.second), "u-ama", "ship")
        loop.pass_once()
        loop.pass_once()
        [auto] = self.autos()
        self.assertEqual((auto["data"]["auto"], auto["data"]["inReplyTo"]),
                         ("session-only", self.received_all()[0]["id"]))
        self.assertIn("the lead's session", auto["data"]["text"])

    def test_a_loop_stopped_before_its_session_only_reply_journals_exactly_that_one(self) -> None:
        loop = self.started(sessionOnly=["release-approval"])
        ref = self.channel.reply(self.ref_of(self.first), "u-ama", "ship")
        self.received(self.ref_of(self.first), ref, question=self.first)
        restarted = self.loop(sessionOnly=["release-approval"])
        restarted.pass_once()
        restarted.pass_once()
        self.assertEqual([entry["data"]["auto"] for entry in self.autos()], ["session-only"])


class NotListeningTests(Inbound):
    """The loop's clock is the test's; quietSeconds is 60."""

    def at(self, loop: messaging.Loop, seconds: float) -> None:
        self.now[0] = loop.started + seconds
        loop.pass_once()

    def quiet_autos(self) -> list[dict]:
        return [entry for entry in self.autos() if entry["data"]["auto"] == "not-listening"]

    def test_one_reply_a_stretch_naming_its_oldest_message_and_another_for_the_next_stretch(self) -> None:
        loop = self.started(quietSeconds=60)
        home = self.home_ref()
        self.channel.reply(home, "u-ama", "one")
        self.channel.reply(home, "u-ama", "two")
        self.at(loop, 100)
        self.channel.reply(home, "u-ama", "three")
        self.at(loop, 110)
        oldest = self.received_all()[0]["id"]
        [auto] = self.quiet_autos()
        self.assertEqual(auto["data"]["inReplyTo"], oldest)
        self.assertIn("lead-wait", auto["data"]["text"])
        self.assertIn("the V-1 delivery", auto["data"]["text"])
        self.assertNotIn(str(self.root), auto["data"]["text"])
        self.assertNotRegex(auto["data"]["text"], r"(^|\s)/")
        # The lead listens, then goes quiet again: a new message gets a reply of its own.
        self.lease(loop.started + 200)
        self.at(loop, 200)
        self.no_lease()
        self.channel.reply(home, "u-ama", "four")
        self.at(loop, 270)
        self.assertEqual([entry["data"]["inReplyTo"] for entry in self.quiet_autos()],
                         [oldest, self.received_all()[-1]["id"]])

    def test_a_quiet_stretch_with_no_new_message_journals_no_reply(self) -> None:
        loop = self.started(quietSeconds=60)
        self.channel.reply(self.home_ref(), "u-ama", "one")
        self.at(loop, 100)
        self.lease(loop.started + 200)
        self.at(loop, 200)
        self.no_lease()
        for seconds in (270, 300, 400):
            self.at(loop, seconds)
        self.assertEqual(len(self.quiet_autos()), 1)

    def test_a_message_heard_while_listening_or_soon_after_never_gets_one(self) -> None:
        loop = self.started(quietSeconds=60)
        self.lease(loop.started + 100)
        self.channel.reply(self.home_ref(), "u-ama", "while listening")
        self.at(loop, 100)
        self.no_lease()
        self.channel.reply(self.home_ref(), "u-ama", "soon after")
        self.at(loop, 130)
        for seconds in (200, 300):
            self.at(loop, seconds)
        self.assertEqual(len(self.received_all()), 2)
        self.assertEqual(self.quiet_autos(), [], "decided only on the pass that fetches it")

    def test_on_a_long_started_loop_the_quiet_stretch_counts_from_the_last_lease(self) -> None:
        for ago, replies in ((30, 0), (61, 1)):
            with self.subTest(ago=ago):
                self.setUp()
                loop = self.started(quietSeconds=60)
                self.lease(loop.started + 500)
                self.at(loop, 500)
                self.no_lease()
                self.channel.reply(self.home_ref(), "u-ama", "hello")
                self.at(loop, 500 + ago)
                self.assertEqual(len(self.quiet_autos()), replies)

    def test_a_first_start_or_a_restart_waits_a_full_quiet_stretch_from_its_start(self) -> None:
        loop = self.started(quietSeconds=60)
        self.channel.reply(self.home_ref(), "u-ama", "early")
        self.at(loop, 30)
        self.assertEqual(self.quiet_autos(), [])
        self.channel.reply(self.home_ref(), "u-ama", "late")
        self.at(loop, 60)
        self.assertEqual(len(self.quiet_autos()), 1)
        self.now[0] = loop.started + 10_000
        restarted = self.loop(quietSeconds=60)
        self.channel.reply(self.home_ref(), "u-ama", "after restart")
        self.at(restarted, 30)
        self.assertEqual(len(self.quiet_autos()), 1)
        self.channel.reply(self.home_ref(), "u-ama", "later still")
        self.at(restarted, 60)
        self.assertEqual(len(self.quiet_autos()), 2)


class AnsweringByMessageTests(questions.QuestionRecord):
    """`lead-answer <question> --message N`, run in this process on a real record."""

    def by_message(self, question: int, message: int, **given) -> SimpleNamespace:
        return SimpleNamespace(**{"id": str(question), "text": None, "choice": None, "by": None, "session": False,
                                  "message": message, **given})

    def setUp(self) -> None:
        super().setUp()
        self.configured([])

    def configured(self, only: list[str]) -> None:
        here = SimpleNamespace(release=waits.PRODUCT_ROOT, state=self.state,
                               flow_raw={"messaging": block(sessionOnly=only)} if only else {})
        patcher = mock.patch.object(run_delivery, "cfg", lambda: here)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_each_reason_is_answered_by_its_message_and_its_needs_you_items_clear(self) -> None:
        for reason in questions.REASONS:
            with self.subTest(reason=reason):
                number = self.ask(reason=reason, option=questions.OPTIONS)
                self.assertEqual(len([item for item in self.needs() if item["kind"] == "question"]), 1)
                message = self.message(question=number, choice="ship", text="ship")
                self.run_command(run_delivery.lead_answer, self.by_message(number, message))
                entry = self.journal()[-1]
                self.assertEqual(entry["data"], {"question": number, "answer": "ship", "by": "ama", "via": "message",
                                                 "message": message, "choice": "ship"})
                self.assertEqual(self.needs(), [], "the question's and the message's items clear")

    def test_a_session_only_reason_is_refused_by_message_and_another_accepted(self) -> None:
        self.configured(["release-approval"])
        held = self.ask(reason="release-approval")
        free = self.ask(reason="scope-change")
        self.refused(run_delivery.lead_answer, self.by_message(held, self.message(question=held)),
                     "is answered in the lead's session (messaging.sessionOnly)")
        self.run_command(run_delivery.lead_answer, self.by_message(free, self.message(question=free)))
        self.assertEqual(self.journal()[-1]["data"]["via"], "message")

    def test_a_message_replying_to_another_question_or_none_or_withheld_is_refused(self) -> None:
        one, two = self.ask(), self.ask(text="Hold it?")
        self.refused(run_delivery.lead_answer, self.by_message(one, self.message(question=two)),
                     f"replies to question {two}, not question {one}")
        self.refused(run_delivery.lead_answer, self.by_message(one, self.message()),
                     f"replies to no question, not question {one}")
        withheld = state_tool.append_journal(self.state, kind="message.received", data={
            "sender": "ama", "senderRef": "u-1", "messageRef": "m-w", "replyTo": "p-1", "withheld": "secret",
            "truncated": False, "question": one})["id"]
        self.refused(run_delivery.lead_answer, self.by_message(one, withheld), "--text is required")
        self.run_command(run_delivery.lead_answer, self.by_message(one, withheld, text="Ship it."))
        self.assertEqual(self.journal()[-1]["data"]["answer"], "Ship it.")

    def test_the_command_line_takes_session_or_message_and_not_both_nor_neither(self) -> None:
        reached = []
        quiet = {name: (lambda *a, **k: None) for name in ("receive_hosted_credentials", "quarantine_hosted_checkout",
                                                           "adopt_node", "supervisor_line", "hosted_line")}
        with mock.patch.multiple(run_delivery, hubs_registered=lambda: False, **quiet,
                                 lead_answer=lambda args: reached.append(vars(args))), \
                mock.patch.object(run_delivery.signal, "signal", lambda *a: None):
            run_delivery.main(["lead-answer", "7", "--message", "9"])
            for wrong in (["--message", "9", "--session"], ["--text", "Ship it.", "--by", "ama"]):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    run_delivery.main(["lead-answer", "7", *wrong])
        self.assertEqual([{key: given[key] for key in ("id", "message", "session", "text", "by", "choice")}
                          for given in reached],
                         [{"id": "7", "message": 9, "session": False, "text": None, "by": None, "choice": None}])


class PrivateRosterAnswers(Channel):
    def setUp(self):
        super().setUp()
        import decisions
        self.decisions = decisions
        self.lead = questions.private_lead(self, self.state, delivery="V-1", route=self.conf())
        self.authority["root"] = str(self.root.resolve())
        self.enterContext(mock.patch.object(decisions, "source", side_effect=lambda key: self.authority.copy()))
        self.enterContext(mock.patch.object(decisions, "registered_lead", return_value=self.lead))
        here = SimpleNamespace(release=waits.PRODUCT_ROOT, state=self.state, flow_raw={"messaging": block()})
        self.enterContext(mock.patch.object(run_delivery, "cfg", return_value=here))
        self.loop().pass_once()

    def reply(self, number, text, **options):
        loop = self.loop(**options)
        loop.pass_once()
        self.channel.reply(self.ref_of(number), "u-ama", text)
        loop.pass_once()
        return [entry["id"] for entry in state_tool.read_journal(self.state)
                if entry["kind"] == "message.received"][-1]

    def record(self, number, message, **fields):
        args = AnsweringByMessageTests().by_message(number, message, **fields)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            try:
                run_delivery.lead_answer(args)
            except run_delivery.Stop:
                self.assertEqual(output.getvalue(), "", "a refused reply must not print a partial receipt")
                raise
        return output.getvalue()

    def another_destination(self):
        other = fake.FakeChannel(self.root / "elsewhere.json")
        adapter = InProcessAdapter(other)
        for index in (1, 2):
            self.assertEqual(adapter.post(other.conversation, f"elsewhere-{index}", "Unrelated thread", None),
                             f"m{index}")
        other.reply("m2", "u-ama", "unrelated reply")
        route = self.conf(adapter=other.argv())
        return other, messaging.Loop(self.state, "V-1", route, adapter)

    def failed_first_home(self):
        # Start with no posts or inbound cursor. The home alone fails, leaving a real question on the channel.
        messaging.write_ledger(self.state, [])
        self.channel = fake.FakeChannel(self.root / "first-pass.json")
        first = self.lead.ask(questions.private_question())
        self.channel.fail("post", "provider-only details", 400)
        self.loop().pass_once()
        self.assertEqual(self.ref_of(first), "m1")
        self.assertEqual([l["outcome"] for l in self.ledger() if l.get("home")], ["failed"])
        self.assertNotIn("provider-only details", json.dumps(self.ledger()))
        self.channel.reply("m1", "u-ama", "wait")
        return first, self.lead.ask(questions.private_question())

    def blocked_home_retry(self, lines):
        messaging.write_ledger(self.state, lines)
        before = self.posts(), self.amends(), state_tool.read_journal(self.state)
        self.assertIn("stopped", self.loop().pass_once())
        self.assertEqual((self.posts(), self.amends(), state_tool.read_journal(self.state)), before)
        self.assertEqual(self.channel.calls("fetch"), [])

    def test_a_failed_home_can_recover_after_a_private_answer_notice_only_with_consistent_receipts(self):
        first, second = self.failed_first_home()
        receipt = self.lead.answer(first, self.lead.read(first)["revision"], "session", "wait")
        self.channel.fail("post", "temporary refusal", 400)
        self.loop().pass_once()
        root, sibling = self.ref_of(first), self.ref_of(second)
        self.channel.reply(sibling, "u-ama", "replan")
        lines = self.ledger()
        home = next(l for l in lines if l.get("home"))
        notice = next(l for l in lines if l.get("journal") == receipt["entry"] and l["action"] == "post")
        self.assertEqual(notice["replyTo"], root)
        self.assertEqual(self.channel.message(notice["messageRef"])["parent"], root)
        # The answered private question cannot serve as a public root under a different roster.
        changed = self.loop(roster=[*self.conf()["roster"], {"sender": "other", "label": "Other"}])
        before = self.posts(), self.amends(), state_tool.read_journal(self.state)
        prior = len(self.channel.calls("markers"))
        with mock.patch.dict(self.authority, route=changed.conf):
            self.assertIn("stopped", changed.pass_once())
        self.assertFalse(any(c["options"].get("reply-to") == root for c in self.channel.calls("markers")[prior:]))
        self.assertEqual(self.channel.calls("fetch"), [])
        self.assertEqual((self.posts(), self.amends(), state_tool.read_journal(self.state)), before)
        self.assertEqual(self.ledger(), lines)
        for target, change in ((home, dict(outcome="skip")), (home, dict(messageRef=root)),
                               (notice, dict(replyTo="unrelated")), (notice, dict(replyTo=sibling)),
                               (notice, dict(marker=home["marker"])), (notice, dict(messageRef="unrelated"))):
            with self.subTest(change=change):
                self.blocked_home_retry([dict(l, **change) if l is target else l for l in lines])
        messaging.write_ledger(self.state, lines)
        for _ in range(2):
            self.assertNotIn("stopped", self.loop().pass_once())
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [first, second])
        self.record(second, heard[-1]["id"])
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual(self.lead.read(first)["receipt"], receipt)
        self.assertEqual(self.lead.read(second)["receipt"]["choice"], "replan")
        self.assertEqual([e["data"]["question"] for e in state_tool.read_journal(self.state)
                          if e["kind"] == "question.answered"], [first, second])
        self.assertEqual([l["outcome"] for l in self.ledger() if l.get("home")], ["failed", "post"])
        self.assertEqual([p["options"]["reply-to"] for p in self.posts() if "reply-to" in p["options"]], [root, sibling])
        self.assertEqual([a["options"]["message"] for a in self.amends()], [root, sibling])

    def public_before_private(self, *, opted_in):
        messaging.write_ledger(self.state, [])
        self.channel = fake.FakeChannel(self.root / "migration.json")
        public = self.ask()
        with contextlib.redirect_stdout(io.StringIO()):
            run_delivery.lead_answer(questions.answered(public))
        answer = state_tool.read_journal(self.state)[-1]["id"]
        if opted_in:
            first = self.lead.ask(questions.private_question())
        self.channel.fail("post", "temporary refusal", 400)
        self.loop().pass_once()
        self.assertEqual((self.ref_of(public), self.ref_of(answer)), ("m1", "m2"))
        self.assertEqual(self.channel.message("m2")["parent"], "m1")
        if not opted_in:
            first = self.lead.ask(questions.private_question())
        return public, answer, first

    def finish_migration(self, first):
        self.channel.reply(self.ref_of(first), "u-ama", "wait")
        second = self.lead.ask(questions.private_question())
        for _ in range(3):
            self.assertNotIn("stopped", self.loop().pass_once())
        self.assertEqual(self.lead.read(second)["notice"]["status"], "sent")
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [first])
        for _ in range(2):
            self.record(first, heard[0]["id"])
            self.loop().pass_once()
        self.assertEqual(self.lead.read(first)["receipt"]["choice"], "wait")
        self.assertEqual([l["outcome"] for l in self.ledger() if l.get("home")], ["failed", "post"])
        refs = ["m1", self.ref_of(first)]
        self.assertEqual([p["options"]["reply-to"] for p in self.posts() if "reply-to" in p["options"]], refs)
        self.assertEqual([a["options"]["message"] for a in self.amends()], refs)
        self.assertEqual(len(self.posts()), 7)  # refused home, one home, three questions and two replies

    def test_a_home_failure_after_private_opt_in_recovers_with_an_earlier_resolved_public_question(self):
        public, _, first = self.public_before_private(opted_in=True)
        self.assertEqual(self.ref_of(first), "m3")
        self.finish_migration(first)
        # A recovered home does not authorize reuse of a subsequently replaced public thread.
        original = self.channel.snapshot()
        changed = self.channel.snapshot()
        changed["messages"][0]["marker"] = "other"
        self.channel.state.write_text(json.dumps(changed), encoding="utf-8")
        self.journal("message.sent", text="Follow up", inReplyTo=public)
        self.loop().pass_once()
        self.assertEqual(len(self.posts()), 7)
        roots = self.channel.calls("fetch")[-1]["options"]["roots"].split(",")
        self.assertNotIn("m1", roots)
        self.assertIn("m3", roots)
        restored = self.channel.snapshot()
        restored["messages"][0]["marker"] = original["messages"][0]["marker"]
        self.channel.state.write_text(json.dumps(restored), encoding="utf-8")
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual([p["options"]["reply-to"] for p in self.posts()[7:]], ["m1"])

    def test_a_verified_private_sibling_cannot_hide_missing_or_foreign_public_post_evidence(self):
        public, answer, first = self.public_before_private(opted_in=True)
        lines = self.ledger()
        home = next(l for l in lines if l.get("home"))
        root = next(l for l in lines if l.get("journal") == public)
        notice = next(l for l in lines if l.get("journal") == answer and l["action"] == "post")
        for target, field in ((home, "messageRef"), (root, "marker"), (root, "messageRef"),
                              (notice, "marker"), (notice, "messageRef"), (notice, "replyTo"), (notice, "journal")):
            with self.subTest(target=target.get("journal"), field=field):
                self.blocked_home_retry([{k: v for k, v in l.items() if k != field} if l is target else l for l in lines])
        self.blocked_home_retry([l for l in lines if l is not root])
        self.blocked_home_retry([dict(l, journal=999) if l is notice else l for l in lines])
        self.blocked_home_retry([dict(l, replyTo=self.ref_of(first)) if l is notice else l for l in lines])
        # Keep the provider's opaque ids. Change only its marker, then try changing the local marker to match it.
        foreign = messaging.marker("V-1", home["init"], "other-seat.7")
        original = self.channel.snapshot()
        for index, target in enumerate((root, notice)):
            changed = self.channel.snapshot()
            changed["messages"][index]["marker"] = foreign
            self.channel.state.write_text(json.dumps(changed), encoding="utf-8")
            self.blocked_home_retry(lines)
            self.blocked_home_retry([dict(l, marker=foreign) if l is target else l for l in lines])
            self.channel.state.write_text(json.dumps(original), encoding="utf-8")
        messaging.write_ledger(self.state, lines)
        self.finish_migration(first)

    def test_a_verified_public_question_alone_can_recover_a_home_that_failed_before_private_opt_in(self):
        public, answer, first = self.public_before_private(opted_in=False)
        lines = self.ledger()
        root = next(l for l in lines if l.get("journal") == public)
        notice = next(l for l in lines if l.get("journal") == answer and l["action"] == "post")
        for target, change in ((root, dict(marker=notice["marker"])), (root, dict(messageRef="other")),
                               (root, dict(action="amend")), (root, dict(replyTo="other")),
                               (root, dict(journal=999)), (notice, dict(replyTo="other")),
                               (notice, dict(marker=root["marker"])), (notice, dict(messageRef="other"))):
            with self.subTest(change=change):
                self.blocked_home_retry([dict(l, **change) if l is target else l for l in lines])
        self.blocked_home_retry([l for l in lines if l is not root])
        self.blocked_home_retry([*lines, root])
        messaging.write_ledger(self.state, lines)
        self.assertNotIn("stopped", self.loop().pass_once())
        self.assertEqual((self.home_ref(), self.ref_of(first)), ("m3", "m4"))
        self.finish_migration(first)

    def test_a_failed_first_home_retries_on_verified_questions_and_resumes_listening(self):
        first, second = self.failed_first_home()
        for _ in range(3):
            self.assertNotIn("stopped", self.loop().pass_once())
        home = self.home_ref()
        self.assertEqual((home, self.ref_of(second)), ("m3", "m4"))
        self.assertEqual([l["outcome"] for l in self.ledger() if l.get("home")], ["failed", "post"])
        self.assertEqual([m["messageRef"] for m in self.channel.snapshot()["messages"] if m["marker"]],
                         ["m1", "m3", "m4"])
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [first])
        self.record(first, heard[0]["id"])
        self.assertEqual(self.lead.read(first)["receipt"]["choice"], "wait")
        self.assertEqual(self.lead.read(second)["notice"]["status"], "sent")

    def test_a_verified_sibling_can_anchor_home_recovery_while_an_unavailable_thread_waits(self):
        first, second = self.failed_first_home()
        followup = self.journal("message.sent", text="Check this with the lead.", inReplyTo=first)
        self.channel.fail("post", "temporary refusal", 400)
        self.loop().pass_once()
        self.assertEqual(self.channel.message(self.ref_of(followup))["parent"], "m1")
        self.channel.reply(self.ref_of(second), "u-ama", "replan")
        original = self.channel.snapshot()
        changed = self.channel.snapshot()
        changed["messages"][0]["marker"] = "unrelated"
        self.channel.state.write_text(json.dumps(changed), encoding="utf-8")
        prior = len(self.channel.calls("markers"))
        self.assertNotIn("stopped", self.loop().pass_once())
        self.assertEqual(self.home_ref(), "m6")
        self.assertFalse(any(c["options"].get("reply-to") == "m1" for c in self.channel.calls("markers")[prior:]))
        self.assertEqual(self.lead.read(first)["notice"]["status"], "held")
        self.assertEqual(self.channel.calls("fetch")[-1]["options"]["roots"], "m6,m3")
        self.assertFalse(any(l["outcome"] == "cursor" for l in self.ledger()))
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [second])
        self.record(second, heard[0]["id"])
        restored = self.channel.snapshot()
        restored["messages"][0]["marker"] = original["messages"][0]["marker"]
        self.channel.state.write_text(json.dumps(restored), encoding="utf-8")
        self.loop().pass_once()
        self.loop().pass_once()
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [second, first])
        self.record(first, heard[1]["id"])
        self.assertEqual([self.lead.read(n)["receipt"]["choice"] for n in (first, second)], ["wait", "replan"])
        self.assertEqual(sum(l.get("home") is True and l["outcome"] == "post" for l in self.ledger()), 1)

    def test_an_absent_home_needs_explicit_failure_and_an_intact_original_route_before_it_can_retry(self):
        first, second = self.failed_first_home()
        original = self.ledger()
        home = next(l for l in original if l.get("home"))
        for case, altered in (
                ("missing", [l for l in original if not l.get("home")]),
                ("wrong marker", [dict(l, marker="unrelated") if l.get("home") else l for l in original]),
                ("cursor", [*original, dict(init=home["init"], outcome="cursor", cursor="1")]),
                ("received", [*original, dict(init=home["init"], outcome="received", inbound="inbound")]),
                ("dropped", [*original, dict(init=home["init"], outcome="dropped", inbound="inbound")]),
                ("wrong post", [dict(l, messageRef="other") if l.get("journal") == first else l for l in original])):
            with self.subTest(case=case):
                messaging.write_ledger(self.state, altered)
                self.assertIn("stopped", self.loop().pass_once())
                self.assertEqual(len(self.posts()), 2)
                self.assertEqual(self.channel.calls("fetch"), [])
        messaging.write_ledger(self.state, original)
        changed = {"roster": [*self.conf()["roster"], {"sender": "other", "label": "Other"}]}
        with mock.patch.dict(self.authority, route=self.conf(**changed)):
            self.assertIn("stopped", self.loop(**changed).pass_once())
        self.channel.fail("markers", "temporary outage", None)
        self.assertIn("stopped", self.loop().pass_once())
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual(self.lead.read(first)["notice"]["status"], "held")
        # A second home failure still permits the independent question. A lost home acknowledgement
        # on the next retry is then reconciled against the same two confirmed roots.
        self.channel.fail("post", "temporary refusal", 400)
        self.assertNotIn("stopped", self.loop().pass_once())
        self.assertEqual(self.ref_of(second), "m3")
        self.assertEqual(self.channel.calls("fetch"), [])
        self.channel.fail("post", "lost acknowledgement", None, applied=True)
        self.assertIn("stopped", self.loop().pass_once())
        self.loop().pass_once()
        self.assertEqual(self.home_ref(), "m4")
        self.assertEqual(len(self.channel.snapshot()["messages"]), 4)
        self.assertEqual(sum(e["kind"] == "message.received" for e in state_tool.read_journal(self.state)), 1)

    def test_an_unrelated_route_cannot_reuse_a_home_cursor_or_question_with_the_same_ids(self):
        number = self.lead.ask(questions.private_question())
        received = self.reply(number, "wait")
        self.assertEqual((self.home_ref(), self.ref_of(number)), ("m1", "m2"))
        other, switched = self.another_destination()
        old = self.ledger()
        with mock.patch.dict(self.authority, route=switched.conf):
            current = self.lead.read(number)
            self.assertEqual(current["notice"]["status"], "unconfirmed")
            with self.assertRaises(run_delivery.Stop):
                self.record(number, received)
            self.lead.answer(number, current["revision"], "session", "replan")
            self.journal("message.sent", text="Follow up here.", inReplyTo=received)
            snapshot = other.snapshot(), state_tool.show(self.state)
            self.assertIn("original", switched.pass_once())
            self.assertEqual((other.snapshot(), state_tool.show(self.state)), snapshot)
            self.assertEqual(self.ledger(), old)
        # There was no permanent skip. The original destination can finish once, using its own refs and cursor.
        self.loop().pass_once()
        self.assertEqual([p["options"]["reply-to"] for p in self.posts()[2:]], ["m2", "m2"])
        self.assertEqual([a["options"]["message"] for a in self.amends()], ["m2"])
        before = self.posts(), self.amends()
        self.loop().pass_once()
        self.assertEqual((self.posts(), self.amends()), before)
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.assertNotIn("unrelated reply", json.dumps(state_tool.show(self.state)))

    def test_new_policy_can_ask_another_question_without_using_or_rebinding_the_old_thread(self):
        number = self.lead.ask(questions.private_question())
        received = self.reply(number, "wait")
        self.channel.reply(self.ref_of(number), "u-ama", "replan")
        self.journal("message.sent", text="Original follow-up", inReplyTo=received)
        flags = {"sessionOnly": ["ambiguous-intent"]}
        with mock.patch.dict(self.authority, route=self.conf(**flags)):
            self.assertEqual(self.lead.read(number, direct=True)["notice"]["status"], "unconfirmed")
            newer = self.lead.ask(questions.private_question())
            self.loop(**flags).pass_once()
            fetch = self.channel.calls("fetch")[-1]["options"]
            self.assertNotIn(self.ref_of(number), fetch["roots"].split(","))
            self.assertIn(self.ref_of(newer), fetch["roots"].split(","))
            self.assertEqual(self.lead.read(newer, direct=True)["notice"]["status"], "sent")
            self.assertEqual(len(self.posts()), 3)
            self.assertFalse(any(e["data"].get("auto") for e in state_tool.read_journal(self.state)))
            self.assertEqual(sum(e["kind"] == "message.received" for e in state_tool.read_journal(self.state)), 1)
            with self.assertRaises(run_delivery.Stop):
                self.record(number, received)
        self.loop().pass_once()
        self.assertEqual(self.posts()[-1]["options"]["reply-to"], self.ref_of(number))
        self.assertNotIn(self.ref_of(newer), self.channel.calls("fetch")[-1]["options"]["roots"].split(","))
        # Fetching under the other policy did not advance this thread's cursor.
        messages = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in messages], [number, number])
        self.record(number, messages[-1]["id"])
        self.assertEqual(self.lead.read(number)["receipt"]["choice"], "replan")

    def test_a_lost_private_post_can_only_be_settled_on_the_route_that_attempted_it(self):
        number = self.lead.ask(questions.private_question())
        self.channel.fail("post", "lost acknowledgement", None, applied=True)
        self.assertIn("stopped", self.loop().pass_once())
        self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
        worker = self.loop()
        call = worker.adapter.call
        stamp = self.posts()[-1]["options"]["marker"]

        def incomplete(*args):
            reply = call(*args)
            if args[0] == "markers":
                [row] = [item for item in reply["markers"] if item["marker"] == stamp]
                self.assertEqual(row.pop("messageRef"), "m2")
            return reply

        with mock.patch.object(worker.adapter, "call", side_effect=incomplete):
            self.assertIn("stopped", worker.pass_once())
        self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
        self.assertEqual(sum(p["options"]["marker"] == stamp for p in self.posts()), 1)
        self.assertFalse(any(line.get("journal") == number for line in self.ledger()))
        other, switched = self.another_destination()
        with mock.patch.dict(self.authority, route=switched.conf):
            before = other.snapshot()
            self.assertIn("original", switched.pass_once())
            self.assertEqual(other.snapshot(), before)
        changed = {"roster": [*self.conf()["roster"], {"sender": "u-second", "label": "Second operator"}]}
        with mock.patch.dict(self.authority, route=self.conf(**changed)):
            newer = self.lead.ask(questions.private_question())
            self.loop(**changed).pass_once()
            self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
            self.assertEqual(self.lead.read(newer)["notice"]["status"], "sent")
            self.assertFalse(any(line.get("journal") == number for line in self.ledger()))
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.assertEqual(self.lead.read(newer)["notice"]["status"], "unconfirmed")
        self.assertEqual(len(self.posts()), 3)
        stamps = [line for line in self.ledger() if line["outcome"] == "routing"]
        self.assertEqual(len(stamps), 2)
        self.assertEqual({line["marker"] for line in stamps}, {p["options"]["marker"] for p in self.posts()[1:]})
        self.assertEqual(self.ref_of(number), "m2")
        self.assertEqual(sum(p["options"]["marker"] == stamp for p in self.posts()), 1)

    def test_a_lost_acknowledgement_is_settled_before_applying_a_smaller_limit_to_new_posts(self):
        for limit in (12, 0):
            with self.subTest(limit=limit):
                number = self.lead.ask(questions.private_question())
                self.channel.fail("post", "lost acknowledgement", None, applied=True)
                self.assertIn("stopped", self.loop().pass_once())
                ref = self.channel.snapshot()["messages"][-1]["messageRef"]
                self.channel.reply(ref, "u-ama", "wait")
                before = self.posts()
                self.channel.configure(post_limit=limit)
                self.loop().pass_once()
                self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
                self.assertEqual(self.ref_of(number), ref)
                self.channel.configure(post_limit=2000)
                self.loop().pass_once()
                self.assertEqual(self.posts(), before)
                received = [e["id"] for e in state_tool.read_journal(self.state)
                            if e["kind"] == "message.received" and e["data"]["question"] == number]
                self.assertEqual(len(received), 1)
                self.record(number, received[0])
                self.assertEqual(self.lead.read(number)["receipt"]["choice"], "wait")
                self.loop().pass_once()

    def test_a_landed_answer_reply_is_settled_separately_from_an_unsent_amendment(self):
        for limit in (2000, 12):
            with self.subTest(limit=limit):
                number = self.lead.ask(questions.private_question())
                self.loop().pass_once()
                root = self.ref_of(number)
                receipt = self.lead.answer(number, self.lead.read(number)["revision"], "session", "wait")
                self.channel.fail("post", "lost acknowledgement", None, applied=True)
                self.assertIn("stopped", self.loop().pass_once())
                reply = self.channel.snapshot()["messages"][-1]
                self.assertEqual(reply["parent"], root)
                self.assertIn("Answer recorded", reply["text"])
                self.channel.configure(post_limit=limit)
                self.loop().pass_once()
                self.channel.configure(post_limit=2000)
                self.loop().pass_once()
                lines = [line for line in self.ledger() if line.get("journal") == receipt["entry"]]
                self.assertEqual([(line["action"], line["outcome"]) for line in lines],
                                 [("post", "post"), ("amend", "failed" if limit == 12 else "amend")])
                self.assertEqual(lines[0]["messageRef"], reply["messageRef"])
                self.assertEqual(lines[0]["reason"], "settled by its marker")
                self.assertEqual(len([p for p in self.posts() if p["options"].get("reply-to") == root]), 1)
                self.assertEqual(len([a for a in self.amends() if a["options"]["message"] == root]),
                                 0 if limit == 12 else 1)
                self.assertEqual(messaging.failed_lines(self.state), [lines[1]] if limit == 12 else [])
                needs = run_delivery.messaging_needs(SimpleNamespace(state=self.state))
                if limit == 2000:
                    self.assertEqual(needs, [])
                else:
                    [item] = needs
                    for words in (item["text"], item["fields"]["detail"]):
                        self.assertIn("could not update the existing message", words)
                        self.assertIn(f"journal entry {receipt['entry']}", words)
                        self.assertIn("Needs you", words)
                        for value in ("didn't post", "Answer recorded", "lost acknowledgement", "private-answer",
                                      receipt["actor"], receipt["operation"], reply["messageRef"], root):
                            self.assertNotIn(value, words)

    def test_reused_provider_ids_cannot_receive_or_supply_private_replies_even_on_the_same_route(self):
        number = self.lead.ask(questions.private_question())
        self.loop().pass_once()
        home, posted = (p["options"]["marker"] for p in self.posts())
        self.assertEqual((self.home_ref(), self.ref_of(number)), ("m1", "m2"))
        replacements = []
        for case, markers in (("other-home", ["other", posted]),
                              ("missing", [home, "unrelated"]),
                              ("moved", [home, "unrelated", posted]),
                              ("duplicate-marker", [home, posted, posted]),
                              ("duplicate-ref", [home, posted, "unrelated"])):
            other = fake.FakeChannel(self.root / f"{case}.json")
            adapter = InProcessAdapter(other)
            for marker in markers:
                adapter.post(other.conversation, marker, "Unrelated message", None)
            if case == "duplicate-ref":
                data = other.snapshot()
                data["messages"][-1]["messageRef"] = "m2"
                other.state.write_text(json.dumps(data), encoding="utf-8")
            other.reply("m2", "u-ama", "wait")
            replacements.append((case, other, messaging.Loop(self.state, "V-1", self.conf(), adapter)))
        for answered in (False, True):
            if answered:
                self.lead.answer(number, self.lead.read(number)["revision"], "session", "replan")
            for case, other, worker in replacements:
                with self.subTest(case=case, answered=answered):
                    before = other.snapshot()["messages"]
                    self.assertIn("original", worker.pass_once())
                    self.assertEqual(other.snapshot()["messages"], before)
                    self.assertFalse(any("m2" in call["options"]["roots"].split(",")
                                         for call in other.calls("fetch")))
                    if case in ("other-home", "duplicate-marker", "duplicate-ref"):
                        self.assertEqual(other.calls("fetch"), [])
                    self.assertFalse(any(e["kind"] == "message.received" for e in state_tool.read_journal(self.state)))
                    self.assertEqual(self.lead.read(number)["notice"]["status"], "held")
        # Leave the original receipt intact. Repeated failures add no duplicate ledger entries.
        self.assertEqual(self.ref_of(number), "m2")
        self.channel.reply("m2", "u-ama", "wait")
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.assertEqual([l["held"] for l in self.ledger() if l["outcome"] == "verification"], [True, False])
        self.assertEqual([p["options"]["reply-to"] for p in self.posts()[2:]], ["m2"])
        self.assertEqual([a["options"]["message"] for a in self.amends()], ["m2"])
        self.assertEqual(sum(e["kind"] == "message.received" for e in state_tool.read_journal(self.state)), 1)

    def test_a_missing_question_marker_holds_its_thread_while_a_verified_sibling_keeps_working(self):
        first, second = [self.lead.ask(questions.private_question()) for _ in range(2)]
        worker = self.loop()
        worker.pass_once()
        withheld = self.channel.reply(self.ref_of(first), "u-ama", "  WaIt  ")
        self.channel.reply(self.ref_of(second), "u-ama", "replan")
        original = self.channel.snapshot()
        changed = self.channel.snapshot()
        changed["messages"][1]["marker"] = "other"
        self.channel.state.write_text(json.dumps(changed), encoding="utf-8")
        before = len(self.channel.calls("markers"))
        fetch = worker.adapter.fetch

        def overbroad(conversation, roots, after):
            self.assertNotIn(self.ref_of(first), roots)
            self.assertIn(self.ref_of(second), roots)
            messages, cursor = fetch(conversation, [*roots, self.ref_of(first)], after)
            self.assertIn(withheld, [message["messageRef"] for message in messages])
            return messages, cursor

        with mock.patch.object(worker.adapter, "fetch", side_effect=overbroad):
            worker.pass_once()
        self.assertEqual(len(self.channel.calls("markers")) - before, 1, "one root marker lookup per pass")
        self.assertEqual(self.lead.read(first)["notice"]["status"], "held")
        self.assertEqual(self.lead.read(second)["notice"]["status"], "sent")
        for value in ("WaIt", "u-ama", "Ama", withheld):
            self.assertNotIn(value, json.dumps([state_tool.show(self.state), self.ledger()]))
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [second])
        self.record(second, heard[0]["id"])
        restored = self.channel.snapshot()
        restored["messages"][1]["marker"] = original["messages"][1]["marker"]
        self.channel.state.write_text(json.dumps(restored), encoding="utf-8")
        worker.pass_once()
        worker.pass_once()
        heard = [e for e in state_tool.read_journal(self.state) if e["kind"] == "message.received"]
        self.assertEqual([e["data"]["question"] for e in heard], [second, first])
        self.record(first, heard[1]["id"])
        self.assertEqual([self.lead.read(n)["status"] for n in (first, second)], ["recorded", "recorded"])
        self.assertEqual([self.lead.read(n)["receipt"]["answer"] for n in (first, second)], ["  WaIt  ", "replan"])
        for value in ("WaIt", "u-ama", "Ama"):
            self.assertNotIn(value, json.dumps([state_tool.show(self.state), self.ledger()]))

    def test_an_unavailable_marker_check_pauses_an_existing_roster_reply_until_the_thread_is_verified(self):
        number = self.lead.ask(questions.private_question())
        received = self.reply(number, "wait")
        for _ in range(2):
            self.channel.fail("markers", "private diagnostic", None)
            before = len(self.channel.calls())
            result = self.loop().pass_once()
            self.assertIn("original", result)
            self.assertNotIn("private diagnostic", result)
            self.assertEqual([call["operation"] for call in self.channel.calls()[before:]], ["markers"])
            notice = self.lead.read(number)["notice"]
            self.assertEqual(notice["status"], "held")
            self.assertIn("original terminal", notice["guidance"])
            with self.assertRaises(run_delivery.Stop):
                self.record(number, received)
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.assertEqual([l["held"] for l in self.ledger() if l["outcome"] == "verification"], [True, False])
        self.record(number, received)
        self.assertEqual(self.lead.read(number)["receipt"]["choice"], "wait")

    def test_a_hold_after_acceptance_leaves_the_same_reply_pending_until_the_original_thread_returns(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "  WaIT ")
        other = self.reply(number, "replan")
        before = state_tool.read_journal(self.state)
        save = self.decisions.persist
        passes = []

        def pause(path, data):
            save(path, data)
            self.channel.fail("markers", "private outage", None)
            passes.append(self.loop().pass_once())

        pending = None
        for attempt in (1, 2):  # A fresh hold can also interrupt recovery of the first intent.
            with mock.patch.object(self.decisions, "persist", side_effect=pause), self.assertRaises(run_delivery.Stop):
                self.record(number, message)
            self.assertEqual(len(passes), attempt)
            self.assertIn("stopped", passes[-1])
            view = self.lead.read(number)
            self.assertEqual((view["status"], view["notice"]["status"]), ("accepted", "held"))
            pending = pending or view["receipt"]
            self.assertEqual(view["receipt"], pending)
            for reply in (message, other):
                with self.assertRaises(run_delivery.Stop):
                    self.record(number, reply)
                self.assertEqual(self.lead.read(number)["receipt"], pending)
            self.loop().pass_once()
            self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        with self.assertRaises(run_delivery.Stop):
            self.record(number, other)
        self.assertEqual(state_tool.read_journal(self.state), before)
        for _ in range(2):
            self.assertIn(pending["operation"], self.record(number, message))
        final = self.lead.read(number)["receipt"]
        self.assertEqual((final["acceptedAt"], final["message"], final["answer"]),
                         (pending["acceptedAt"], message, "  WaIT "))
        self.assertEqual(len(state_tool.read_journal(self.state)), len(before) + 1)

    def test_roster_commit_never_waits_for_the_receiver_and_keeps_the_ledger_through_the_append(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "wait")
        lock, append = messaging.ledger_lock, self.decisions.state._append_journal_locked
        waits, probes = [], []

        def try_lock(directory, wait):
            # An erroneous blocking request fails the assertion instead of hanging the suite.
            waits.append(wait)
            return lock(directory, wait=False)

        def commit(*args, **kwargs):
            with lock(self.state, wait=False) as taken:
                probes.append(taken)
            return append(*args, **kwargs)

        with lock(self.state, wait=False) as held, mock.patch.object(messaging, "ledger_lock", side_effect=try_lock):
            self.assertTrue(held)
            with self.assertRaises(run_delivery.Stop):
                self.record(number, message)
        self.assertEqual(waits, [False])
        pending = self.lead.read(number)["receipt"]
        self.assertEqual(pending["status"], "accepted")
        before = state_tool.read_journal(self.state)
        self.assertFalse(any(e["kind"] == "question.answered" for e in before))

        # Let a real receiver finish writing a hold after the last unlocked read, just before flock.
        writer, passes = threading.current_thread(), []

        @contextlib.contextmanager
        def interleave(directory, wait):
            if threading.current_thread() is writer:
                passes.append(receiver.submit(self.loop().pass_once).result(timeout=10))
            with lock(directory, wait=False) as taken:
                yield taken

        self.channel.fail("markers", "temporary outage", None)
        with ThreadPoolExecutor(max_workers=1) as receiver, \
                mock.patch.object(messaging, "ledger_lock", side_effect=interleave), self.assertRaises(run_delivery.Stop):
            self.record(number, message)
        self.assertEqual(len(passes), 1)
        self.assertIn("stopped", passes[0])
        view = self.lead.read(number)
        self.assertEqual((view["notice"]["status"], view["receipt"]), ("held", pending))
        self.assertEqual(state_tool.read_journal(self.state), before)
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=commit):
            self.assertIn(pending["operation"], self.record(number, message))
            self.assertIn(pending["operation"], self.record(number, message))
        self.assertEqual(probes, [False])
        with lock(self.state, wait=False) as released:
            self.assertTrue(released)
        self.assertEqual(sum(e["kind"] == "question.answered" for e in state_tool.read_journal(self.state)), 1)

    def test_unavailable_changed_or_stale_reply_proof_after_acceptance_never_authorizes_a_write(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "wait")
        journal, lines = state_tool.read_journal(self.state), self.ledger()
        path = self.decisions.private_file(self.state, journal[number - 1], journal[message - 1]["data"]["messageRef"])
        original, save = self.decisions.saved(path), self.decisions.persist
        operation = None

        changes = {"changed": {"text": "replan"}, "truncated": {"truncated": True},
                   "withheld": {"withheld": "secret"}, "wrong question": {"question": number + 1},
                   "wrong reference": {"messageRef": "other"}, "wrong sender": {"senderRef": "other"}}
        for case in ("missing", *changes, "unconfirmed", "wrong thread", "head"):
            def invalidate(target, data):
                save(target, data)
                if case == "missing":
                    path.unlink()
                elif case in changes:
                    save(path, dict(original, message=dict(original["message"], **changes[case])))
                elif case == "unconfirmed":
                    messaging.write_ledger(self.state, [l for l in lines if l.get("journal") != message])
                elif case == "wrong thread":
                    messaging.write_ledger(self.state, [dict(l, messageRef="unrelated") if l.get("journal") == number
                                                        else l for l in lines])
                else:
                    self.authority["head"] = "a" * 40

            with mock.patch.dict(self.authority), \
                    mock.patch.object(self.decisions, "persist", side_effect=invalidate) as staging:
                with self.assertRaises(run_delivery.Stop, msg=case):
                    self.record(number, message)
                staging.assert_called_once()
                self.assertEqual(state_tool.read_journal(self.state), journal)
                pending = self.lead.read(number)["receipt"]
                self.assertEqual((pending["status"], pending["choice"]), ("accepted", "wait"))
                operation = operation or pending["operation"]
                self.assertEqual(pending["operation"], operation)
            save(path, original)
            messaging.write_ledger(self.state, lines)
        self.assertIn(operation, self.record(number, message))
        self.assertEqual(len(state_tool.read_journal(self.state)), len(journal) + 1)

    def test_an_exact_recorded_reply_replays_during_a_hold_without_relaxing_any_other_proof(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "wait")
        duplicate = self.reply(number, "wait")
        opposite = self.reply(number, "replan")
        append = self.decisions.state._append_journal_locked

        def lose_ack(*args, **kwargs):
            append(*args, **kwargs)
            raise OSError("lost acknowledgement")

        with mock.patch.object(self.decisions.state, "_append_journal_locked", side_effect=lose_ack), \
                self.assertRaises(run_delivery.Stop):
            self.record(number, message)
        recorded = self.lead.read(number)["receipt"]
        self.assertEqual(recorded["status"], "recorded")
        self.channel.fail("markers", "temporary outage", None)
        self.assertIn("stopped", self.loop().pass_once())
        self.assertEqual(self.lead.read(number)["notice"]["status"], "held")
        before, lines = state_tool.read_journal(self.state), self.ledger()
        channel = self.channel.snapshot()
        with mock.patch.object(self.decisions, "persist") as persist:
            self.assertIn(recorded["operation"], self.record(number, message))
            for other in (duplicate, opposite):
                with self.assertRaises(run_delivery.Stop):
                    self.record(number, other)
            for change in (dict(head="d" * 40), dict(route=self.conf(conversation="other"))):
                with mock.patch.dict(self.authority, change), self.assertRaises(run_delivery.Stop):
                    self.record(number, message)
            for altered in ([l for l in lines if l.get("journal") != message],
                            [dict(l, messageRef="other") if l.get("journal") == number else l for l in lines]):
                messaging.write_ledger(self.state, altered)
                with self.assertRaises(run_delivery.Stop):
                    self.record(number, message)
            messaging.write_ledger(self.state, lines)
            persist.assert_not_called()
        self.assertEqual(self.lead.read(number)["receipt"], recorded)
        self.assertEqual((state_tool.read_journal(self.state), self.ledger(), self.channel.snapshot()),
                         (before, lines, channel))
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertIn(recorded["operation"], self.record(number, message))
        self.assertEqual(len(self.posts()), 3)
        self.assertEqual(len(self.amends()), 1)
        self.assertEqual(state_tool.read_journal(self.state), before)

    def test_an_older_marker_alone_cannot_identify_the_route_but_a_prior_complete_receipt_still_can(self):
        number = self.lead.ask(questions.private_question())
        self.loop().pass_once()
        receipt = [line for line in self.ledger() if line["outcome"] != "routing"]
        messaging.write_ledger(self.state, [line for line in receipt if line.get("journal") != number])
        self.assertIn("original", self.loop().pass_once())
        self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
        self.assertEqual(len(self.posts()), 2)
        self.assertNotIn("m2", self.channel.calls("fetch")[-1]["options"]["roots"].split(","))
        messaging.write_ledger(self.state, receipt)
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.record(number, self.reply(number, "wait"))
        self.assertEqual(self.lead.read(number)["receipt"]["choice"], "wait")
        self.assertEqual(len(self.posts()), 2)

    def test_unverified_question_refs_are_held_including_indirect_replies_and_amendments(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "wait")
        ref = self.ref_of(number)
        self.journal("message.sent", text="Following up", inReplyTo=message)
        self.lead.answer(number, self.lead.read(number)["revision"], "session", "wait")
        original = self.ledger()
        self.channel.reply(ref, "u-ama", "follow-up")
        for field in ("route", "messageRef", "marker"):
            with self.subTest(field=field):
                altered = [dict(line) for line in original]
                next(line for line in altered if line.get("journal") == number).pop(field)
                messaging.write_ledger(self.state, altered)
                self.loop().pass_once()
                self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
                self.assertEqual(len(self.posts()), 2)
                self.assertEqual(self.amends(), [])
                self.assertNotIn(ref, self.channel.calls("fetch")[-1]["options"]["roots"].split(","))
                self.assertEqual(self.ledger(), altered)
                messaging.write_ledger(self.state, original)
        self.loop().pass_once()
        self.assertEqual([p["options"]["reply-to"] for p in self.posts()[2:]], [ref, ref])
        self.assertEqual([a["options"]["message"] for a in self.amends()], [ref])
        self.assertEqual(sum(e["kind"] == "message.received" for e in state_tool.read_journal(self.state)), 2)

    def test_short_private_notices_keep_the_entire_delivery_and_reference_through_answer_and_amend(self):
        for limit in (64, 90, 100):
            with self.subTest(limit=limit):
                self.channel.configure(post_limit=limit)
                before = len(self.posts())
                numbers = [self.lead.ask(dict(questions.private_question(), text=f"Hidden question {i}"))
                           for i in range(2)]
                self.loop().pass_once()
                opened = self.posts()[before:]
                self.assertEqual(len(opened), 2)
                self.assertNotEqual(opened[0]["body"], opened[1]["body"])
                views = [self.lead.read(n) for n in numbers]
                for n, view in zip(numbers, views):
                    self.assertEqual(view["notice"]["status"], "sent")
                    self.lead.answer(n, view["revision"], "session", "wait")
                self.loop().pass_once()
                for i, view in enumerate(views):
                    amended, answered = self.amends()[-2 + i], self.posts()[-2 + i]
                    self.assertEqual(amended["options"]["message"], self.ref_of(numbers[i]))
                    for call in (opened[i], amended, answered):
                        self.assertLessEqual(len(call["body"]), limit)
                        self.assertIn("V-1", call["body"])
                        self.assertIn(view["reference"], call["body"])
                        self.assertNotIn("Hidden question", call["body"])
                        self.assertNotIn("private-answer", call["body"])
                    self.assertIn("lead", opened[i]["body"])
                    self.assertIn("answer", amended["body"].lower())

    def test_an_impossibly_short_limit_fails_without_an_ambiguous_post_or_amendment(self):
        older = self.lead.ask(questions.private_question())
        self.loop().pass_once()
        self.lead.answer(older, self.lead.read(older)["revision"], "session", "wait")
        self.channel.configure(post_limit=12)
        numbers = [self.lead.ask(questions.private_question()) for _ in range(2)]
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual(self.amends(), [])
        for number in numbers:
            notice = self.lead.read(number)["notice"]
            self.assertEqual(notice["status"], "failed")
            self.assertIn("Needs you", notice["guidance"])
        failures = messaging.failed_lines(self.state)
        self.assertEqual(len(failures), 4)
        self.assertTrue(all("Needs you" in line["reason"] for line in failures))

    def test_shortening_a_notice_never_skips_the_secret_check_on_either_text(self):
        self.channel.configure(post_limit=64)
        for secret in ("Review the choices privately", "Ask the lead."):
            self.secrets = [secret]
            number = self.lead.ask(questions.private_question())
            self.loop().pass_once()
            self.assertEqual(self.lead.read(number)["notice"]["status"], "failed")
        self.assertEqual(len(self.posts()), 1, "only the original home post")
        self.assertEqual(len(messaging.failed_lines(self.state)), 2)

    def test_an_immutable_roster_response_survives_restart_without_leaving_private_text_on_the_record(self):
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "  WaIT ")
        before = state_tool.show(self.state)
        for field, value in (("by", "some other operator"), ("text", "Wait"), ("choice", "replan")):
            with self.subTest(field=field), self.assertRaises(run_delivery.Stop):
                self.record(number, message, **{field: value})
            self.assertEqual(state_tool.show(self.state), before)
        with self.assertRaisesRegex(state_tool.StateError, "private"):
            self.received(self.ref_of(number), "forged", question=number, choice="wait")
        forged = self.journal("message.received", sender="The operator", senderRef="private",
                              messageRef="forged", replyTo=self.ref_of(number), question=number,
                              text=state_tool.PRIVATE_REPLY, truncated=False)
        with self.assertRaises(run_delivery.Stop):
            self.record(number, forged)
        with mock.patch.dict(self.authority, route=self.conf(roster=[{"sender": "someone", "label": "Ama"}])), \
                self.assertRaises(run_delivery.Stop):
            self.record(number, message)
        with mock.patch.dict(self.authority, head="d" * 40), self.assertRaises(run_delivery.Stop):
            self.record(number, message)
        with mock.patch.dict(self.authority, route=self.conf(conversation="other")):
            self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
            with self.assertRaises(run_delivery.Stop):
                self.record(number, message)
        output = self.record(number, message)
        self.loop().pass_once()
        restarted = self.decisions.Lead(self.state, lambda: self.authority.copy())
        receipt = restarted.read(number)["receipt"]
        self.assertEqual((receipt["via"], receipt["by"], receipt["actor"], receipt["answer"], receipt["choice"]),
                         ("message", "Ama", "u-ama", "  WaIT ", "wait"))
        self.assertIn(receipt["operation"], output)
        self.assertIn(receipt["operation"], self.record(number, message))
        self.assertEqual(sum(entry["kind"] == "question.answered" for entry in state_tool.read_journal(self.state)), 1)
        shared = json.dumps([[call["body"] for call in self.posts() + self.amends()],
                             self.ledger(), state_tool.show(self.state)])
        for marker in ("private-answer", "private-reason", "private-intent", "WaIT", "u-ama", "Ama",
                       receipt["operation"], "private-lead"):
            self.assertNotIn(marker, shared)

    def test_a_reply_and_an_old_preview_do_not_survive_a_file_or_region_transfer(self):
        def change(key, lane):
            claims = ({lane: ["src/review.py"]} if key == "laneOwnership" else
                      [dict(lane=lane, path="src/common.py", baseHead="b" * 40, start=1, end=8)])
            state_tool.patch(self.state, writer="lead", version=state_tool.read_state(self.state)["version"],
                             changes={key: claims})

        for key in ("laneOwnership", "laneRegions"):
            with self.subTest(key=key):
                change(key, "lane-1")
                number = self.lead.ask(questions.private_question())
                original = self.lead.read(number)["revision"]
                message = self.reply(number, "wait")
                change(key, "lane-2")
                before = state_tool.show(self.state)
                with self.assertRaises(run_delivery.Stop):
                    self.record(number, message)
                fresh = self.lead.read(number)["revision"]
                self.assertNotEqual(original, fresh)
                for via in ("dashboard", "session"):
                    with self.assertRaises(self.decisions.Refused):
                        self.lead.answer(number, original, via, "wait", authorize=contextlib.nullcontext)
                self.assertEqual(state_tool.show(self.state), before)
                self.assertEqual(self.lead.read(number)["status"], "open")
                self.assertEqual(self.lead.answer(number, fresh, "session", "wait")["status"], "recorded")
                other = self.lead.ask(questions.private_question())
                self.record(other, self.reply(other, "replan"))
                self.assertEqual(self.lead.read(other)["receipt"]["choice"], "replan")

    def test_withheld_truncated_and_session_only_responses_cannot_be_filled_in_or_relayed(self):
        for flags, reply in (({}, "withheld-secret"), (dict(keepCharacters=4), "wait until further notice"),
                             (dict(sessionOnly=["ambiguous-intent"]), "wait")):
            self.secrets = ["withheld-secret"]
            self.authority["route"] = self.conf(**flags)
            number = self.lead.ask(questions.private_question())
            message = self.reply(number, reply, **flags)
            revision = self.lead.read(number)["revision"]
            if "keepCharacters" in flags:
                journal = state_tool.read_journal(self.state)
                public = journal[message - 1]["data"]
                self.assertTrue(public["truncated"])
                path = self.decisions.private_file(self.state, journal[number - 1], public["messageRef"])
                self.assertEqual(self.decisions.saved(path)["message"]["text"], "wait")
            for change in ({}, {"text": "wait"}):
                with self.assertRaises(run_delivery.Stop):
                    self.record(number, message, **change)
            if flags.get("sessionOnly"):
                with self.assertRaises(self.decisions.Refused):
                    self.lead.answer(number, revision, "dashboard", "wait", authorize=contextlib.nullcontext)
                with mock.patch.object(self.decisions, "terminal_identity", return_value="different"), \
                        self.assertRaises(self.decisions.Refused):
                    self.lead.answer(number, revision, "session", "wait")
            self.assertEqual(self.lead.read(number)["status"], "open")
            self.assertEqual(self.lead.answer(number, revision, "session", "wait")["via"], "session")
        self.assertNotIn("withheld-secret", json.dumps(state_tool.show(self.state)))

    def test_only_the_matching_question_post_and_inbound_receipts_allow_a_roster_answer(self):
        other = self.lead.ask(questions.private_question())
        self.reply(other, "wait")
        number = self.lead.ask(questions.private_question())
        message = self.reply(number, "wait")
        before, lines = state_tool.show(self.state), self.ledger()
        wrong = self.ref_of(other)
        self.assertNotEqual(wrong, self.ref_of(number))
        for kind, journal in (("post", number), ("received", message), ("wrong thread", number)):
            if kind == "wrong thread":
                kept = [dict(line, messageRef=wrong) if line.get("journal") == number else line for line in lines]
                self.assertEqual(len(kept), len(lines))
            else:
                kept = [line for line in lines if (line.get("outcome"), line.get("journal")) != (kind, journal)]
                self.assertEqual(len(kept), len(lines) - 1)
            messaging.write_ledger(self.state, kept)
            with self.subTest(receipt=kind), self.assertRaises(run_delivery.Stop):
                self.record(number, message)
            self.assertEqual(state_tool.show(self.state), before)
            self.assertEqual(self.lead.read(number)["status"], "open")
        messaging.write_ledger(self.state, lines)
        self.record(number, message)
        self.record(number, message)
        self.assertEqual(self.lead.read(number)["receipt"]["message"], message)
        self.assertEqual(len(state_tool.read_journal(self.state)), len(before["journal"]) + 1)

    def test_existing_loop_resolves_a_lost_post_and_distinguishes_absent_from_failed(self):
        self.authority["route"] = None
        number = self.lead.ask(questions.private_question())
        self.assertEqual(self.lead.read(number)["notice"]["status"], "absent")
        self.assertEqual(len(self.posts()), 1, "only the existing home post")
        self.authority["route"] = self.conf()
        self.channel.fail("post", "lost response", None, applied=True)
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "unconfirmed")
        self.loop().pass_once()
        self.assertEqual(self.lead.read(number)["notice"]["status"], "sent")
        self.assertEqual(len(self.posts()), 2)
        self.assertIn("lead", self.posts()[-1]["body"])
        second = self.lead.ask(questions.private_question())
        self.channel.fail("post", "private-diagnostic", 400)
        self.loop().pass_once()
        self.loop().pass_once()
        self.assertEqual(len(self.channel.snapshot()["messages"]), 2)
        outstanding = self.lead.read(second)
        self.assertEqual((outstanding["status"], outstanding["notice"]["status"]), ("open", "failed"))
        self.assertIn("Needs you", outstanding["notice"]["guidance"])
        self.assertNotIn("private-diagnostic", json.dumps(outstanding))
        self.assertNotIn("private-diagnostic", json.dumps(self.ledger()))

    def test_the_same_adapter_in_another_checkout_cannot_stand_in_for_the_configured_receiver(self):
        number = self.lead.ask(questions.private_question())
        worker = self.loop()
        worker.pass_once()
        self.channel.reply(self.ref_of(number), "u-ama", "wait")
        before = self.channel.snapshot(), self.ledger(), state_tool.show(self.state)
        for field, value in (("root", str(self.root / "other")), ("delivery", "V-2"),
                             ("route", self.conf(conversation="other")), ("directory", str(self.root / "record"))):
            with self.subTest(field=field), mock.patch.dict(self.authority, {field: value}):
                self.assertIn("stopped", worker.pass_once())
                self.assertEqual((self.channel.snapshot(), self.ledger(), state_tool.show(self.state)), before)
        worker.pass_once()
        self.assertEqual(state_tool.read_journal(self.state)[-1]["kind"], "message.received")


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
        c.bases, c.binding_base, c.binding = [], None, {}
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
