"""The messaging channel on a shared record: only the seat holding `delivery` runs the loop, and `collab give --scope
delivery` waits for no messaging pass in flight and carries the ledger, home post and cursor included, so the new
holder neither posts nor journals again what the old one did. A `seat:`-scoped operator item is posted only while
its seat holds delivery, in its `saidAll` words.

Both seats run their loops in this process against one fake channel (tests/fixtures/messaging_adapter_fake.py), and
each case is a unittest.TestCase on the co-lead runtime's two-seat publisher fixture.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import threading
import unittest
from unittest import mock

from tests import test_collab_colead_runtime as runtime
from tests.fixtures import messaging_adapter_fake as fake

rd, state_tool, KEY = runtime.rd, runtime.state_tool, runtime.KEY
messaging = rd.messaging


class InProcessAdapter(messaging.Adapter):
    """The adapter contract, served by the fake's own `run` in this process rather than a child process."""

    def __init__(self, channel: fake.FakeChannel):
        self.channel = channel

    def call(self, *args: str) -> dict:
        code, answer = self.channel.run(*args)
        if code != 0:
            raise messaging.AdapterFailure(answer.get("error", "failed"), answer.get("httpStatus"))
        return answer


def block(**given) -> dict:
    return {"adapter": ["fake"], "conversation": "conversation-1", "roster": [{"sender": "u-ama", "label": "Ama"}],
            **given}


class SharedChannel(runtime.PublisherFixture):
    """a holds delivery; b holds lane-1. Each seat's loop is made by `loop`, on the clock `now` drives."""

    def setUp(self) -> None:
        super().setUp()
        self.channel = fake.FakeChannel(self.a.directory.parent / "fake.json")
        self.items: list[dict] = []
        self.now = [1_000_000.0]

    def loop(self, machine, **given) -> messaging.Loop:
        conf = messaging.settings({"messaging": block(**given)})["conf"]
        seat = self.first if machine is self.a else self.second
        return messaging.Loop(machine.directory, KEY, conf, InProcessAdapter(self.channel),
                              clock=lambda: self.now[0], needs=lambda: list(self.items),
                              runs_here=lambda: rd.delivery_publishes(self.config(machine)), seat=seat)

    def ask(self, machine, text: str) -> dict:
        return state_tool.append_journal(machine.directory, kind="question.asked", data={
            "text": text, "recommendation": "Ship it.", "reason": "scope-change", "holding": True})

    def entry_on(self, machine, entry: dict) -> dict:
        """The entry another seat wrote, as ``machine`` holds it, under its own id."""
        origin = next(found["origin"] for found in self.a.journal() + self.b.journal() if found["id"] == entry["id"]
                      and found["origin"]["seat"] == entry["origin"]["seat"])
        return next(found for found in machine.journal() if found.get("origin") == origin)

    def posts(self) -> list[dict]:
        return self.channel.calls("post")

    def received(self, machine) -> list[dict]:
        return [entry for entry in machine.journal() if entry["kind"] == "message.received"]

    def ref_of(self, machine, entry: dict) -> str:
        local = self.entry_on(machine, entry)["id"]
        return next(line["messageRef"] for line in messaging.read_ledger(machine.directory)
                    if line.get("journal") == local and line.get("action") == "post")

    def home_ref(self, machine) -> str:
        return next(line["messageRef"] for line in messaging.read_ledger(machine.directory)
                    if line.get("home") and line["outcome"] == "post")


class HandoverTests(SharedChannel):
    def test_the_new_holder_carries_on_where_the_old_one_stopped(self) -> None:
        first = self.ask(self.a, "First?")
        self.exchange(self.a, self.b)
        # Before the handover: only a, holding delivery, starts a loop; b's pass posts nothing and writes no ledger.
        supervisor = rd.Supervisor.__new__(rd.Supervisor)
        for machine, runs in ((self.a, True), (self.b, False)):
            supervisor.c = self.config(machine, flow_raw={"messaging": block()})
            with self.subTest(seat="a" if runs else "b"):
                self.assertEqual(supervisor.child_argv("messaging") is not None, runs)
        self.assertEqual(self.loop(self.b).pass_once(), "this seat does not hold delivery")
        self.assertFalse((self.b.directory / messaging.LEDGER).exists())
        old = self.loop(self.a)
        old.pass_once()
        home, asked = self.home_ref(self.a), self.ref_of(self.a, first)
        self.channel.reply(asked, "u-ama", "Before the handover.")
        old.pass_once()
        self.assertEqual(len(self.received(self.a)), 1)
        posted = len(self.posts())
        self.exchange(self.a, self.b)
        self.hand_over()
        # Given away: a's loop, reaching its lock after the handover, posts and fetches nothing.
        fetched = len(self.channel.calls("fetch"))
        self.assertEqual(old.pass_once(), "this seat does not hold delivery")
        self.assertEqual((len(self.posts()), len(self.channel.calls("fetch"))), (posted, fetched))
        # The ledger travels in a's partition, each line naming its entry by origin; one naming an entry b hasn't
        # ingested yet defers the take.
        carried = runtime.collab.read_partition(self.b.directory, runtime.collab.peer_ref(KEY, self.first))[0]
        lines = carried["carried"]["messaging"]
        self.assertTrue(lines and all("journal" not in line for line in lines))
        self.assertIsNone(messaging.taken_ledger([*lines, {"origin": {"seat": self.first, "seq": 10_000},
                                                           "outcome": "post", "init": "x"}], self.b.journal()))
        # Moved and not yet taken, b's supervisor starts no loop. While an entry the ledger names hasn't arrived, the
        # take waits: nothing is taken and no ledger is written. Then it is taken, and the loop starts.
        supervisor.c = self.config(self.b, flow_raw={"messaging": block()})
        self.assertIsNone(supervisor.child_argv("messaging"))
        with mock.patch.object(messaging, "taken_ledger", return_value=None):
            self.assertIsNone(rd.take_delivery(self.config(self.b)))
        self.assertIsNone(supervisor.child_argv("messaging"))
        self.assertFalse((self.b.directory / messaging.LEDGER).exists())
        rd.take_delivery(self.config(self.b))
        self.assertIsNotNone(supervisor.child_argv("messaging"))
        self.assertEqual(self.home_ref(self.b), home, "the home post travelled")
        self.assertEqual(self.ref_of(self.b, first), asked, "under b's own id for the same entry")
        new = self.loop(self.b)
        new.pass_once()
        self.assertEqual(len(self.posts()), posted, "neither the home post nor the first question again")
        self.assertEqual(len(self.received(self.b)), 1, "the reply a journalled is not journalled again")
        # After the handover: a new question posts once, a reply is journalled once, and the old question's post
        # is amended when b records its answer.
        second = self.ask(self.b, "Second?")
        self.channel.reply(asked, "u-ama", "After the handover.")
        new.pass_once()
        new.pass_once()
        self.assertEqual(["Second?" in call["body"] for call in self.posts()[posted:]], [True])
        self.assertEqual([entry["data"].get("text") for entry in self.received(self.b)],
                         ["Before the handover.", "After the handover."])
        state_tool.append_journal(self.b.directory, kind="question.answered", data={
            "question": self.entry_on(self.b, first)["id"], "answer": "Ship it.", "by": "Ama", "via": "session"})
        new.pass_once()
        self.assertEqual([call["options"]["message"] for call in self.channel.calls("amend")], [asked])
        self.assertEqual(self.posts()[-1]["options"]["reply-to"], asked)
        self.assertEqual(sum(line.get("journal") == self.entry_on(self.b, second)["id"]
                             for line in messaging.read_ledger(self.b.directory)), 1)

    def test_an_uncertain_post_is_settled_by_its_marker_and_a_quick_message_gets_no_not_listening_reply(self) -> None:
        for text in ("b's own", "b's other"):  # entries only b holds yet, so the seats number a's entries apart
            self.decide(self.b, text)
        self.ask(self.a, "First?")
        old = self.loop(self.a, quietSeconds=60)
        old.pass_once()
        # A post the channel made but a never heard back about: no ledger line, only its marker on the channel.
        uncertain = self.ask(self.a, "Uncertain?")
        self.channel.fail("post", "upstream timed out", 503, applied=True)
        self.assertTrue(old.pass_once().startswith("stopped, to retry"))
        self.exchange(self.a, self.b)
        self.assertNotEqual(self.entry_on(self.b, uncertain)["id"], uncertain["id"], "the seats number it apart")
        self.hand_over()
        rd.take_delivery(self.config(self.b))
        self.now[0] += 10_000  # a long time after a last saw a lease: b counts from its own start
        new = self.loop(self.b, quietSeconds=60)
        self.channel.reply(self.home_ref(self.b), "u-ama", "Anyone there?")
        self.now[0] += 30
        new.pass_once()
        self.assertEqual(sum("Uncertain?" in call["body"] for call in self.posts()), 1, "b finds a's post by marker")
        self.assertEqual(len(self.received(self.b)), 1)
        self.assertEqual([entry for entry in self.b.journal() if entry["kind"] == "message.sent"], [])

    def test_a_handover_waits_for_a_messaging_pass_in_flight(self) -> None:
        held, release = threading.Event(), threading.Event()

        def passing() -> None:
            with messaging.ledger_lock(self.a.directory, wait=True):
                held.set()
                release.wait(10)
        thread = threading.Thread(target=passing)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(release.set)
        held.wait(5)
        before = self.a.surfaces(self.remote)
        with self.assertRaisesRegex(rd.Stop, "^scope.handover_busy: .*a messaging pass is in flight"):
            self.give_command(0.3)
        self.assertEqual(self.a.surfaces(self.remote), before)
        release.set()
        thread.join()
        self.assertEqual(self.hand_over(0.3)["data"], {"scope": "delivery", "from": self.first, "to": self.second})


class SeatScopedItemTests(SharedChannel):
    def test_a_seat_scoped_item_posts_only_while_its_seat_holds_delivery_in_its_said_all_words(self) -> None:
        self.ask(self.a, "First?")
        mine = {"kind": "drafts", "who": "operator", "source": "acceptance", "scope": f"seat:{self.first}",
                "said": {"headline": "you mark it"}, "saidAll": {"headline": "Ama marks APP-1 ready"}}
        theirs = {**mine, "source": "other", "scope": f"seat:{self.second}",
                  "saidAll": {"headline": "Kofi marks APP-2 ready"}}
        self.items = [mine, theirs]
        old = self.loop(self.a)
        old.pass_once()
        bodies = [call["body"] for call in self.posts()]
        self.assertIn("Ama marks APP-1 ready", bodies)
        self.assertFalse(any("Kofi" in body for body in bodies), "b's own item waits for b to hold delivery")
        self.assertFalse(any("you mark it" in body for body in bodies), "saidAll, never one reader's words")
        self.exchange(self.a, self.b)
        self.hand_over()
        rd.take_delivery(self.config(self.b))
        self.loop(self.b).pass_once()
        self.assertEqual(sum("Kofi marks APP-2 ready" in call["body"] for call in self.posts()), 1)
        self.assertEqual(self.channel.calls("amend"), [], "a's item, still listed, stands: it is not cleared")


class ServeTests(SharedChannel):
    """`serve` as the supervisor runs it, on each seat: it builds its loop with this seat and the delivery-holder
    check, and ends once this seat has passed delivery on."""

    def serve(self, machine, *, once: bool) -> str:
        args = argparse.Namespace(repo=str(machine.repo), state=str(machine.directory), delivery=KEY, once=once)
        out = io.StringIO()
        with mock.patch.object(messaging, "Adapter", lambda conf, root: InProcessAdapter(self.channel)), \
                mock.patch.object(messaging.tracker_publisher, "own_config", lambda root: ({"messaging": block()}, None)), \
                mock.patch.object(messaging, "token_problem", lambda conf: None), \
                mock.patch.object(messaging, "secret_values", lambda *a, **k: []), \
                mock.patch.object(messaging, "hosted_link", lambda root, delivery: lambda: None), \
                mock.patch.object(messaging.time, "sleep", side_effect=AssertionError("serve kept passing")), \
                contextlib.redirect_stdout(out):
            self.assertEqual(messaging.serve(args), 0)
        return out.getvalue()

    def listed(self, machine, items: list[dict]) -> None:
        (machine.directory / messaging.NEEDS_FILE).write_text(json.dumps(
            {"spec": "delivery-needs-you/1", "running": True, "pass": 1, "at": "2026-12-09T00:00:00Z",
             "items": items}) + "\n")

    def test_the_old_holders_serve_ends_and_the_new_holders_posts_its_own_seats_item(self) -> None:
        self.ask(self.a, "First?")
        self.serve(self.a, once=True)
        posted, fetched = len(self.posts()), len(self.channel.calls("fetch"))
        self.assertGreater(posted, 0)
        self.exchange(self.a, self.b)
        self.hand_over()
        self.assertIn(messaging.NOT_HERE, self.serve(self.a, once=False))
        self.assertEqual((len(self.posts()), len(self.channel.calls("fetch"))), (posted, fetched))
        rd.take_delivery(self.config(self.b))
        self.listed(self.b, [{"kind": "drafts", "who": "operator", "source": "acceptance",
                              "scope": f"seat:{self.second}", "saidAll": {"headline": "Kofi marks APP-2 ready"}}])
        self.serve(self.b, once=True)
        self.assertEqual([call["body"] for call in self.posts()[posted:]], ["Kofi marks APP-2 ready"])


if __name__ == "__main__":
    unittest.main()
